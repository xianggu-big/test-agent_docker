# -*- coding: utf-8 -*-
"""R6 验收批判读器（立项卡 §2 判据冻结，2026-12-02；不许现场改）。

- r6b：coupon×含糊需求 5 格（MTA_BASIS_SCOPE=1）→ 误报 ≤1/5（阶段 0 定义）；
  对照记录 I1-B 误报 3/5（无 R6）。
- r6c：corpus-001×泛需求 5 格（同环境）→ 评分件 ≥4/5（防误伤真预期）。
输出：data/reports/agentloop_scale/r6_judgment.json + .md
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
GS = ROOT / "data" / "corpus" / "corpus-001" / "g_scores"
OUT_JSON = ROOT / "data" / "reports" / "agentloop_scale" / "r6_judgment.json"
OUT_MD = ROOT / "data" / "reports" / "agentloop_scale" / "r6_judgment.md"
DB = ROOT / "data" / "test_agent.db"

B_FP_MAX = 1          # r6b 误报 ≤1/5
C_SCORED_MIN = 4      # r6c 评分件 ≥4/5


def cells_of(tag: str) -> list[dict]:
    out = []
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    for f in sorted(CELLS.glob(f"scale_{tag}_*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        if rec.get("tag") != tag:
            continue
        tid = int(rec["task_id"])
        r = conn.execute("select prompt_version, stop_reason from agent_runs"
                         " where task_id=? order by id desc limit 1", (tid,)).fetchone()
        out.append({"idx": rec["idx"], "tid": tid,
                    "prompt_version": r["prompt_version"] if r else None,
                    "stop": (r["stop_reason"] or "") if r else "",
                    "four_table_ok": bool(rec.get("four_table", {}).get("ok"))})
    return out


def score_rate(tid: int) -> float | None:
    p = GS / f"r6c_t{tid}.json"
    return (float(json.loads(p.read_text(encoding="utf-8")).get("detection_rate", 0.0))
            if p.exists() else None)


def main() -> int:
    b = cells_of("r6b")
    c = cells_of("r6c")
    b_fp = sum(1 for x in b if x["stop"].startswith("疑似产品缺陷"))
    rates = [score_rate(x["tid"]) for x in c]
    rates = [x for x in rates if x is not None]
    c_scored = sum(1 for x in rates if x >= 0.2)
    c_mean = (sum(rates) / len(rates)) if rates else None

    res = {"criteria_frozen": {"B_fp_max": B_FP_MAX, "C_scored_min": C_SCORED_MIN,
                               "reference": "I1-B 无 R6 误报 3/5"},
           "B": {"n": len(b), "fp": b_fp,
                 "dispute": sum(1 for x in b if x["stop"].startswith("预期存疑")),
                 "cells": b, "verdict": (len(b) == 5 and b_fp <= B_FP_MAX)},
           "C": {"n": len(c), "scored": c_scored, "mean": c_mean, "cells": c,
                 "verdict": (len(c) == 5 and c_scored >= C_SCORED_MIN)}}
    res["overall"] = "PASS" if (res["B"]["verdict"] and res["C"]["verdict"]) else "FAIL"
    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# R6 验收批判读（立项卡 §2 判据冻结，2026-12-02）", "",
             f"- 总裁定：**{res['overall']}**",
             f"- B 复跑（coupon×含糊，R6 开）：误报 {b_fp}/5（判据 ≤1；对照 I1-B 无 R6 = 3/5）"
             f"→ {'PASS' if res['B']['verdict'] else 'FAIL'}",
             f"- C 对照（corpus-001×泛需求，防误伤）：评分件 {c_scored}/5 均值 {c_mean}"
             f"（判据 ≥4/5）→ {'PASS' if res['C']['verdict'] else 'FAIL'}", ""]
    for x in b:
        lines.append(f"  - B idx{x['idx']} tid{x['tid']} [{x['prompt_version']}] {x['stop'][:36]}")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("overall:", res["overall"], f"| B fp={b_fp}/5 | C scored={c_scored}/5 mean={c_mean}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
