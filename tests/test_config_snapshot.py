# -*- coding: utf-8 -*-
"""运行账本配置快照键齐全锁（拍板 A 复核 I0-a，2026-12-02）。

翻默认开的旗标必须进 agent_runs.config_json.flags，否则翻前翻后只能靠 git_head
区分（复核卡 §3 I0-a）。本锁断言快照含全部开关键；新增开关时必须同步此锁。
"""
import json
import sqlite3

from test_agent import config
from test_agent.skills.run_ledger import build_config_json

EXPECTED_FLAG_KEYS = {
    # 旧四键（契约 §4 原有）
    "agent_loop_enabled", "run_ledger_enabled", "env_gate", "diff_gate",
    # 拍板 A（2026-12-02）默认开的七件 + 维持关三件（复核 I0-a 新增）
    "loop_router_enabled", "hyp_gate_enabled", "convention_exempt_enabled",
    "hypothesis_sheet_enabled", "basis_inherit_enabled",
    "expect_basis_audit_enabled", "basis_clause_enabled",
    "basis_scope_enabled", "tool_b_enabled", "agent_loop_budget_enabled",
}


def test_config_snapshot_flags_keys_complete(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "s.db"))
    snap = json.loads(build_config_json(conn, image="mta-py312"))
    flags = snap["flags"]
    missing = EXPECTED_FLAG_KEYS - set(flags)
    assert not missing, f"快照缺旗标键：{sorted(missing)}——新开关必须进快照（I0-a）"
    # 新默认值如实进快照（拍板 A：七件开）
    assert flags["agent_loop_enabled"] is True
    assert flags["hyp_gate_enabled"] is True
    assert flags["convention_exempt_enabled"] is True
    assert flags["hypothesis_sheet_enabled"] is True
    assert flags["basis_inherit_enabled"] is True
    assert flags["expect_basis_audit_enabled"] is True
    assert flags["loop_router_enabled"] is True
    # 维持关两件；R6 验收 PASS 后拍板翻默认开（2026-12-02）
    assert flags["basis_clause_enabled"] is False
    assert flags["basis_scope_enabled"] is True
    assert flags["tool_b_enabled"] is False
    assert flags["agent_loop_budget_enabled"] is False
    # 版本戳与镜像仍在
    assert snap.get("prompt_version") and snap.get("image") == "mta-py312"
