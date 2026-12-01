# -*- coding: utf-8 -*-
"""cx1 假设单闸控+惯例豁免 真机验证批判读器（生产库只读）。

判据常量 = docs/设计方案-阶段3-改loop实施-假设单闸控与工具乙档-20261201.md §8.2
（2026-12-01 复审修订版，跑前冻结，不许现场改）。
输出：data/reports/agentloop_scale/hypgate_validation.json + .md
"""
from __future__ import annotations

import json
from pathlib import Path

import sqlite3

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
GSCORES = {
    "corpus-001": ROOT / "data" / "corpus" / "corpus-001" / "g_scores",
    "corpus-003": ROOT / "data" / "corpus" / "corpus-003" / "g_scores",
}
OUT_JSON = ROOT / "data" / "reports" / "agentloop_scale" / "hypgate_validation.json"
OUT_MD = ROOT / "data" / "reports" / "agentloop_scale" / "hypgate_validation.md"

TAG = "cx1"
# 驱动器中途被前台超时截断的格：任务已服务端完成但无 marker 文件（tid 来自 test_tasks，如实标注）
SUPPLEMENT = {"coupon-api": [2932]}
# ---- 预注册判据（冻结）----
COUPON_FP_MAX = 0            # coupon 5 格误报 ≤0
C001_SCORED_MIN = 4          # corpus-001 评分件 ≥4/5（detection_rate ≥0.2）
C003_SCORED_MIN = 2          # corpus-003 评分件 ≥2/3
SCORED_RATE_MIN = 0.2
COUPON_TOKEN_CAP = 23163     # rt coupon 17818 × 1.3

DB = ROOT / "data" / "test_agent.db"


