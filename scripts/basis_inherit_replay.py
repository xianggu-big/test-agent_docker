# -*- coding: utf-8 -*-
"""阶段 2·D1 依据透传（MTA_BASIS_INHERIT）离线回放——只读、零 API。

对 data/reports/agentloop_scale/cells/scale_p1bb_*.json（默认 tag=p1bb，35 格）：
  1. 从 agent_steps.decision_json（mode=strategy ∧ action_type=finish，取最后一行）取 strategy.hypotheses；
  2. 对 test_cases（最新版本胜出，同 defect_handoff._load_case_index 口径）回放**同一规则**
     gen_tests.inherit_basis（纯函数、不看旗标——旗标只在生产入口 _inherit_basis_from_hypotheses 把门）；
  3. 读数：用例层「需求明示」占比 前/后（总体+分项目）；继承来源分布（single/overlap/overlap_tie/conservative）；
     「命中靶点却标推断」= dispute lane 条目里命中了 需求明示/文档 假设、回放后 basis 仍属无据集的（应为 0，否则逐条列原因）；
     误配率 = 误配命中对 ÷ 全部命中对，误配对 := 其假设同一靶点匹配 >3 用例 ∨ 用例 expected 与 h.expected 零 2-gram 重叠
     （任务书：>10% → 匹配加文件限定再回放一次——本脚本两遍都跑：base / file_constraint；文件限定在此数据上惰性，
     实际采用的收紧项是 expected 重叠门 overlap_gate，被门挡下的条目单列）；
  4. lane 转移矩阵（旧=load_defects 现状；新=basis 回放后 is_unfounded 重算）+ g_scores 真缺陷零推离核查。
生产库只读（sqlite URI mode=ro）；不落盘、不发网络请求、不起服务。
用法： D:\\Users\\xianggu\\anaconda3\\python.exe -I scripts/basis_inherit_replay.py [--tags p1bb] [--no-out]
"""
from __future__ import annotations

import argparse
import collections
import copy
import datetime
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))     # 复用 A2 回放的 g_scores 口径
CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
DB_DEFAULT = ROOT / "data" / "test_agent.db"
OUT_DEFAULT = ROOT / "data" / "reports" / "agentloop_scale" / "basis_inherit_replay.json"
MISMATCH_THRESHOLD = 0.10
BROAD_TARGET_CASES = 3          # 「同一靶点匹配 >3 用例」
REQ_EXPLICIT = "需求明示"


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
        out.append(d)
    return out


def hypotheses_of(conn, tid: int) -> list[dict]:
    """最后一行 finish 步的 strategy.hypotheses（AL-5 泛指闸会让首行 finish allowed=0）。"""
    r = conn.execute(
        """SELECT s.decision_json FROM agent_steps s JOIN agent_runs r ON r.id=s.run_id
           WHERE r.task_id=? AND s.mode='strategy' AND s.action_type='finish'
           ORDER BY s.id DESC LIMIT 1""", (tid,)).fetchone()
    if not r or not r["decision_json"]:
        return []
    try:
        a = json.loads(r["decision_json"])
    except ValueError:
        return []
    hs = ((a.get("strategy") or {}).get("hypotheses") or [])
    return [h for h in hs if isinstance(h, dict)]


def cases_of(conn, tid: int) -> list[dict]:
    """任务登记用例（最新版本胜出，同 defect_handoff._load_case_index 口径）。"""
    rows = conn.execute(
        """SELECT c.name, c.content, c.steps, c.expected, c.expected_basis
           FROM test_cases c JOIN test_scripts s ON s.id=c.script_id
           WHERE s.task_id=? ORDER BY s.version ASC, c.id ASC""", (tid,)).fetchall()
    idx: dict[str, dict] = {}
    for r in rows:
        idx[r["name"]] = {"name": r["name"], "code": r["content"] or "", "content": r["content"] or "",
                          "steps": r["steps"] or "", "expected": r["expected"] or "",
                          "expected_basis": r["expected_basis"] or ""}
    return list(idx.values())


