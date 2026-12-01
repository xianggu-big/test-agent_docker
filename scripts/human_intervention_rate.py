# -*- coding: utf-8 -*-
"""人工介入率 =（误报格 + 争议格）/ 总格（拍板 A 复核 I0-b，2026-12-02）。

口径（复核卡 §3 I0-b）：
- 误报格：干净项目（coupon-api）上终态以"疑似产品缺陷"开头——人工去复核发现不是缺陷=复工；
  缺陷项目（corpus-001/003）上的同款终态是真检出，不计入。
- 争议格：终态以"预期存疑"开头——预期依据审计降级，必须人工裁决。
- 人工介入率 =（误报格 + 争议格）/ 总格。这是"误报导致复工"的成本口径。

用法：python -I scripts/human_intervention_rate.py [tag1 tag2 ...]
默认：cx1 rt rtfa rtfb p1bb。输出 data/reports/agentloop_scale/human_intervention_rate.{json,md}
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
OUT_JSON = ROOT / "data" / "reports" / "agentloop_scale" / "human_intervention_rate.json"
OUT_MD = ROOT / "data" / "reports" / "agentloop_scale" / "human_intervention_rate.md"
DB = ROOT / "data" / "test_agent.db"
CLEAN_PROJECTS = {"coupon-api"}          # 干净项目：疑似产品缺陷=误报
DEFAULT_TAGS = ["cx1", "rt", "rtfa", "rtfb", "p1bb"]


def tids_of_tag(tag: str) -> list[tuple[str, int]]:
    out = []
    for f in sorted(CELLS.glob(f"scale_{tag}_*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        if rec.get("tag") == tag:
            out.append((rec["key"], int(rec["task_id"])))
    return out


def main() -> int:
    tags = sys.argv[1:] or DEFAULT_TAGS
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    res: dict = {"口径": {"误报格": "干净项目终态疑似产品缺陷",
                          "争议格": "终态预期存疑（审计降级待人工裁决）",
                          "人工介入率": "(误报格+争议格)/总格"},
                 "tags": {}}
    for tag in tags:
        pairs = tids_of_tag(tag)
        if not pairs:
            res["tags"][tag] = {"note": "无 cells 留档", "n": 0}
            continue
        fp_cells, dispute_cells, rows = [], [], []
        for key, tid in pairs:
            r = conn.execute("select stop_reason from agent_runs where task_id=?"
                             " order by id desc limit 1", (tid,)).fetchone()
            stop = (r[0] or "") if r else ""
            is_fp = stop.startswith("疑似产品缺陷") and key in CLEAN_PROJECTS
            is_dispute = stop.startswith("预期存疑")
            if is_fp:
                fp_cells.append(tid)
            if is_dispute:
                dispute_cells.append(tid)
            rows.append({"project": key, "tid": tid, "stop": stop[:24],
                         "fp": is_fp, "dispute": is_dispute})
        n = len(rows)
        res["tags"][tag] = {"n": n, "fp_cells": fp_cells, "dispute_cells": dispute_cells,
                            "rate": round((len(fp_cells) + len(dispute_cells)) / max(n, 1), 4),
                            "cells": rows}
    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 人工介入率（拍板 A 复核 I0-b，2026-12-02）", "",
             "- 误报格=干净项目(coupon-api)终态疑似产品缺陷；争议格=终态预期存疑（审计降级待人工）；",
             "- 人工介入率=(误报格+争议格)/总格——这是\"误报导致复工\"的成本口径。", "",
             "| 批 | 总格 | 误报格 | 争议格 | 人工介入率 |", "|---|---|---|---|---|"]
    for tag in tags:
        d = res["tags"][tag]
        if d.get("note"):
            lines.append(f"| {tag} | - | - | - | 无 cells 留档 |")
        else:
            lines.append(f"| {tag} | {d['n']} | {len(d['fp_cells'])} | "
                         f"{len(d['dispute_cells'])} | {d['rate']:.2%} |")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(OUT_MD.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
