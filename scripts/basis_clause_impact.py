# -*- coding: utf-8 -*-
"""阶段 2·D2 子句级对齐（MTA_BASIS_CLAUSE）影响面回放——只读、零 API。

对 data/reports/agentloop_scale/cells/scale_*.json 全部 task_id：
  1. 用例层：test_cases（最新版本）逐条算旧/新 _req_supports 与 is_unfounded → 可溯转移矩阵；
  2. 缺陷清单层：defect_handoff.load_defects（旗标关=旧 lane；旗标开=新 lane）→ lane 转移矩阵、defect lane 条数变化；
  3. 单列 tid 2897（J2-ext 触发格）与 corpus-001 真缺陷条目（g_scores 命中格 ∧ expected 含 "64"/"False"）；
  4. 真缺陷零误伤核查（2026-11-30 复核后补）：对**全部** g_scores 命中格，旧 defect lane ∧ 名在检出用例名单
     的条目，新 lane 必须仍为 defect；无 g_scores 的格（如 js-calc）身份不可核，单列计数；
  5. 验收判定：tid 2897 新版不可溯（并标旧口径是否本就不可溯＝空洞通过）；corpus-001 真缺陷条目
     字面可溯数（如实报，新旧口径）与 lane 不减；defect lane 条数变化 ≤±10%；真缺陷零误伤；
     双向转移数（defect→dispute / dispute→defect，后者 2026-11-30 第 2 轮加自述假设排除规则后应为 0）。

用法：
  D:\\Users\\xianggu\\anaconda3\\python.exe -I scripts/basis_clause_impact.py            # 全部格
  D:\\Users\\xianggu\\anaconda3\\python.exe -I scripts/basis_clause_impact.py --tags p1bb --no-out
生产库只读（sqlite URI mode=ro）；进程内临时把 config.BASIS_CLAUSE_ENABLED 置 True 算"新"，不落盘、不发网络请求。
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
CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
DB_DEFAULT = ROOT / "data" / "test_agent.db"
OUT_DEFAULT = ROOT / "data" / "reports" / "agentloop_scale" / "basis_clause_impact.json"
CORPUS_TRUE_DEFECT_MARKERS = ("64", "False")      # 任务书口径：corpus-001 真缺陷 expected 含 "64"/"False"
LANE_TOLERANCE = 0.10


def _conn(db: Path):
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_cells(tags: set[str] | None) -> list[dict]:
    out = []
    for p in sorted(CELLS.glob("scale_*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if tags and d.get("tag") not in tags:
            continue
        if not isinstance(d.get("task_id"), int):
            continue
        d["_file"] = p.name
        out.append(d)
    return out


def _g_score_file(key: str, tag: str, tid: int) -> Path | None:
    """与 scripts/agentloop_d0_signals.py 同口径：标签依次尝试 tag / abon|aboff / p1bb / p0a / p0b。"""
    gd = ROOT / "data" / "corpus" / key / "g_scores"
    labels = [tag, {"on": "abon", "off": "aboff"}.get(tag, tag), "p1bb", "p0a", "p0b"]
    seen: set[str] = set()
    for lab in labels:
        if lab in seen:
            continue
        seen.add(lab)
        f = gd / f"{lab}_t{tid}.json"
        if f.exists():
            return f
    return None


def _g_score_hits(f: Path | None) -> dict | None:
    if f is None:
        return None
    try:
        sc = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return None
    det = sc.get("detection") or {}
    hit = [k for k, v in det.items() if isinstance(v, dict) and v.get("detected")]
    # 节点 id 形如 …/test_gen_r1.py::test_x[参数] → 取函数名，剥参数后缀
    tests = sorted({t.split("::")[-1].split("[")[0].strip()
                    for k in hit for t in (det[k].get("tests") or [])})
    return {"file": f.name, "hit": hit, "tests": tests, "detection_rate": sc.get("detection_rate")}


def _clause_diag(expected: str, req_text: str) -> list[dict]:
    """转移条目的子句级诊断：每条含结论子句的 数字/数字命中/词锚，让 move 证据自含。"""
    import re
    from test_agent.skills import expectation_audit as ea
    req_low = (req_text or "").lower()
    out = []
    for cl in ea._clauses(expected or ""):
        if not ea._clause_has_conclusion(cl):
            continue
        nums = ea._CLAUSE_NUM_RE.findall(cl)
        out.append({"cl": cl[:80], "nums": nums,
                    "num_hit": [n for n in nums if re.search(rf"(?<![\d.]){n}(?![\d.])", req_text or "")],
                    "word": ea._word_signals(cl, req_text or "", req_low),
                    "assumed": bool(ea._CLAUSE_ASSUMED_RE.search(cl))})
    return out


def _cases(conn, tid: int) -> list[dict]:
    """任务登记用例（最新版本胜出，同 defect_handoff._load_case_index 口径）。"""
    rows = conn.execute(
        """SELECT c.name, c.expected, c.expected_basis FROM test_cases c
           JOIN test_scripts s ON s.id=c.script_id WHERE s.task_id=?
           ORDER BY s.version ASC, c.id ASC""", (tid,)).fetchall()
    idx: dict[str, dict] = {}
    for r in rows:
        idx[r["name"]] = {"name": r["name"], "expected": r["expected"] or "", "basis": r["expected_basis"] or ""}
    return list(idx.values())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DB_DEFAULT))
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    ap.add_argument("--no-out", action="store_true", help="不写 JSON，只打印")
    ap.add_argument("--tags", default="", help="逗号分隔，只回放这些 tag")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    if (os.environ.get("MTA_BASIS_CLAUSE") or "").strip().lower() not in ("", "0", "false", "no", "off"):
        print("[停] 环境里 MTA_BASIS_CLAUSE 已开，回放需要以关态为基线——请先 unset。")
        return 2
    from test_agent import config
    from test_agent.skills import expectation_audit as ea
    from test_agent.skills.defect_handoff import load_defects
    assert config.BASIS_CLAUSE_ENABLED is False, "基线必须为关态"
    conn = _conn(Path(args.db))
    tags = {t.strip() for t in args.tags.split(",") if t.strip()} or None
    cells = load_cells(tags)
    tids = sorted({d["task_id"] for d in cells})
    if not tids:
        print("[停] 没有可回放的格。")
        return 2

    # ---- 1/2. 逐格：关态=旧，开态=新（真实分流路径） ----
    case_tr = collections.Counter()            # (old, new) 可溯
    case_tr_by_basis = collections.defaultdict(collections.Counter)
    lane_tr = collections.Counter()            # (old_lane, new_lane)
    lane_by_tag = collections.defaultdict(lambda: {"old_defect": 0, "new_defect": 0, "n": 0})
    moves: list[dict] = []
    per_tid_2897: list[dict] = []
    corpus001: list[dict] = []
    g_true: list[dict] = []                   # 全 g_scores 命中格：旧 defect ∧ 名在检出用例名单
    g_cells: list[dict] = []                  # 逐格 g_scores 可核性
    req_of: dict[int, str] = {}
    cases_of: dict[int, list[dict]] = {}
    for tid in tids:
        row = conn.execute("SELECT requirement_text, project_id FROM test_tasks WHERE id=?", (tid,)).fetchone()
        if row is None:
            continue
        req = row["requirement_text"] or ""
        req_of[tid] = req
        cell = next(d for d in cells if d["task_id"] == tid)
        cases = _cases(conn, tid)
        cases_of[tid] = cases
        gs = _g_score_hits(_g_score_file(cell.get("key") or "", cell.get("tag", ""), tid))
        gtests = set(gs["tests"]) if gs else set()
        gc = {"task_id": tid, "tag": cell.get("tag"), "key": cell.get("key"),
              "g_score": gs["file"] if gs else None, "old_defect": 0, "new_defect": 0,
              "g_true_old": 0, "g_true_new": 0}
        g_cells.append(gc)
        for c in cases:
            old = ea._req_supports(c["expected"], req)
            config.BASIS_CLAUSE_ENABLED = True
            try:
                new = ea._req_supports(c["expected"], req)
                new_unf = ea.is_unfounded(c["basis"], c["expected"], req)
            finally:
                config.BASIS_CLAUSE_ENABLED = False
            old_unf = ea.is_unfounded(c["basis"], c["expected"], req)
            case_tr[(old, new)] += 1
            case_tr_by_basis[c["basis"] or "（未登记）"][(old, new)] += 1
            c.update(old=old, new=new, old_unfounded=old_unf, new_unfounded=new_unf)
        old_def = load_defects(conn, tid)
        config.BASIS_CLAUSE_ENABLED = True
        try:
            new_def = load_defects(conn, tid)
        finally:
            config.BASIS_CLAUSE_ENABLED = False
        new_by = {d["name"]: d for d in new_def}
        lb = lane_by_tag[cell.get("tag", "?")]
        lb["n"] += 1
        for d in old_def:
            nd = new_by.get(d["name"], d)
            lane_tr[(d["lane"], nd["lane"])] += 1
            lb["old_defect"] += d["lane"] == "defect"
            lb["new_defect"] += nd["lane"] == "defect"
            gc["old_defect"] += d["lane"] == "defect"
            gc["new_defect"] += nd["lane"] == "defect"
            if d["lane"] == "defect" and d["name"] in gtests:
                gc["g_true_old"] += 1
                gc["g_true_new"] += nd["lane"] == "defect"
                g_true.append({"task_id": tid, "tag": cell.get("tag"), "key": cell.get("key"),
                               "g_score": gs["file"], "name": d["name"], "basis": d["basis"],
                               "lane_old": "defect", "lane_new": nd["lane"],
                               "expected": (d["expected"] or "")[:160]})
            if d["lane"] != nd["lane"]:
                moves.append({"task_id": tid, "tag": cell.get("tag"), "key": cell.get("key"), "name": d["name"],
                              "basis": d["basis"], "old": d["lane"], "new": nd["lane"],
                              "clauses": _clause_diag(d["expected"] or "", req),
                              "expected": (d["expected"] or "")[:160]})
            if tid == 2897:
                per_tid_2897.append({"task_id": tid, "tag": cell.get("tag"), "name": d["name"], "basis": d["basis"],
                                     "expected": d["expected"], "lane_old": d["lane"], "lane_new": nd["lane"]})
        # ---- 3b. corpus-001 真缺陷条目 ----
        if cell.get("key") == "corpus-001":
            if gs and gs["hit"]:
                for d in old_def:
                    exp = d["expected"] or ""
                    if any(m in exp for m in CORPUS_TRUE_DEFECT_MARKERS):
                        nd = new_by.get(d["name"], d)
                        case = next((c for c in cases_of.get(tid, []) if c["name"] == d["name"]), {})
                        corpus001.append({"task_id": tid, "tag": cell.get("tag"), "g_score": gs["file"],
                                          "g_hit": gs["hit"], "in_g_tests": d["name"] in gs["tests"],
                                          "name": d["name"], "basis": d["basis"], "lane_old": d["lane"], "lane_new": nd["lane"],
                                          "traceable_old": case.get("old"), "traceable_new": case.get("new"),
                                          "expected": exp[:160]})
    # tid 2897 用例层可溯
    for c in cases_of.get(2897, []):
        for r in per_tid_2897:
            if r["name"] == c["name"]:
                r["traceable_old"], r["traceable_new"] = c["old"], c["new"]

    # ---- 汇总 ----
    old_def_n = sum(v["old_defect"] for v in lane_by_tag.values())
    new_def_n = sum(v["new_defect"] for v in lane_by_tag.values())
    delta = (new_def_n - old_def_n) / old_def_n if old_def_n else 0.0
    tr_old = sum(v for (o, n), v in case_tr.items() if o)
    tr_new = sum(v for (o, n), v in case_tr.items() if n)
    n_cases = sum(case_tr.values())
    c001 = corpus001
    c001_old_def = sum(1 for r in c001 if r["lane_old"] == "defect")
    c001_new_def = sum(1 for r in c001 if r["lane_new"] == "defect")
    t2897_old_true = sum(1 for r in per_tid_2897 if r["traceable_old"] is True)
    t2897_new_true = sum(1 for r in per_tid_2897 if r["traceable_new"] is True)
    g_harmed = [r for r in g_true if r["lane_new"] != "defect"]
    g_unverifiable = [gc for gc in g_cells if gc["g_score"] is None and gc["old_defect"]]
    verdict = {
        "tid2897_new_untraceable": bool(per_tid_2897) and t2897_new_true == 0,
        "tid2897_old_true": t2897_old_true, "tid2897_new_true": t2897_new_true, "tid2897_n": len(per_tid_2897),
        "tid2897_hollow_pass": bool(per_tid_2897) and t2897_old_true == 0 and t2897_new_true == 0,
        "tid2897_lane": sorted({f"{r['lane_old']}->{r['lane_new']}" for r in per_tid_2897}),
        # 任务书字面口径：corpus-001 真缺陷条目"全部仍可溯"——新旧口径下可溯数如实报，不改读
        "corpus001_traceable_literal": {"old_true": sum(1 for r in c001 if r["traceable_old"]),
                                        "new_true": sum(1 for r in c001 if r["traceable_new"]), "n": len(c001),
                                        "pass": bool(c001) and all(r["traceable_new"] is True for r in c001)},
        "corpus001_defect_lane_not_reduced": (c001_new_def >= c001_old_def
                                               and all(r["lane_old"] == r["lane_new"] for r in c001)),
        "defect_lane_delta_pct": round(delta * 100, 2),
        "defect_lane_within_10pct": abs(delta) <= LANE_TOLERANCE,
        # 不依赖 g_scores 的硬指标：任何 defect lane 条目被推到 dispute 的条数（真假缺陷一并计）
        "defect_to_dispute_moves": sum(1 for m in moves if m["old"] == "defect" and m["new"] == "dispute"),
        # 反向转移（dispute→defect）：D2 收紧意图下应为 0；2026-11-30 第 2 轮复核实锤 t2759 自述假设子句蹭词锚 → 已加排除规则
        "dispute_to_defect_moves": sum(1 for m in moves if m["old"] == "dispute" and m["new"] == "defect"),
        "g_true_zero_harm": {"n_cells_with_gs": sum(1 for gc in g_cells if gc["g_score"]),
                             "n_true_entries": len(g_true), "n_harmed": len(g_harmed),
                             "pass": len(g_harmed) == 0,
                             "unverifiable_cells_no_gscores": len(g_unverifiable),
                             "unverifiable_old_defect_entries": sum(gc["old_defect"] for gc in g_unverifiable)},
    }
    out = {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "db": str(args.db), "n_cells": len(tids), "n_cases": n_cases,
        "traceable": {"old_true": tr_old, "new_true": tr_new,
                      "matrix": {f"{o}->{n}": v for (o, n), v in sorted(case_tr.items())},
                      "by_basis": {b: {f"{o}->{n}": v for (o, n), v in sorted(c.items())} for b, c in sorted(case_tr_by_basis.items())}},
        "lane": {"old_defect": old_def_n, "new_defect": new_def_n, "delta_pct": round(delta * 100, 2),
                 "matrix": {f"{o}->{n}": v for (o, n), v in sorted(lane_tr.items())},
                 "by_tag": {t: dict(v) for t, v in sorted(lane_by_tag.items())}, "moves": moves},
        "tid_2897": {"requirement": req_of.get(2897, ""), "entries": per_tid_2897},
        "corpus001_true_defect": {"definition": "corpus-001 ∧ g_scores 命中格 ∧ load_defects 条目 expected 含 '64'/'False'",
                                  "n_cells": len({r["task_id"] for r in c001}), "n_entries": len(c001),
                                  "old_defect": c001_old_def, "new_defect": c001_new_def,
                                  "traceable_old_true": verdict["corpus001_traceable_literal"]["old_true"],
                                  "traceable_new_true": verdict["corpus001_traceable_literal"]["new_true"],
                                  "in_g_tests": sum(1 for r in c001 if r["in_g_tests"]), "entries": c001},
        "g_true_zero_harm": {**verdict["g_true_zero_harm"], "harmed": g_harmed,
                             "unverifiable_cells": g_unverifiable,
                             "by_key": {k: {"cells": sum(1 for gc in g_cells if gc["key"] == k and gc["g_score"]),
                                            "true_entries": sum(1 for r in g_true if r["key"] == k),
                                            "harmed": sum(1 for r in g_harmed if r["key"] == k)}
                                        for k in sorted({(gc["key"] or "?") for gc in g_cells})}},
        "verdict": verdict,
    }
    print(f"[cells] {len(tids)} 格 / 用例 {n_cases} 条 / 缺陷清单 {sum(lane_tr.values())} 条")
    print(f"[可溯] 旧 {tr_old} → 新 {tr_new}；转移矩阵 {out['traceable']['matrix']}")
    print(f"[lane] defect {old_def_n} → {new_def_n}（{delta*100:+.2f}%）；转移 {out['lane']['matrix']}")
    for m in moves:
        print(f"   move t{m['task_id']} {m['tag']}/{m['key']} [{m['basis']}] {m['old']}->{m['new']} | {m['name']} | {m['expected'][:100]}")
        for d in m["clauses"]:
            print(f"      nums={d['nums']} num_hit={d['num_hit']} word={d['word']} assumed={d['assumed']} :: {d['cl']}")
    print(f"[tid 2897] 需求 {len(req_of.get(2897, ''))} 字 | 可溯 旧 True {t2897_old_true} / 新 True {t2897_new_true} / n {len(per_tid_2897)}"
          f"{'（空洞通过：旧口径本就全不可溯）' if verdict['tid2897_hollow_pass'] else ''}")
    for r in per_tid_2897:
        print(f"   [{r['basis']}] {r['name']} | 可溯 旧={r['traceable_old']} 新={r['traceable_new']} | lane {r['lane_old']}->{r['lane_new']}")
        print(f"      expected: {(r['expected'] or '')[:120]}")
    print(f"[corpus-001 真缺陷] 格 {out['corpus001_true_defect']['n_cells']} / 条目 {len(c001)}（名在 g_scores 检出用例里 {out['corpus001_true_defect']['in_g_tests']}）"
          f" | defect lane {c001_old_def}->{c001_new_def} | 可溯(字面) 旧 True {verdict['corpus001_traceable_literal']['old_true']} / 新 True {verdict['corpus001_traceable_literal']['new_true']}")
    for r in c001:
        print(f"   t{r['task_id']} {r['tag']} [{r['basis']}] {r['name'][:40]} | 可溯 {r['traceable_old']}->{r['traceable_new']} | lane {r['lane_old']}->{r['lane_new']} | {r['expected'][:70]}")
    gz = verdict["g_true_zero_harm"]
    print(f"[真缺陷零误伤·全 g_scores 命中格] 可核格 {gz['n_cells_with_gs']} / 真缺陷条目 {gz['n_true_entries']} / 被推离 defect {gz['n_harmed']}"
          f" | 无 g_scores 不可核格 {gz['unverifiable_cells_no_gscores']}（旧 defect 条目 {gz['unverifiable_old_defect_entries']}）")
    print(f"   by_key {json.dumps(out['g_true_zero_harm']['by_key'], ensure_ascii=False)}")
    for r in g_harmed:
        print(f"   HARM t{r['task_id']} {r['tag']}/{r['key']} [{r['basis']}] {r['name']} defect->{r['lane_new']} | {r['expected'][:80]}")
    print("[验收判定]", json.dumps(verdict, ensure_ascii=False))
    print(f"[硬指标] defect→dispute 转移 {verdict['defect_to_dispute_moves']} 条 / dispute→defect 反向转移 {verdict['dispute_to_defect_moves']} 条（全 {len(tids)} 格，不依赖 g_scores）")
    if not args.no_out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[out] {Path(args.out).relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
