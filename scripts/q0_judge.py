# -*- coding: utf-8 -*-
"""Q0 验收批判读器（生产库只读）。

判据常量 = docs/任务卡-Q0-go场景预期锚定-20261202.md §5（跑前冻结，不许现场改）：
- go-api-book×5（缺陷项目，泛需求）：真检出（lane=defect，stop"疑似产品缺陷"）≥4/5；
  对照 R1 面板 6/10+4 争议（介入率改善为成本参考非判据）；
- corpus-001×5（防误伤对照）：评分 ≥4/5 格 detection_rate ≥0.2；
  lane=defect 但评分 <0.2 的格计"伪缺陷上报"=误报形态，误报必须 0。
输出：data/reports/r2_accept/q0_judgment.json + .md
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACCEPT = ROOT / "data" / "reports" / "r2_accept"
GSCORES = ROOT / "data" / "corpus" / "corpus-001" / "g_scores"
OUT_JSON = ACCEPT / "q0_judgment.json"
OUT_MD = ACCEPT / "q0_judgment.md"

TAG = "q0"
GO_DETECTED_MIN = 4         # go 真检出 ≥4/5
C001_SCORED_MIN = 4         # corpus-001 评分 ≥4/5
SCORED_RATE_MIN = 0.2

DB = ROOT / "data" / "test_agent.db"


def tid_map() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"go-api-book": [], "corpus-001": []}
    for f in sorted(ACCEPT.glob("q0_cell_*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        if rec["key"] in out:
            out[rec["key"]].append(rec)
    return out


def score_rate(tid: int) -> float | None:
    p = GSCORES / f"{TAG}_t{tid}.json"
    if not p.exists():
        return None
    return float(json.loads(p.read_text(encoding="utf-8")).get("detection_rate", 0.0))


def main() -> int:
    c = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    res: dict = {"tag": TAG, "cells": [], "criteria": {
        "go_detected_min": GO_DETECTED_MIN, "c001_scored_min": C001_SCORED_MIN,
        "scored_rate_min": SCORED_RATE_MIN}}
    for project, recs in tid_map().items():
        for rec in recs:
            tid = rec["task_id"]
            r = c.execute(
                "select prompt_version, stop_reason, status from agent_runs"
                " where task_id=? order by id desc limit 1", (tid,)).fetchone()
            if not r:
                res["cells"].append({"tid": tid, "project": project, "missing_run": True})
                continue
            ver, stop, status = r
            defect_stop = bool(stop and stop.startswith("疑似产品缺陷"))
            dispute = bool(stop and ("预期存疑" in stop or "待裁决" in stop))
            lane = ("defect" if defect_stop else
                    "dispute" if dispute else "clean")
            res["cells"].append({"tid": tid, "project": project,
                                 "status": rec.get("status"), "run_status": status,
                                 "prompt_version": ver, "stop": (stop or "")[:120],
                                 "lane": lane, "cost_yuan_est": rec.get("cost_yuan_est"),
                                 "detection_rate": score_rate(tid)})

    go = [x for x in res["cells"] if x.get("project") == "go-api-book" and not x.get("missing_run")]
    c001 = [x for x in res["cells"] if x.get("project") == "corpus-001" and not x.get("missing_run")]
    n_defect = sum(1 for x in go if x.get("lane") == "defect")
    n_dispute = sum(1 for x in go if x.get("lane") == "dispute")
    scored = [x for x in c001 if x.get("detection_rate") is not None]
    n_scored = sum(1 for x in scored if (x["detection_rate"] or 0) >= SCORED_RATE_MIN)
    # 误报（伪缺陷上报）：corpus-001 格报了缺陷但评分近零
    n_fp = sum(1 for x in c001 if x.get("lane") == "defect"
               and (x["detection_rate"] or 0) < SCORED_RATE_MIN)
    res["verdict"] = {
        "go_detected": f"{n_defect}/{len(go)}", "go_dispute": n_dispute,
        "c001_scored": f"{n_scored}/{len(c001)}",
        "fp_false_defect": n_fp,
        "missing_run": sum(1 for x in res["cells"] if x.get("missing_run")),
        "overall": "PASS" if (n_defect >= GO_DETECTED_MIN and n_scored >= C001_SCORED_MIN
                              and n_fp == 0) else "FAIL",
    }
    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["# Q0 验收批判读（判据冻结：docs/任务卡-Q0-go场景预期锚定-20261202.md §5）", "",
             f"- go 真检出：**{n_defect}/{len(go)}**（判据 ≥4）；争议 {n_dispute}（成本参考）",
             f"- corpus-001 评分件：**{n_scored}/{len(c001)}** ≥{SCORED_RATE_MIN:.0%}（判据 ≥4）",
             f"- 伪缺陷上报（corpus-001 报缺陷但评分<0.2）：{n_fp}（判据 =0）",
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
