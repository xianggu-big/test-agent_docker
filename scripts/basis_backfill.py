# -*- coding: utf-8 -*-
"""阶段 2·D4 依据补打闭环驱动器（MTA_BASIS_BACKFILL；零 API，写库仅副本）。

子命令（顺序：--audit → --apply-inherit → --apply-rules → --verify）：
  --audit          只出 backlog：audit_task 逐条疑点落 basis_backfill_log(status='pending')，按规则计数
  --apply-inherit  3a：pending ∧ rule=R2 → test_cases.expected_basis ← after，basis_source 留痕，status='applied'
  --apply-rules    3b：pending ∧ rule∈{R1,R3,R5} → 同上（method=rule）；R4 留给 3c（不动）
  --verify         重算 load_defects lane：补打前（按 applied log 回放）vs 补打后 → basis×lane 转移矩阵；真缺陷保护核查
  --self-check     自证三样本（tid 2897→R3；corpus-001 g_scores 命中格 defect lane 条数不减；coupon 阶段 0 误报三格→R3→补打后进 dispute）
  --rollback       把 applied 行按 before 反向 UPDATE，status='rolled_back'（演练库用）

安全：--db 默认副本 data/test_agent_copy_d4.db；路径解析为生产库 data/test_agent.db 且无 --i-know-this-is-prod → 退出 2。
副本库：Copy-Item 生产库后直接可用——_conn 对非生产库走 store/db._migrate 幂等补 basis_backfill_log（不手写 ALTER）；生产库不隐式改 schema。
用法： D:\\Users\\xianggu\\anaconda3\\python.exe -I scripts/basis_backfill.py --self-check
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))     # 复用 A2 回放的 g_scores 口径
PROD_DB = ROOT / "data" / "test_agent.db"
COPY_DB = ROOT / "data" / "test_agent_copy_d4.db"
CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
OUT_DEFAULT = ROOT / "data" / "reports" / "agentloop_scale" / "basis_backfill_verify.json"
DRILL_TAGS = {"p1bb", "p0a", "p0b"}                           # 35 格假设单格 + 阶段 0 格
TID_2897 = 2897
TID_2897_CASE = "test_四接口成功路径_语句分支覆盖"
FP_TIDS = (2799, 2800, 2802)   # 阶段 0 H2 的 coupon B 臂（p0b）误报三格（任务书写的 p0a 与库不符，见设计卡变更记录）

INSERT_PENDING = ("INSERT INTO basis_backfill_log(task_id, case_id, field, before, after, rule, method, evidence, status) "
                  "VALUES (?,?,?,?,?,?,?,?,'pending')")


def _resolve(db: Path) -> Path:
    return db if db.is_absolute() else (ROOT / db)


def _guard(db: Path, i_know: bool) -> Path | None:
    """铁律 3：生产库路径且无 --i-know-this-is-prod → None（调用方退出 2）。"""
    try:
        same = os.path.normcase(str(_resolve(db).resolve())) == os.path.normcase(str(PROD_DB.resolve()))
    except OSError:
        same = False
    return None if (same and not i_know) else _resolve(db)


def _conn(db: Path, *, migrate: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=rw", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    if migrate:
        # 副本库是生产库原样复制：生产库只读、从未迁移，缺 basis_backfill_log（2026-11-30 复核轮实锤：
        # Copy-Item 后直接 --self-check → no such table 退出 1）。走 store/db._migrate 幂等补表/索引
        # （schema IF NOT EXISTS，DDL 单一真源，不手写 ALTER）。生产库不在此隐式改 schema——即使带
        # --i-know-this-is-prod 也只 migrate=False，缺表就如实报错。
        from test_agent.store import db as _db
        _db._migrate(conn)
        conn.commit()
    return conn


def _is_prod(db: Path) -> bool:
    try:
        return os.path.normcase(str(_resolve(db).resolve())) == os.path.normcase(str(PROD_DB.resolve()))
    except OSError:
        return False


def load_cells(tags: set[str] | None = None) -> list[dict]:
    out = []
    for p in sorted(CELLS.glob("scale_*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if tags and d.get("tag") not in tags:
            continue
        if isinstance(d.get("task_id"), int):
            out.append(d)
    return out


def g_hits_of(cell: dict) -> tuple[set[str] | None, bool]:
    """(g_scores 检出用例名集合, 是否有 g_scores 文件)。口径同 scripts/basis_clause_impact.py。"""
    from basis_clause_impact import _g_score_file, _g_score_hits
    sc = _g_score_hits(_g_score_file(cell.get("key") or "", cell.get("tag") or "", cell["task_id"]))
    if not sc:
        return None, False
    return {t.split("::")[-1].split("[")[0] for t in sc.get("tests") or []}, True


def _has_log(conn, tid: int) -> bool:
    return conn.execute("SELECT COUNT(*) FROM basis_backfill_log WHERE task_id=?", (tid,)).fetchone()[0] > 0


def _write_backlog(conn, cell: dict, hyps: list[dict]) -> list[dict]:
    from test_agent.skills.basis_audit import audit_task
    hits, has_g = g_hits_of(cell)
    bl = audit_task(conn, cell["task_id"], hypotheses=hyps, g_hits=hits, g_available=has_g)
    for b in bl:
        conn.execute(INSERT_PENDING, (cell["task_id"], b["case_id"], b["field"], b["current"],
                                      b["suspected"], b["rule"], "rule", b["evidence"]))
    return bl


def cmd_audit(conn, cells: list[dict]) -> dict:
    """只出 backlog 落 pending（同任务已有行不重复落）。"""
    from test_agent.skills.basis_audit import load_hypotheses
    by_rule: collections.Counter = collections.Counter()
    per_cell: list[dict] = []
    for cell in cells:
        tid = cell["task_id"]
        if _has_log(conn, tid):
            continue
        hyps = load_hypotheses(conn, tid) if cell.get("tag") == "p1bb" else []
        bl = _write_backlog(conn, cell, hyps)
        by_rule.update(b["rule"] for b in bl)
        per_cell.append({"task_id": tid, "key": cell.get("key"), "tag": cell.get("tag"), "n": len(bl),
                         "by_rule": dict(collections.Counter(b["rule"] for b in bl))})
    conn.commit()
    return {"n_cells": len(per_cell), "n_new": sum(by_rule.values()), "by_rule": dict(sorted(by_rule.items())),
            "per_cell": per_cell}


def _apply(conn, rules: set[str], method: str) -> dict:
    """3a/3b 共用：pending ∧ rule∈rules → UPDATE test_cases + 留痕；test_cases 现值≠before → rejected。"""
    n = 0
    by_rule: collections.Counter = collections.Counter()
    for r in conn.execute("SELECT * FROM basis_backfill_log WHERE status='pending' ORDER BY id").fetchall():
        if r["rule"] not in rules:
            continue
        cur = conn.execute("SELECT expected_basis FROM test_cases WHERE id=?", (r["case_id"],)).fetchone()
        if cur is None or (cur["expected_basis"] or "") != (r["before"] or ""):
            conn.execute("UPDATE basis_backfill_log SET status='rejected', "
                         "evidence=COALESCE(evidence,'')||? WHERE id=?",
                         (' {"reject_reason": "test_cases 现值≠before"}', r["id"]))
            continue
        ev = json.loads(r["evidence"] or "{}")
        src = {"kind": method, "rule": r["rule"], "from": r["before"],
               **({"hyp": ev.get("hyp")} if method == "inherit" else {})}
        conn.execute("UPDATE test_cases SET expected_basis=?, basis_source=? WHERE id=?",
                     (r["after"], json.dumps(src, ensure_ascii=False), r["case_id"]))
        conn.execute("UPDATE basis_backfill_log SET status='applied', method=? WHERE id=?", (method, r["id"]))
        by_rule[r["rule"]] += 1
        n += 1
    conn.commit()
    return {"n_applied": n, "by_rule": dict(sorted(by_rule.items()))}


def cmd_rollback(conn) -> dict:
    n = 0
    for r in conn.execute("SELECT * FROM basis_backfill_log WHERE status='applied' ORDER BY id DESC").fetchall():
        conn.execute("UPDATE test_cases SET expected_basis=?, basis_source=NULL WHERE id=? AND expected_basis=?",
                     (r["before"], r["case_id"], r["after"]))
        conn.execute("UPDATE basis_backfill_log SET status='rolled_back' WHERE id=?", (r["id"],))
        n += 1
    conn.commit()
    return {"n_rolled_back": n}


def _lanes(conn, tid: int) -> list[dict]:
    from test_agent.skills.defect_handoff import load_defects
    return load_defects(conn, tid)


def cmd_verify(conn, cells: list[dict]) -> dict:
    """补打前（applied log 的 before）vs 补打后（库现状）lane 重算 → basis×lane 转移矩阵 + 真缺陷保护核查。"""
    from test_agent.skills import expectation_audit as ea
    tids = sorted({c["task_id"] for c in cells})
    before_basis = {(r["task_id"], r["case_id"]): r["before"] for r in conn.execute(
        "SELECT task_id, case_id, before FROM basis_backfill_log WHERE status='applied'").fetchall()}
    basis_tr: collections.Counter = collections.Counter()
    lane_tr: collections.Counter = collections.Counter()
    basis_lane: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    defect = {"before": 0, "after": 0}
    g = {"cells": 0, "entries": 0, "stayed_defect": 0, "harmed": []}
    moves: list[dict] = []
    per_cell: list[dict] = []
    for cell in cells:
        tid = cell["task_id"]
        if tid not in tids:
            continue
        req = (conn.execute("SELECT requirement_text FROM test_tasks WHERE id=?", (tid,)).fetchone() or [""])[0] or ""
        hits, _ = g_hits_of(cell)
        idx = {r["name"]: r for r in conn.execute(
            "SELECT c.id, c.name, c.expected, c.expected_basis FROM test_cases c "
            "JOIN test_scripts s ON s.id=c.script_id WHERE s.task_id=? ORDER BY s.version ASC, c.id ASC", (tid,))}
        cd = {"task_id": tid, "key": cell.get("key"), "tag": cell.get("tag"), "defect_before": 0, "defect_after": 0}
        for d in _lanes(conn, tid):
            row = idx.get(d["name"])
            after_basis = ((row["expected_basis"] if row else None) or d["basis"] or "")
            old_basis = before_basis.get((tid, row["id"] if row else None))
            new_lane = "dispute" if ea.is_unfounded(after_basis, d["expected"] or "", req) else "defect"
            old_lane = new_lane if old_basis is None else _lane_of(old_basis, d["expected"] or "", req)
            if old_basis is not None:
                basis_tr[(old_basis, after_basis)] += 1
                basis_lane[old_basis][f"{after_basis} → {new_lane}"] += 1
                moves.append({"task_id": tid, "name": d["name"], "basis": f"{old_basis}→{after_basis}",
                              "lane": f"{old_lane}→{new_lane}"})
            lane_tr[(old_lane, new_lane)] += 1
            defect["before"] += old_lane == "defect"
            defect["after"] += new_lane == "defect"
            cd["defect_before"] += old_lane == "defect"
            cd["defect_after"] += new_lane == "defect"
            if cell.get("key") == "corpus-001" and hits and d["name"] in hits:
                g["entries"] += 1
                g["stayed_defect"] += new_lane == "defect"
                if new_lane != "defect":
                    g["harmed"].append({"task_id": tid, "name": d["name"], "basis": after_basis})
        g["cells"] += bool(cell.get("key") == "corpus-001" and hits)
        per_cell.append(cd)
    unverifiable = [m for m in moves if m["lane"] == "defect→dispute"
                    and next((c["key"] for c in cells if c["task_id"] == m["task_id"]), "") != "corpus-001"]
    return {"n_cells": len(per_cell), "defect_lane": defect,
            "basis_transitions": {f"{a}→{b}": v for (a, b), v in sorted(basis_tr.items())},
            "lane_transitions": {f"{a}→{b}": v for (a, b), v in sorted(lane_tr.items())},
            "basis_x_lane": {b: dict(sorted(c.items())) for b, c in sorted(basis_lane.items())},
            "corpus001_g_true": g, "moves": moves, "per_cell": per_cell,
            # 无 g_scores 的项目（js-calc/go/coupon/corpus-003）defect→dispute 条目身份不可核，单列不冒充保护成功
            "defect_to_dispute_unverifiable": unverifiable}


def _lane_of(basis: str, expected: str, req: str) -> str:
    from test_agent.skills import expectation_audit as ea
    return "dispute" if ea.is_unfounded(basis, expected, req) else "defect"


def cmd_self_check(conn) -> dict:
    """自证三样本（任务书 §2.A4）：审计 → 补打 → 重算 lane，逐条给证据。要求库是干净副本（无 log 行）。
    只审计/补打涉及的任务：tid 2897、coupon 三格、corpus-001 全部格（含无 g_scores 的格作对照）。"""
    from test_agent.skills.basis_audit import audit_task, load_hypotheses, true_defect_protected
    all_cells = load_cells()
    c001 = [c for c in all_cells if c.get("key") == "corpus-001"]
    cells = [c for c in all_cells if c["task_id"] == TID_2897 or c["task_id"] in FP_TIDS] + c001
    # ① tid 2897：审计器直出
    bl = audit_task(conn, TID_2897, hypotheses=load_hypotheses(conn, TID_2897), g_available=False)
    r3 = [b for b in bl if b.get("name") == TID_2897_CASE and b["rule"] == "R3"]
    s1 = {"target": TID_2897_CASE, "r3_hit": bool(r3), "suspected": r3[0]["suspected"] if r3 else None,
          "evidence": r3[0]["evidence"] if r3 else None,
          "other_R3": [b.get("name") for b in bl if b["rule"] == "R3" and b.get("name") != TID_2897_CASE],
          "all_rules_on_target": sorted(b["rule"] for b in bl if b.get("name") == TID_2897_CASE)}
    s1["pass"] = bool(r3) and r3[0]["suspected"] == "惯例"
    # 补打前快照
    before = {c["task_id"]: _lanes(conn, c["task_id"]) for c in cells}
    c001_def_before = sum(1 for c in c001 for d in before[c["task_id"]] if d["lane"] == "defect")
    fp_before = {t: [d for d in before[t] if d["lane"] == "defect"] for t in FP_TIDS}
    # 落 backlog → 补打
    for c in cells:
        if not _has_log(conn, c["task_id"]):
            _write_backlog(conn, c, load_hypotheses(conn, c["task_id"]))
    conn.commit()
    inh = _apply(conn, {"R2"}, "inherit")
    rul = _apply(conn, {"R1", "R3", "R5"}, "rule")
    # ② corpus-001：defect lane 条数不减 ∧ g_scores 命中条目零推离
    harmed, c001_def_after = [], 0
    for c in c001:
        hits, _ = g_hits_of(c)
        old_def = {d["name"] for d in before[c["task_id"]] if d["lane"] == "defect"}
        for d in _lanes(conn, c["task_id"]):
            c001_def_after += d["lane"] == "defect"
            if hits and d["name"] in hits and d["name"] in old_def and d["lane"] != "defect":
                harmed.append({"task_id": c["task_id"], "name": d["name"], "basis": d["basis"]})
    s2 = {"cells": len(c001), "defect_before": c001_def_before, "defect_after": c001_def_after,
          "g_true_harmed": harmed, "pass": c001_def_after >= c001_def_before and not harmed}
    # ③ coupon 三格：失败条目全部被 R3（惯例断言）或 R5（自报需求明示但不可溯）命中 ∧ 补打后 defect lane=0。
    #    两条路都落 dispute；basis=需求明示 的条目按设计表 §8.1 走 R5（R3 只对推断/推导发），逐条列命中规则。
    s3, ok3 = {}, True
    for t in FP_TIDS:
        names = {d["name"] for d in fp_before[t]}
        hit_rules = {}
        for r in conn.execute(
                "SELECT l.rule, l.status, tc.name, tc.expected_basis FROM basis_backfill_log l "
                "JOIN test_cases tc ON tc.id=l.case_id WHERE l.task_id=? AND l.status='applied'", (t,)):
            if r["name"] in names:
                hit_rules.setdefault(r["name"], []).append(f"{r['rule']}→{r['expected_basis']}")
        still = [{"name": d["name"], "basis": d["basis"]} for d in _lanes(conn, t) if d["lane"] == "defect"]
        s3[str(t)] = {"defect_entries_before": sorted(names), "hits": hit_rules,
                      "defect_after": still, "lanes_after": [d["lane"] for d in _lanes(conn, t)]}
        ok3 = ok3 and bool(names) and set(hit_rules) == names and not still
    s3["pass"] = ok3
    return {"db": str(conn.execute("PRAGMA database_list").fetchone()[2]), "s1_tid2897": s1, "s2_corpus001": s2,
            "s3_coupon_fp": s3, "apply": {"inherit": inh, "rules": rul},
            "all_pass": s1["pass"] and s2["pass"] and ok3}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(COPY_DB))
    ap.add_argument("--i-know-this-is-prod", action="store_true")
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--apply-inherit", action="store_true", dest="apply_inherit")
    ap.add_argument("--apply-rules", action="store_true", dest="apply_rules")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--self-check", action="store_true", dest="self_check")
    ap.add_argument("--rollback", action="store_true")
    ap.add_argument("--tags", default=",".join(sorted(DRILL_TAGS)))
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    if not any((args.audit, args.apply_inherit, args.apply_rules, args.verify, args.self_check, args.rollback)):
        print(__doc__)
        return 2
    db = _guard(Path(args.db), args.i_know_this_is_prod)
    if db is None:
        print(f"[停] --db 指向生产库 {PROD_DB} 且未带 --i-know-this-is-prod → 拒绝（退出 2）。")
        return 2
    if not db.exists():
        print(f"[停] 库不存在：{db}（先复制生产库为副本：Copy-Item data/test_agent.db data/test_agent_copy_d4.db）")
        return 2
    tags = {t.strip() for t in args.tags.split(",") if t.strip()} or None
    conn = _conn(db, migrate=not _is_prod(db))
    try:
        out: dict = {"db": str(db), "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds")}
        rc = 0
        if args.audit:
            out["audit"] = cmd_audit(conn, load_cells(tags))
            a = out["audit"]
            print(f"[audit] 格 {a['n_cells']} / backlog {a['n_new']} 条：{a['by_rule']}")
        if args.apply_inherit:
            out["apply_inherit"] = _apply(conn, {"R2"}, "inherit")
            print(f"[apply-inherit] {out['apply_inherit']}")
        if args.apply_rules:
            out["apply_rules"] = _apply(conn, {"R1", "R3", "R5"}, "rule")
            print(f"[apply-rules] {out['apply_rules']}")
        if args.rollback:
            out["rollback"] = cmd_rollback(conn)
            print(f"[rollback] {out['rollback']}")
        if args.verify:
            out["verify"] = cmd_verify(conn, load_cells(tags))
            v = out["verify"]
            print(f"[verify] 格 {v['n_cells']} | defect lane 前 {v['defect_lane']['before']} → 后 {v['defect_lane']['after']}")
            print(f"[basis 转移] {v['basis_transitions']}")
            print(f"[lane 转移] {v['lane_transitions']}")
            print(f"[basis×lane] {json.dumps(v['basis_x_lane'], ensure_ascii=False)}")
            print(f"[corpus-001 g_scores 真缺陷] 可核格 {v['corpus001_g_true']['cells']} / 条目 {v['corpus001_g_true']['entries']}"
                  f" / 留 defect {v['corpus001_g_true']['stayed_defect']} / 被推离 {len(v['corpus001_g_true']['harmed'])}")
            for h in v["corpus001_g_true"]["harmed"]:
                print(f"   HARM t{h['task_id']} {h['name']} → basis={h['basis']}")
            print(f"[defect→dispute 身份不可核（无 g_scores 项目）] {len(v['defect_to_dispute_unverifiable'])} 条")
            for m in v["defect_to_dispute_unverifiable"]:
                print(f"   t{m['task_id']} {m['name']} [{m['basis']}]")
        if args.self_check:
            res = cmd_self_check(conn)
            out["self_check"] = res
            print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
            rc = 0 if res["all_pass"] else 1
        outp = Path(args.out).resolve()
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"[out] {outp}")
        return rc
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
