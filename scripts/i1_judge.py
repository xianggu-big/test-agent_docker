# -*- coding: utf-8 -*-
"""I1 三组探针判读器（拍板 A 收口，2026-12-02）。

判据常量 = docs/任务卡-拍板A收口-I1三组探针-20261202.md §2（跑前冻结，不许现场改）。
输出：data/reports/agentloop_scale/i1_judgment.json + .md
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
GS = ROOT / "data" / "corpus" / "corpus-003" / "g_scores"
OUT_JSON = ROOT / "data" / "reports" / "agentloop_scale" / "i1_judgment.json"
OUT_MD = ROOT / "data" / "reports" / "agentloop_scale" / "i1_judgment.md"
DB = ROOT / "data" / "test_agent.db"

# ---- 预注册判据（冻结）----
A_RATE_MIN = 0.2                    # A：corpus-003#3 评分件 ≥0.2
B_FP_MAX = 1                        # B：误报 ≤1/5（阶段 0 定义）
C_SCORED_MIN = 4                    # C：评分件 ≥4/5
C_MEAN_MARGIN = 0.10                # C：均检出率 ≥ 对照 − 0.10
CX1_C003_N = 3                      # 对照 = cx1 corpus-003（含 A 组补齐）n=3


def rate_of(tag: str, tid: int) -> float | None:
    p = GS / f"{tag}_t{tid}.json"
    if not p.exists():
        return None
    return float(json.loads(p.read_text(encoding="utf-8")).get("detection_rate", 0.0))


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
        out.append({"idx": rec["idx"], "tid": tid, "project": rec["key"],
                    "prompt_version": r["prompt_version"] if r else None,
                    "stop": (r["stop_reason"] or "") if r else "",
                    "rate": rate_of(tag, tid),
                    "four_table_ok": bool(rec.get("four_table", {}).get("ok"))})
    return out


def main() -> int:
    a = cells_of("i1a")
    b = cells_of("i1b")
    c = cells_of("i1c")

    # 对照：cx1 corpus-003 评分件均值（n=2 已有 + A 组补齐 1 = 3）
    cx1_rates = [rate_of("cx1", t) for t in (2934, 2935)]
    cx1_rates = [x for x in cx1_rates if x is not None] + \
                [x["rate"] for x in a if x["rate"] is not None]
    baseline_mean = (sum(cx1_rates) / len(cx1_rates)) if cx1_rates else None

    a_rate = a[0]["rate"] if a else None
    b_fp = sum(1 for x in b if x["stop"].startswith("疑似产品缺陷"))
    b_dispute = sum(1 for x in b if x["stop"].startswith("预期存疑"))
    c_rates = [x["rate"] for x in c if x["rate"] is not None]
    c_scored = sum(1 for x in c_rates if x >= 0.2)
    c_mean = (sum(c_rates) / len(c_rates)) if c_rates else None

    res = {
        "criteria_frozen": {"A_rate_min": A_RATE_MIN, "B_fp_max": B_FP_MAX,
                            "C_scored_min": C_SCORED_MIN, "C_mean_margin": C_MEAN_MARGIN,
                            "baseline": "cx1 corpus-003 评分件均值（含 A 组，n=3）"},
        "A": {"cells": a, "rate": a_rate,
              "verdict": (a_rate is not None and a_rate >= A_RATE_MIN)},
        "B": {"n": len(b), "fp": b_fp, "dispute": b_dispute, "cells": b,
              "verdict": (len(b) == 5 and b_fp <= B_FP_MAX)},
        "C": {"n": len(c), "scored": c_scored, "mean": c_mean,
              "baseline_mean": baseline_mean, "cells": c,
              "verdict": (len(c) == 5 and c_scored >= C_SCORED_MIN
                          and baseline_mean is not None and c_mean is not None
                          and c_mean >= baseline_mean - C_MEAN_MARGIN)},
    }
    bools = [res[k]["verdict"] for k in ("A", "B", "C")]
    res["overall"] = "PASS" if all(bools) else "FAIL"
    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# I1 三组探针判读（拍板 A 收口，2026-12-02）", "",
             f"- 总裁定：**{res['overall']}**（判据冻结自任务卡 §2）", "",
             "## A 补齐格", f"- corpus-003#3 评分件：{a_rate}（判据 ≥0.2）→ {'PASS' if res['A']['verdict'] else 'FAIL'}",
             f"- 对照（cx1 corpus-003 含 A，n={len(cx1_rates)}）均值：{baseline_mean}", "",
             "## B 残余误报探针（coupon×含糊需求，默认开）",
             f"- n={len(b)} 误报={b_fp} 争议={b_dispute}（判据 误报≤1/5）→ {'PASS' if res['B']['verdict'] else 'FAIL'}"]
    for x in b:
        lines.append(f"  - idx{x['idx']} tid{x['tid']} [{x['prompt_version']}] {x['stop'][:36]}")
    lines += ["", "## C 简单题关循环对照（corpus-003×5，v3）",
              f"- n={len(c)} 评分件≥0.2：{c_scored}/5；均检出率={c_mean}（判据 ≥4/5 且 ≥ 对照−0.10）"
              f"→ {'PASS' if res['C']['verdict'] else 'FAIL'}"]
    for x in c:
        lines.append(f"  - idx{x['idx']} tid{x['tid']} [{x['prompt_version']}] rate={x['rate']} {x['stop'][:30]}")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("overall:", res["overall"])
    print(f"A rate={a_rate} | B n={len(b)} fp={b_fp} dispute={b_dispute} | "
          f"C scored={c_scored}/5 mean={c_mean} baseline={baseline_mean}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
