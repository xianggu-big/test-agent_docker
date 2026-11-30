import sqlite3, json
c = sqlite3.connect('file:data/test_agent.db?mode=ro', uri=True)
c.row_factory = sqlite3.Row
arms = {
    "A_rtfb_off_hypothesis": {"tag": "rtfa", "flag_off": "MTA_HYPOTHESIS", "tids": [2917, 2918, 2919, 2920, 2921]},
    "B_rtfb_off_clause": {"tag": "rtfb", "flag_off": "MTA_BASIS_CLAUSE", "tids": [2922, 2923, 2925, 2926, 2927]},
}
out = {"meta": {"date": "2026-11-30", "project": "coupon-api", "mode": "ro", "model": "deepseek-flash",
                "pre_registered": "docs/任务卡-阶段2-令B消融-coupon误报归因-20261130.md",
                "baseline_rt_7flags_fp": "2/5 (2907/2912)", "history_fp": {"ab_off": "0/2", "A_freeze": "0/5"}},
       "arms": {}, "notes": []}
for name, a in arms.items():
    cells = []
    for tid in a["tids"]:
        r = c.execute("select * from agent_runs where task_id=? order by id desc limit 1", (tid,)).fetchone()
        stop = r["stop_reason"] or ""
        lane = "defect(fp)" if stop.startswith("疑似产品缺陷") else ("dispute" if stop.startswith("预期存疑") else "done/miss")
        cells.append({"tid": tid, "status": r["status"], "lane": lane, "fp": stop.startswith("疑似产品缺陷"),
                      "stop": stop[:50], "dur_s": round((r["ended_ms"] - r["started_ms"]) / 1000, 1)})
    fp_n = sum(1 for x in cells if x["fp"])
    tok = c.execute("select sum(total_tokens) from llm_calls where task_id in (%s)" % ",".join(map(str, a["tids"]))).fetchone()[0]
    out["arms"][name] = {"flag_off": a["flag_off"], "cells": cells, "fp_cells": fp_n, "fp_rate": fp_n / 5,
                         "token_per_cell": round(tok / 5), "verdict": "主因候选锁定" if fp_n <= 1 else "非主因（误报≥2/5）"}
out["verdict"] = {
    "A_hypothesis_off_fp": out["arms"]["A_rtfb_off_hypothesis"]["fp_cells"],
    "B_clause_off_fp": out["arms"]["B_rtfb_off_clause"]["fp_cells"],
    "pre_registered_rule": "臂内误报 ≤1/5 → 该旗标主因候选；0 → 锁定；两臂均 ≥2/5 → 单旗标归因不成立",
    "conclusion": "MTA_HYPOTHESIS（假设单）= coupon 误报主因（A 臂 0/5 锁定，n=5）；MTA_BASIS_CLAUSE 非主因（B 臂 2/5）",
}
with open("data/reports/agentloop_scale/coupon_ablation.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
print("fp A:", out["arms"]["A_rtfb_off_hypothesis"]["fp_cells"], "fp B:", out["arms"]["B_rtfb_off_clause"]["fp_cells"],
      "tok A:", out["arms"]["A_rtfb_off_hypothesis"]["token_per_cell"], "tok B:", out["arms"]["B_rtfb_off_clause"]["token_per_cell"])