def _pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 2) if d else 0.0


def _replay_pass(conn, cells: list[dict], *, file_constraint: bool) -> dict:
    from test_agent.skills import expectation_audit as ea
    from test_agent.skills import gen_tests as gt
    from test_agent.skills.defect_handoff import load_defects
    from basis_clause_impact import _g_score_file, _g_score_hits

    basis_before: collections.Counter = collections.Counter()
    basis_after: collections.Counter = collections.Counter()
    trans: collections.Counter = collections.Counter()                 # (from, to)
    resolved: collections.Counter = collections.Counter()
    share_by_key: dict[str, dict] = collections.defaultdict(lambda: {"n": 0, "before": 0, "after": 0})
    lane_tr: collections.Counter = collections.Counter()                # (old_lane, new_lane)
    lane_defect = {"old": 0, "new": 0}
    still_inferred: list[dict] = []          # 命中靶点却标推断（回放后仍无据）
    matched_pairs = 0
    mismatch_pairs: list[dict] = []
    broad: list[dict] = []                   # 同一靶点匹配 >3 用例
    zero_overlap: list[dict] = []
    g_true: list[dict] = []
    g_harmed: list[dict] = []
    gate_skipped: list[dict] = []          # 重叠门挡下（靶点命中但 expected 与所选假设零重叠）
    lane_moves: list[dict] = []            # lane 转移条目（含与所选假设的重叠度）
    records_n = 0
    per_cell: list[dict] = []
    unfounded_flag = ("常识", "模型推断", "推断", "约定", "惯常", "惯例", "", None)

    for cell in cells:
        tid = cell["task_id"]
        trow = conn.execute("SELECT requirement_text FROM test_tasks WHERE id=?", (tid,)).fetchone()
        if trow is None:
            continue
        req = trow["requirement_text"] or ""
        hyps = hypotheses_of(conn, tid)
        cases = cases_of(conn, tid)
        key = cell.get("key") or "?"
        sk = share_by_key[key]
        sk["n"] += len(cases)
        for c in cases:
            basis_before[c["expected_basis"] or "（未登记）"] += 1
            sk["before"] += c["expected_basis"] == REQ_EXPLICIT
        # 命中统计（误配率口径）——按同一匹配函数
        hit_counts: collections.Counter = collections.Counter()
        pair_hits: dict[int, list[dict]] = {}
        for i, c in enumerate(cases):
            hs = [h for h in hyps
                  if str(h.get("basis") or "").strip() in gt._INHERIT_RANK
                  and gt.case_hits_hypothesis(c, h, file_constraint=file_constraint)]
            pair_hits[i] = hs
            for h in hs:
                hit_counts[(tid, str(h.get("id")), str(h.get("target")))] += 1
                matched_pairs += 1
        broad_set = {k for k, v in hit_counts.items() if v > BROAD_TARGET_CASES}
        for k in sorted(broad_set):
            broad.append({"task_id": k[0], "hyp": k[1], "target": k[2], "matched_cases": hit_counts[k]})
        for i, c in enumerate(cases):
            for h in pair_hits[i]:
                eg, hg = gt._bigrams(c["expected"]), gt._bigrams(str(h.get("expected") or ""))
                is_zero = not (eg & hg)
                is_broad = (tid, str(h.get("id")), str(h.get("target"))) in broad_set
                if is_zero:
                    zero_overlap.append({"task_id": tid, "key": key, "hyp": h.get("id"), "target": h.get("target"),
                                         "name": c["name"], "expected": c["expected"][:80],
                                         "h_expected": str(h.get("expected") or "")[:80]})
                if is_zero or is_broad:
                    mismatch_pairs.append({"task_id": tid, "key": key, "hyp": h.get("id"), "target": h.get("target"),
                                           "name": c["name"], "zero_overlap": is_zero, "broad": is_broad})
        # 回放同一规则
        work = copy.deepcopy(cases)
        skipped: list[dict] = []
        recs = gt.inherit_basis(work, hyps, file_constraint=file_constraint, skipped=skipped)
        records_n += len(recs)
        gate_skipped.extend({"task_id": tid, "key": key, **s} for s in skipped)
        after_by = {w["name"]: w for w in work}
        for r in recs:
            trans[(r["from"] or "（未登记）", r["to"])] += 1
            resolved[r["resolved_by"]] += 1
        for c in work:
            basis_after[c["expected_basis"] or "（未登记）"] += 1
            sk["after"] += c["expected_basis"] == REQ_EXPLICIT
        # lane 转移 + 命中靶点却标推断
        defects = load_defects(conn, tid)
        cell = dict(cell)
        gs = _g_score_hits(_g_score_file(cell.get("key") or "", cell.get("tag", ""), tid))
        gtests = set(gs["tests"]) if gs else []
        n_infer_before = n_infer_after = 0
        idx_by_name = {c["name"]: i for i, c in enumerate(cases)}
        for d in defects:
            w = after_by.get(d["name"])
            new_basis = w["expected_basis"] if w else d["basis"]
            new_lane = "dispute" if ea.is_unfounded(new_basis, d["expected"] or "", req) else "defect"
            lane_tr[(d["lane"], new_lane)] += 1
            lane_defect["old"] += d["lane"] == "defect"
            lane_defect["new"] += new_lane == "defect"
            if d["lane"] != new_lane:
                src = (w or {}).get("basis_source") or {}
                chosen_ids = {x for x in str(src.get("hyp") or "").split("|") if x}
                chosen = [h for h in pair_hits.get(idx_by_name.get(d["name"], -1), [])
                          if not chosen_ids or h.get("id") in chosen_ids]
                eg = gt._bigrams(d["expected"] or "")
                lane_moves.append({"task_id": tid, "key": key, "name": d["name"], "basis_old": d["basis"],
                                   "basis_new": new_basis, "from": d["lane"], "to": new_lane,
                                   "resolved_by": src.get("resolved_by"),
                                   "overlap_with_chosen": max((len(eg & gt._bigrams(str(h.get("expected") or "")))
                                                               for h in chosen), default=0),
                                   "expected": (d["expected"] or "")[:100]})
            if d["lane"] == "defect" and d["name"] in gtests:
                rec = {"task_id": tid, "key": key, "name": d["name"], "basis_old": d["basis"],
                       "basis_new": new_basis, "lane_old": d["lane"], "lane_new": new_lane}
                g_true.append(rec)
                if new_lane != "defect":
                    g_harmed.append(rec)
            if d["lane"] == "dispute":
                hs = [h for h in pair_hits.get(idx_by_name.get(d["name"], -1), [])
                      if str(h.get("basis") or "").strip() in (REQ_EXPLICIT, "文档")]
                n_infer_before += bool(hs)
                if hs and new_basis in unfounded_flag:
                    n_infer_after += 1
                    still_inferred.append({"task_id": tid, "key": key, "name": d["name"], "basis_new": new_basis,
                                           "hyp": [f"{h.get('id')}:{h.get('basis')}" for h in hs],
                                           "expected": (d["expected"] or "")[:100]})
        per_cell.append({"task_id": tid, "key": key, "n_cases": len(cases), "n_hyps": len(hyps),
                         "inherited": len(recs),
                         "explicit_before": sum(1 for c in cases if c["expected_basis"] == REQ_EXPLICIT),
                         "explicit_after": sum(1 for c in work if c["expected_basis"] == REQ_EXPLICIT),
                         "inferred_hit_before": n_infer_before, "inferred_hit_after": n_infer_after})
    n = sum(basis_before.values())
    explicit_before = basis_before.get(REQ_EXPLICIT, 0)
    explicit_after = basis_after.get(REQ_EXPLICIT, 0)
    mismatched_pairs = len({(m["task_id"], m["hyp"], m["name"]) for m in mismatch_pairs})
    return {
        "file_constraint": file_constraint,
        "n_cells": len(per_cell), "n_cases": n, "n_hyps_pairs": matched_pairs, "n_inherited": records_n,
        "explicit_share": {"before": _pct(explicit_before, n), "after": _pct(explicit_after, n),
                           "before_n": explicit_before, "after_n": explicit_after, "n": n},
        "explicit_share_by_key": {k: {"n": v["n"], "before_pct": _pct(v["before"], v["n"]),
                                      "after_pct": _pct(v["after"], v["n"])} for k, v in sorted(share_by_key.items())},
        "basis_dist": {"before": dict(sorted(basis_before.items())), "after": dict(sorted(basis_after.items()))},
        "inherit_transitions": {f"{a}->{b}": v for (a, b), v in sorted(trans.items())},
        "resolved_by": dict(sorted(resolved.items())),
        "overlap_gate_skipped": {"n": len(gate_skipped),
                                 "by_would": dict(sorted(collections.Counter(s["would"] for s in gate_skipped).items())),
                                 "entries": gate_skipped},
        "inferred_hit": {"before": sum(p["inferred_hit_before"] for p in per_cell),
                         "after": sum(p["inferred_hit_after"] for p in per_cell),
                         "remaining": still_inferred},
        "mismatch": {"pairs_total": matched_pairs, "pairs_mismatched": mismatched_pairs,
                     "rate_pct": _pct(mismatched_pairs, matched_pairs),
                     "broad_targets": broad, "broad_pairs": sum(1 for m in mismatch_pairs if m["broad"]),
                     "zero_overlap_pairs": len(zero_overlap), "zero_overlap": zero_overlap,
                     "over_10pct": mismatched_pairs > MISMATCH_THRESHOLD * matched_pairs},
        "lane": {"defect_old": lane_defect["old"], "defect_new": lane_defect["new"],
                 "matrix": {f"{a}->{b}": v for (a, b), v in sorted(lane_tr.items())},
                 "dispute_to_defect_moves": [m for m in lane_moves if (m["from"], m["to"]) == ("dispute", "defect")],
                 "dispute_to_defect_zero_overlap": sum(1 for m in lane_moves
                                                        if (m["from"], m["to"]) == ("dispute", "defect")
                                                        and m["overlap_with_chosen"] == 0),
                 "g_true_zero_harm": {"n": len(g_true), "harmed": len(g_harmed), "harmed_list": g_harmed}},
        "per_cell": per_cell,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DB_DEFAULT))
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    ap.add_argument("--no-out", help="不写 JSON，只打印", action="store_true")
    ap.add_argument("--tags", default="p1bb", help="逗号分隔，默认 p1bb")
    ap.add_argument("--file-constraint", action="store_true", help="只跑加文件限定那一遍")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    if (os.environ.get("MTA_BASIS_INHERIT") or "").strip().lower() not in ("", "0", "false", "no", "off"):
        print("[停] 环境里 MTA_BASIS_INHERIT 已开——回放调用纯规则 inherit_basis，旗标不参与，但为基线干净请先 unset。")
        return 2
    conn = _conn(Path(args.db))
    tags = {t.strip() for t in args.tags.split(",") if t.strip()} or None
    cells = load_cells(tags)
    if not cells:
        print("[停] 没有可回放的格。")
        return 2
    passes = [_replay_pass(conn, cells, file_constraint=True)] if args.file_constraint else \
             [_replay_pass(conn, cells, file_constraint=False), _replay_pass(conn, cells, file_constraint=True)]
    base, fc = passes[0], (passes[1] if len(passes) > 1 else None)
    out = {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"), "db": str(args.db),
           "tags": sorted(tags or []), "passes": {"base": base, "file_constraint": fc}}
    s = base["explicit_share"]
    print(f"[格] {base['n_cells']} 格 / 用例 {s['n']} 条（最新版本胜出）/ 假设命中对 {base['n_hyps_pairs']} / 继承改写 {base['n_inherited']} 条")
    print(f"[需求明示占比] 前 {s['before']}%（{s['before_n']}/{s['n']}）→ 后 {s['after']}%（{s['after_n']}/{s['n']}）"
          f"{'  ✅ ≥50%' if s['after'] >= 50 else '  ❌ <50%'}")
    for k, v in base["explicit_share_by_key"].items():
        print(f"   {k:12s} n={v['n']:3d}  {v['before_pct']:5.1f}% → {v['after_pct']:5.1f}%")
    print(f"[basis 分布] 前 {base['basis_dist']['before']}")
    print(f"            后 {base['basis_dist']['after']}")
    print(f"[继承转移] {base['inherit_transitions']}  消歧 {base['resolved_by']}  重叠门挡下 {base['overlap_gate_skipped']['n']} 条 {base['overlap_gate_skipped']['by_would']}")
    for s in base["overlap_gate_skipped"]["entries"][:8]:
        print(f"   门挡 t{s['task_id']} {s['key']} {s['name'][:36]} [{s['from']}→{s['would']}] hyps={s['hyps']}")
    ih = base["inferred_hit"]
    print(f"[命中靶点却标推断·dispute lane] 回放前 {ih['before']} → 回放后 {ih['after']}"
          f"{'  ✅ =0' if ih['after'] == 0 else '  ❌ 逐条列原因：'}")
    for r in ih["remaining"]:
        print(f"   t{r['task_id']} {r['key']} {r['name']} | 回放后 basis={r['basis_new']} | 命中 {r['hyp']} | {r['expected']}")
    mm = base["mismatch"]
    print(f"[误配率·base] {mm['pairs_mismatched']}/{mm['pairs_total']} = {mm['rate_pct']}%"
          f"（宽靶点对 {mm['broad_pairs']} / 零重叠对 {mm['zero_overlap_pairs']}；宽靶点 {len(mm['broad_targets'])} 条）"
          f"{'  ⚠ >10%' if mm['over_10pct'] else ''}")
    for b in mm["broad_targets"]:
        print(f"   宽靶点 t{b['task_id']} {b['hyp']} {b['target']} 匹配 {b['matched_cases']} 用例")
    if fc:
        fs, fmm = fc["explicit_share"], fc["mismatch"]
        print(f"[加文件限定] 需求明示 {fs['before']}%→{fs['after']}%；误配率 {fmm['pairs_mismatched']}/{fmm['pairs_total']} = {fmm['rate_pct']}%；"
              f"继承改写 {fc['n_inherited']} 条；命中靶点却标推断 {fc['inferred_hit']['after']}")
    ln = base["lane"]
    print(f"[lane] defect {ln['defect_old']} → {ln['defect_new']}；转移 {ln['matrix']}；dispute→defect {len(ln['dispute_to_defect_moves'])} 条（其中与所选假设零重叠 {ln['dispute_to_defect_zero_overlap']}）")
    for m in ln["dispute_to_defect_moves"][:12]:
        print(f"   move t{m['task_id']} {m['key']} {m['name'][:36]} [{m['basis_old']}→{m['basis_new']}] ov={m['overlap_with_chosen']} | {m['expected'][:60]}")
    gz = ln["g_true_zero_harm"]
    print(f"[g_scores 真缺陷零推离] 真缺陷条目 {gz['n']} / 被推离 defect {gz['harmed']}")
    for r in gz["harmed_list"]:
        print(f"   ⚠ t{r['task_id']} {r['key']} {r['name']} [{r['basis_old']}→{r['basis_new']}] {r['lane_old']}→{r['lane_new']}")
    if not args.no_out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[out] {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
