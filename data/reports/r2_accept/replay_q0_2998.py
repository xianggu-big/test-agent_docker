# -*- coding: utf-8 -*-
"""Q0 验收②：离线回放 tid 2998（R1b go 争议格）——旗标开时 all_unfounded 翻转。"""
import sys
sys.path.insert(0, r"D:\test agent_docker")
import sqlite3
from test_agent import config
from test_agent.skills.expectation_audit import audit_retained_failures

conn = sqlite3.connect(r"D:\test agent_docker\data\test_agent.db")
conn.row_factory = sqlite3.Row
rows = conn.execute(
    "SELECT nodeid, status FROM test_case_results "
    "WHERE task_id=2998 AND status='failed' ORDER BY id").fetchall()
stdout = "\n".join(f"FAILED {r['nodeid']} - x" for r in rows) + "\n1 failed"

for flag in (False, True):
    config.EXPECT_ANCHOR_ENABLED = flag
    res = audit_retained_failures(conn, 2998, stdout)
    n_unf = res["n_unfounded"]
    print(f"[flag={flag}] n_failed={res['n_failed']} n_unfounded={n_unf} "
          f"all_unfounded={res['all_unfounded']}")
    if flag:
        for row in res["rows"]:
            print("   ", row["name"][:44], "| unfounded:", row["unfounded"])
        assert res["all_unfounded"] is False, "旗标开仍全无据——翻转未发生!"
print("[PASS] 2998 旗标开: all_unfounded True->False -> 不再降争议区（真检出恢复 defect lane）")