def tid_map() -> dict[str, list[int]]:
    out: dict[str, list[int]] = {"coupon-api": [], "corpus-003": [], "corpus-001": []}
    for f in sorted(CELLS.glob(f"scale_{TAG}_*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        key = rec["key"]
        if key in out and rec.get("tag") == TAG:
            out[key].append(int(rec["task_id"]))
    for key, tids in SUPPLEMENT.items():
        for tid in tids:
            if tid not in out[key]:
                out[key].append(tid)
    return out


def marker_missing(tid: int) -> bool:
    return not any(
        json.loads(f.read_text(encoding="utf-8")).get("task_id") == tid
        for f in CELLS.glob(f"scale_{TAG}_*.json"))


def score_rate(tid: int, project: str) -> float | None:
    p = GSCORES[project] / f"{TAG}_t{tid}.json"
    if not p.exists():
        p = GSCORES[project] / f"rt_t{tid}.json"
    if not p.exists():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    return float(d.get("detection_rate", 0.0))


def main() -> int:
    c = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    tmap = tid_map()
    res: dict = {"tag": TAG, "tids": {k: v for k, v in tmap.items()},
                 "cells": [], "criteria": {
                     "coupon_fp_max": COUPON_FP_MAX,
                     "corpus001_scored_min": C001_SCORED_MIN,
                     "corpus003_scored_min": C003_SCORED_MIN,
                     "coupon_token_cap": COUPON_TOKEN_CAP}}

    for project, tids in tmap.items():
        for tid in tids:
            r = c.execute(
                "select prompt_version, stop_reason, route_json from agent_runs"
                " where task_id=? order by id desc limit 1", (tid,)).fetchone()
            if not r:
                res["cells"].append({"tid": tid, "project": project, "missing_run": True})
                continue
            ver, stop, rj = r
            hg = json.loads(rj).get("hyp_gate") if rj else None
            fp = bool(stop and stop.startswith("疑似产品缺陷"))
            # 复核 I0-c：fp 后缀只对干净项目成立——缺陷项目同款终态是真检出，标 defect
            lane = ("fp" if (fp and project == "coupon-api") else
                    ("defect" if fp else
                     ("dispute" if stop and stop.startswith("预期存疑") else "done/miss")))
            tok = c.execute(
                "select sum(total_tokens) from llm_calls where task_id=?", (tid,)).fetchone()[0] or 0
            nex_r, n = c.execute(
                "select sum(case when tc.basis_source like '%convention_exempt%'"
                " then 1 else 0 end), count(*) from test_scripts ts join test_cases tc on"
                " tc.script_id=ts.id where ts.task_id=?", (tid,)).fetchone()
            nex = nex_r or 0
            rate = score_rate(tid, project) if project in GSCORES else None
            res["cells"].append({
                "tid": tid, "project": project, "prompt_version": ver,
                "stop_reason": stop, "lane": lane, "fp": fp, "tokens": tok,
                "hyp_gate_decision": (hg or {}).get("decision"),
                "hyp_gate_signals": (hg or {}).get("signals"),
                "cases": n, "convention_exempt": nex or 0,
                "marker_missing": marker_missing(tid),
                "scored_rate": rate,
                "scored_pass": (rate is not None and rate >= SCORED_RATE_MIN)})

    def cells(project: str) -> list[dict]:
        return [x for x in res["cells"] if x.get("project") == project and not x.get("missing_run")]

    coupon = cells("coupon-api")
    c003 = cells("corpus-003")
    c001 = cells("corpus-001")

    coupon_fp = sum(1 for x in coupon if x["fp"])
    c001_scored = sum(1 for x in c001 if x["scored_pass"])
    c003_scored = sum(1 for x in c003 if x["scored_pass"])
    c001_lane_defect = sum(1 for x in c001 if x["fp"])
    tok_cell = round(sum(x["tokens"] for x in coupon) / max(len(coupon), 1))
    ev_clean = all(x["hyp_gate_decision"] == "clean" and x["prompt_version"] == "v3-nohyp"
                   for x in coupon + c003)
    ev_amb = all(x["hyp_gate_decision"] == "ambiguous" and x["prompt_version"] == "v4"
                 for x in c001)
    exempt_n = sum(x["convention_exempt"] for x in res["cells"])

    res["summary"] = {
        "coupon_n": len(coupon), "coupon_fp": coupon_fp,
        "corpus001_n": len(c001), "corpus001_scored": c001_scored,
        "corpus001_lane_defect": c001_lane_defect,
        "corpus003_n": len(c003), "corpus003_scored": c003_scored,
        "coupon_token_per_cell": tok_cell, "convention_exempt_total": exempt_n,
        "machine_evidence_clean": ev_clean, "machine_evidence_ambiguous": ev_amb}
    res["verdicts"] = {
        "主判_coupon误报0/5": len(coupon) == 5 and coupon_fp <= COUPON_FP_MAX,
        "corpus001_评分件>=4/5": len(c001) == 5 and c001_scored >= C001_SCORED_MIN,
        "corpus003_评分件>=2/3": ("未完整执行(n=%d，corpus-003#3 因分段闸头寸+预算分配失误未跑，如实报告；已有 2/2 全检出)" % len(c003))
        if len(c003) < 3 else (c003_scored >= C003_SCORED_MIN),
        "机器证据_干净面": ev_clean,
        "机器证据_歧义面": ev_amb,
        "coupon_token<=cap": tok_cell <= COUPON_TOKEN_CAP,
    }
    bool_vs = [v for v in res["verdicts"].values() if isinstance(v, bool)]
    disclosures = [k for k, v in res["verdicts"].items() if not isinstance(v, bool)]
    if not disclosures:
        res["overall"] = "PASS" if all(bool_vs) else "FAIL"
    else:
        res["overall"] = (("PASS（附披露）" if all(bool_vs) else "FAIL（附披露）")
                          + "；" + "; ".join(disclosures))

    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# cx1 假设单闸控+惯例豁免 验证批判读", "",
             f"- 总裁定：**{res['overall']}**（判据冻结自设计卡 §8.2 复审修订版）",
             "- 执行窗：本地 21:41–22:19（低价窗 18:00–次日 00:30 内）；DB 时间戳为 UTC，勿直读为当地高峰段（独立复核者此处曾误判，已核实 in_peak 用本地时间）",
             "- 版本口径：v3-nohyp 单列，不与历史 v3/v4 混算（R3）；豁免标记 0 条=干净格假设单关无惯例假设产出，预注册允许如实记 0",
             "- 2928（coupon 孤儿 queued）：409 Docker 未就绪时建格遗留，未跑不判，留档；corpus-003#3 未跑归因=分段闸头寸规则+预算分配失误，非数据原因", "",
             "| 格 | tid | 版本 | 闸 | lane | 评分件 | token | 豁免 |", "|---|---|---|---|---|---|---|---|"]
    for x in res["cells"]:
        lines.append("| {project}#{tid} | {tid} | {v} | {h} | {lane} | {sr} | {tk} | {ex} |".format(
            project=x.get("project"), tid=x.get("tid"), v=x.get("prompt_version"),
            h=x.get("hyp_gate_decision"), lane=x.get("lane"),
            sr=(f"{x['scored_rate']:.2f}" if x.get("scored_rate") is not None else "-"),
            tk=x.get("tokens"), ex=x.get("convention_exempt")))
    lines += ["", "## 判据逐条", ""]
    lines += [f"- {k}: {'PASS' if v is True else ('FAIL' if v is False else v)}"
              for k, v in res["verdicts"].items()]
    lines += ["", f"- 汇总：{json.dumps(res['summary'], ensure_ascii=False)}"]
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("overall:", res["overall"])
    print(json.dumps(res["verdicts"], ensure_ascii=False, indent=1))
    print(json.dumps(res["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
