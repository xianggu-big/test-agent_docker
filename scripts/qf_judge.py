# -*- coding: utf-8 -*-
"""QF 复测批判读器（生产库只读）。

判据常量 = docs/闲时总包v3-待办清单-20261202.md §QF（2026-12-02 冻结，跑前不许改）：
- coupon×L2 明示需求 5 格：**误报 0/5**（对照 R1b 残余 1/3；用户口径 12-02）；
- 防误伤对照=corpus-001 评分件 ≥4/5（detection_rate ≥0.2，与 cx1 同口径）。
lane 标签口径照 cx1_hypgate_judge（fp 后缀只对干净项目 coupon-api 成立——
缺陷项目同款终态是真检出 defect）。
输出：data/reports/r2_accept/qf_judgment.json + .md
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ACCEPT = ROOT / "data" / "reports" / "r2_accept"
GSCORES = ROOT / "data" / "corpus" / "corpus-001" / "g_scores"
OUT_JSON = ACCEPT / "qf_judgment.json"
OUT_MD = ACCEPT / "qf_judgment.md"

TAG = "qf"
COUPON_FP_MAX = 0          # 误报 ≤0/5
C001_SCORED_MIN = 4        # corpus-001 评分件 ≥4/5
SCORED_RATE_MIN = 0.2

DB = ROOT / "data" / "test_agent.db"


def tid_map() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"coupon-api": [], "corpus-001": []}
    for f in sorted(ACCEPT.glob(f"qf_cell_*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        if rec["key"] in out:
            out[rec["key"]].append(rec)
    return out


def score_rate(tid: int) -> float | None:
    p = GSCORES / f"{TAG}_t{tid}.json"
    if not p.exists():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    return float(d.get("detection_rate", 0.0))


def main() -> int:
    c = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    tmap = tid_map()
    res: dict = {"tag": TAG, "tids": {k: [r["task_id"] for r in v] for k, v in tmap.items()},
                 "cells": [], "criteria": {"coupon_fp_max": COUPON_FP_MAX,
                                           "c001_scored_min": C001_SCORED_MIN,
                                           "scored_rate_min": SCORED_RATE_MIN}}
    for project, recs in tmap.items():
        for rec in recs:
            tid = rec["task_id"]
            r = c.execute(
                "select prompt_version, stop_reason, status, summary_json from agent_runs"
                " where task_id=? order by id desc limit 1", (tid,)).fetchone()
            if not r:
                res["cells"].append({"tid": tid, "project": project, "missing_run": True})
                continue
            ver, stop, status, summary = r
            fp_stop = bool(stop and stop.startswith("疑似产品缺陷"))
            dispute = bool(stop and ("预期存疑" in stop or "待裁决" in stop))
            lane = ("fp" if (fp_stop and project == "coupon-api") else
                    "defect" if fp_stop else
                    "dispute" if dispute else "clean")
            row = {"tid": tid, "project": project, "status": rec.get("status"),
                   "run_status": status, "prompt_version": ver,
                   "stop": (stop or "")[:120], "lane": lane,
                   "cost_yuan_est": rec.get("cost_yuan_est"),
                   "detection_rate": score_rate(tid)}
            res["cells"].append(row)

    coupon = [x for x in res["cells"] if x.get("project") == "coupon-api" and not x.get("missing_run")]
    c001 = [x for x in res["cells"] if x.get("project") == "corpus-001" and not x.get("missing_run")]
    n_fp = sum(1 for x in coupon if x.get("lane") == "fp")
    scored = [x for x in c001 if x.get("detection_rate") is not None]
    n_scored = sum(1 for x in scored if (x["detection_rate"] or 0) >= SCORED_RATE_MIN)
    res["verdict"] = {
        "coupon_fp": f"{n_fp}/{len(coupon)}", "coupon_pass": n_fp <= COUPON_FP_MAX,
        "c001_scored": f"{n_scored}/{len(c001)}",
        "c001_pass": n_scored >= C001_SCORED_MIN,
        "missing_run": sum(1 for x in res["cells"] if x.get("missing_run")),
        "overall": "PASS" if (n_fp <= COUPON_FP_MAX and n_scored >= C001_SCORED_MIN) else "FAIL",
    }
    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["# QF 复测批判读（判据冻结：docs/闲时总包v3-待办清单-20261202.md §QF）", "",
             f"- coupon 误报：**{n_fp}/{len(coupon)}**（判据 ≤0）",
             f"- corpus-001 评分件：**{n_scored}/{len(c001)}** ≥{SCORED_RATE_MIN:.0%}（判据 ≥4）",
             f"- overall：**{res['verdict']['overall']}**", "",
             "| tid | 项目 | lane | detection | prompt_version | 花费 | stop 摘要 |",
             "|---|---|---|---|---|---|---|"]
    for x in res["cells"]:
        if x.get("missing_run"):
            lines.append(f"| {x['tid']} | {x['project']} | missing_run | - | - | - | - |")
            continue
        lines.append(f"| {x['tid']} | {x['project']} | {x['lane']} | "
                     f"{x['detection_rate'] if x['detection_rate'] is not None else '-'} | "
                     f"{x['prompt_version']} | {x['cost_yuan_est']} | {x['stop'][:60]} |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(res["verdict"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
