# -*- coding: utf-8 -*-
"""QF 验收③：离线回放 tid 3007（R1b 误报格）+ 同格 23 格对照（防误伤面）。"""
import sys
sys.path.insert(0, r"D:\test agent_docker")
import sqlite3
from test_agent.skills.expectation_audit import (
    is_unfounded, _code_clauses_unanchored, _req_supports)

conn = sqlite3.connect(r"D:\test agent_docker\data\test_agent.db")
conn.row_factory = sqlite3.Row
req = conn.execute("SELECT requirement_text FROM test_tasks WHERE id=3007").fetchone()
req_text = req["requirement_text"]
case = conn.execute(
    "SELECT c.name, c.expected_basis, c.expected FROM test_cases c "
    "JOIN test_scripts s ON s.id=c.script_id WHERE s.task_id=3007 "
    "AND c.name LIKE '%read_order_after_create%'").fetchone()
print("[REPLAY tid 3007]", case["name"])
print("  basis:", case["expected_basis"])
print("  expected:", case["expected"])
unanch = _code_clauses_unanchored(case["expected"], req_text)
unf = is_unfounded(case["expected_basis"], case["expected"], req_text)
trace = _req_supports(case["expected"], req_text)
print(f"  R6 未锚上: {unanch} | 需求可溯: {trace} | is_unfounded: {unf}")
assert unf is True, "回放未翻转!"
print("  [PASS] 3007 误报形态翻转为无据 -> 进争议区（不再冒充 product_defect）")

rows = conn.execute(
    "SELECT c.name, c.expected_basis, c.expected FROM test_cases c "
    "JOIN test_scripts s ON s.id=c.script_id WHERE s.task_id=3007 "
    "AND c.name NOT LIKE '%read_order_after_create%'").fetchall()
n_flip = 0
for r in rows:
    u = is_unfounded(r["expected_basis"] or "", r["expected"] or "", req_text)
    if u:
        n_flip += 1
        print(f"  [对照] {r['name'][:52]} basis={r['expected_basis']} -> unfounded")
print(f"  其余 23 格判无据数: {n_flip}")
