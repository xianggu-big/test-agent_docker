"""阶段 3·件③④ 单测（2026-12-01 设计方案-阶段3 §8.1 ③④⑤⑥；MTA_TOOL_B / MTA_BUDGET 默认关）。

覆盖：
- 件③ 目录白名单过滤+超上限拒绝+金丝雀失败禁用（canary 只降本任务可见性+记账，
  不动全局 status）；argv 固定模板+args_schema 校验拒绝注入样本（路径分隔符/shell
  元字符/flag 注入/子命令白名单外）；主机执行面五条安全约束的可测半边。
- 件③ 真实目录条目打底验收：tool.defect.evidence 合规+三 fixture 真跑+handler 全链路
  （demo 走真脚本、evidence 走生产库只读）；plugin_runtime 不拾取（digest 空）。
- 件④ 预算表查表+S 档四值与现常量等价；MTA_BUDGET_TABLE 整体覆盖；size_profile 分档
  阈值与 scope 语义；观察包体量行有/无画像键两态；勘察笔记 tier≥L 触发+封顶 15 条丢最旧；
  L/XL 源码预算与靶点文件优先；strategy_node budget 接线（关态=原常量分支）。
铁律：零 API、零容器、零网络；tmp 目录隔离；生产库只读。
"""
import importlib
import json
import sqlite3
import types
from pathlib import Path

import pytest

from test_agent import config
from test_agent.skills import capabilities as cap_mod
from test_agent.skills import plugin_manager as pm
from test_agent.skills.capabilities import TaskCtx
from test_agent.skills.size_profile import budget_for, profile
from test_agent.skills.tool_loop import build_observation


# ---------- 公共小件 ----------

def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE tool_installations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL,
        catalog_id TEXT NOT NULL,
        version TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'installed',
        installed_at TEXT,
        verify_report TEXT)""")
    return conn


def _ctx(tmp_path, lang="python", conn=None, **snap):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return TaskCtx(task_id=1, session_id=1, workspace=ws, container_name="c",
                   primary_language=lang, image="img", state_snapshot=dict(snap),
                   conn=conn, runner=None, artifacts_dir=tmp_path / "artifacts")


def _tool_entry(**over):
    e = {"id": "tool.test.demo", "version": "1.0.0", "kind": "local-script",
         "source": {"type": "local-script", "path": "scripts/plugins/_toolb_demo.py"},
         "digest": "", "languages": ["*"],
         "entrypoint": "scripts/plugins/_toolb_demo.py",
         "subcommands": ["run"],
         "args_schema": {"type": "object",
                         "properties": {"subcommand": {"type": "string", "enum": ["run"]},
                                        "task_id": {"type": "string", "maxLength": 12,
                                                    "pattern": "[0-9]+"}},
                         "required": ["subcommand"], "additionalProperties": False},
         "permissions": {"fs": [], "network": "none", "secrets": []},
         "fixtures": [{"name": "happy_path",
                       "cmd": ["python", "{entrypoint}", "demo"],
                       "expect_exit": 0, "expect_contains": "TOOLB_OK"}],
         "status": "verified", "pain_point": "测试条目"}
    e.update(over)
    return e


def _make_root(tmp_path):
    """tmp ROOT_SRC + 确定性 demo 脚本（零 DB 零网——canary/handler 真跑用）。"""
    root = tmp_path / "repo"
    (root / "scripts" / "plugins").mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "plugins" / "_toolb_demo.py").write_text(
        "import json, sys\n"
        "if sys.argv[1] == 'demo':\n"
        "    print(json.dumps({'status': 'ok', 'metrics': {'n': 1},\n"
        "                      'message': 'TOOLB_OK demo'}))\n"
        "else:\n"
        "    kv = {sys.argv[i]: sys.argv[i + 1] for i in range(2, len(sys.argv) - 1, 2)}\n"
        "    print(json.dumps({'status': 'ok', 'metrics': {'task': 0},\n"
        "                      'message': 'run ' + kv.get('--task_id', '?')}))\n",
        encoding="utf-8")
    return root


def _write_catalog(tmp_path, entries):
    d = tmp_path / "tool_catalog"
    d.mkdir(parents=True, exist_ok=True)
    (d / "catalog.json").write_text(json.dumps({"schema_version": 1, "tools": entries},
                                               ensure_ascii=False), encoding="utf-8")
    return d / "catalog.json"


# ---------- 件③：目录白名单过滤 + 超上限 + 金丝雀 ----------

def test_toolb_select_whitelist_and_cap():
    """status/kind/语言/applies 白名单过滤+任务内启用上限（超上限拒绝）。"""
    entries = [
        _tool_entry(id="tool.test.a"),                          # 入选
        _tool_entry(id="tool.test.b", status="candidate"),      # status 剔除
        _tool_entry(id="tool.test.c", kind="plugin"),           # kind 剔除
        _tool_entry(id="tool.test.d", languages=["java"]),      # 语言不匹配
        _tool_entry(id="tool.test.e"),                          # 入选
        _tool_entry(id="tool.test.f"),                          # 超上限被拒
        _tool_entry(id="tool.test.g", applies={"languages": ["go"]}),   # applies 不匹配
    ]
    picked = cap_mod._tool_b_select(entries, "python", max_n=2)
    assert [e["id"] for e in picked] == ["tool.test.a", "tool.test.e"], \
        "白名单过滤+上限=2（第 3 条拒绝）"
    picked2 = cap_mod._tool_b_select(entries, "python", enabled_ids={"tool.test.f"}, max_n=2)
    assert [e["id"] for e in picked2] == ["tool.test.f", "tool.test.a"], "已启用条目优先保留"
    picked3 = cap_mod._tool_b_select(entries, "python", disabled_ids={"tool.test.a"}, max_n=5)
    assert all(e["id"] != "tool.test.a" for e in picked3), "本任务禁用条目不再入选"


def test_toolb_canary_pass_fail_and_global_status_untouched(tmp_path, monkeypatch):
    """金丝雀：过=task 级 installed 行；败=task 级 failed 行（本任务禁用+记账），
    全局 status 永不动（catalog 条目原值保留——Agent 无权全局降级）。"""
    monkeypatch.setattr(pm, "ROOT_SRC", _make_root(tmp_path))
    conn = _conn()
    entry = _tool_entry()
    rep = pm.canary_or_disable(conn, entry, 7)
    assert rep["ok"], rep
    rows = conn.execute("SELECT task_id, status FROM tool_installations "
                        "WHERE task_id=7").fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "installed"
    assert entry["status"] == "verified", "金丝雀通过也不改目录全局 status"
    bad = _tool_entry(id="tool.test.bad",
                      fixtures=[{"name": "happy_path",
                                 "cmd": ["python", "{entrypoint}", "demo"],
                                 "expect_exit": 0, "expect_contains": "NEVER_MATCH"}])
    rep2 = pm.canary_or_disable(conn, bad, 7)
    assert not rep2["ok"]
    row2 = conn.execute("SELECT status, verify_report FROM tool_installations "
                        "WHERE catalog_id='tool.test.bad' AND task_id=7").fetchone()
    assert row2["status"] == "failed" and "canary" in row2["verify_report"], "失败记账"
    assert bad["status"] == "verified", "金丝雀失败也绝不动全局 status（人工 set_status）"


def test_toolb_menu_flag_on_off_and_cap(tmp_path, monkeypatch):
    """旗标开=目录条目包成 tool_ 能力入菜单（超上限拒绝）；旗标关=菜单零新增。"""
    monkeypatch.setattr(pm, "ROOT_SRC", _make_root(tmp_path))
    _write_catalog(tmp_path, [_tool_entry(), _tool_entry(id="tool.test.b"),
                              _tool_entry(id="tool.test.c")])
    monkeypatch.setattr(pm, "CATALOG_PATH",
                        tmp_path / "tool_catalog" / "catalog.json")
    monkeypatch.setattr(config, "TOOL_B_ENABLED", True)
    caps = cap_mod._build_capabilities(_ctx(tmp_path))
    tool_ids = [c.id for c in caps if c.id.startswith("tool_")]
    assert tool_ids == ["tool_tool.test.demo", "tool_tool.test.b"], "3 条目录只进 2（上限）"
    tool_caps = [c for c in caps if c.id.startswith("tool_")]
    assert all(c.risk == "R0" and c.kind == "observe" and not c.needs_container
               for c in tool_caps)
    monkeypatch.setattr(config, "TOOL_B_ENABLED", False)
    caps_off = cap_mod._build_capabilities(_ctx(tmp_path))
    assert all(not c.id.startswith("tool_") for c in caps_off), "旗标关=菜单零新增"


def test_toolb_handler_arg_injection_denied_and_disabled(tmp_path, monkeypatch):
    """约束②⑤：注入样本全拒（路径分隔符/shell 元字符/flag 注入/子命令白名单外/
    未知键/超 pattern）→ 违规记账 → 本任务禁用。"""
    monkeypatch.setattr(pm, "ROOT_SRC", _make_root(tmp_path))
    entry = _tool_entry()
    conn = _conn()
    ctx = _ctx(tmp_path, conn=conn)
    for bad in ({"subcommand": "run", "task_id": "1; rm -rf /"},
                {"subcommand": "run", "task_id": "a/b"},
                {"subcommand": "run", "task_id": "\\\\host\\share"},
                {"subcommand": "run", "task_id": "$(whoami)"},
                {"subcommand": "run", "task_id": "`id`"},
                {"subcommand": "run", "task_id": "5 | cat"},
                {"subcommand": "run", "task_id": "-x"},
                {"subcommand": "run", "task_id": "..\\x"},
                {"subcommand": "nukes"},
                {"task_id": "5"},                                  # 缺必填子命令
                {"subcommand": "run", "task_id": "5", "extra": 1}):  # 未知键
        r = cap_mod._tool_b_invoke(entry, ctx, dict(bad))
        assert r.status == "denied", f"{bad} 必须拒绝，实得 {r.status}: {r.summary}"
    viol = conn.execute("SELECT status, verify_report FROM tool_installations "
                        "WHERE task_id=1 AND verify_report LIKE 'tool_b_violation%'"
                        ).fetchall()
    assert viol, "违规必须记账（tool_b_violation）"
    # 记账后=本任务禁用：合法参数也直接 denied
    r2 = cap_mod._tool_b_invoke(entry, ctx, {"subcommand": "run", "task_id": "5"})
    assert r2.status == "denied" and "禁用" in r2.summary


def test_toolb_handler_happy_path_tmp_root(tmp_path, monkeypatch):
    """tmp 根全链路：金丝雀过 → demo 子命令真执行 → 协议归一 + 证据落盘。"""
    monkeypatch.setattr(pm, "ROOT_SRC", _make_root(tmp_path))
    entry = _tool_entry()
    conn = _conn()
    ctx = _ctx(tmp_path, conn=conn)
    r = cap_mod._tool_b_invoke(entry, ctx, {"subcommand": "run", "task_id": "5"})
    assert r.status == "ok" and "run 5" in r.summary, r.summary
    assert r.evidence and Path(r.evidence[0]["path"]).exists(), "证据落盘"
    # 第二次调用跳过金丝雀（task 级 installed 已在账）
    n = conn.execute("SELECT COUNT(*) AS n FROM tool_installations").fetchone()["n"]
    r2 = cap_mod._tool_b_invoke(entry, ctx, {"subcommand": "run", "task_id": "6"})
    assert r2.status == "ok" and "run 6" in r2.summary
    n2 = conn.execute("SELECT COUNT(*) AS n FROM tool_installations").fetchone()["n"]
    assert n2 == n, "已启用条目不重复金丝雀"


def test_toolb_real_catalog_entry_and_handler(tmp_path):
    """真实目录条目打底验收（§4.3#5）：条目合规 + handler demo 全链路（金丝雀真跑
    三 fixture）+ evidence 子命令走生产库只读。零 API 零网。"""
    entries = pm.load_catalog()          # 真仓库 catalog.json（只读）
    entry = next(e for e in entries if e["id"] == "tool.defect.evidence")
    assert entry["kind"] == "local-script" and len(entry["fixtures"]) == 3
    assert entry["status"] in ("verified", "active")
    conn = _conn()
    ctx = _ctx(tmp_path, conn=conn)
    r = cap_mod._tool_b_invoke(entry, ctx, {"subcommand": "demo"})
    assert r.status == "ok" and r.metrics.get("failed") == 2, r.summary
    assert r.evidence and Path(r.evidence[0]["path"]).exists()
    rows = conn.execute("SELECT status FROM tool_installations WHERE catalog_id=?",
                        (entry["id"],)).fetchall()
    assert rows and rows[-1]["status"] == "installed", "真实条目金丝雀（三 fixture 真跑）记账"
    conn2 = _conn()
    ctx2 = _ctx(tmp_path, conn=conn2)
    r2 = cap_mod._tool_b_invoke(entry, ctx2, {"subcommand": "evidence", "task_id": "1"})
    assert r2.status == "ok" and isinstance(r2.metrics.get("failed"), int), \
        "生产库只读查询（collect_failure_evidence CLI 包装）"


def test_toolb_entry_invisible_to_plugin_runtime(tmp_path):
    """隔离锁：件③条目 digest 空 → plugin_runtime 不拾取（不给关态菜单加东西）；
    MTA_TOOL_B 才是它的唯一入菜单通道。"""
    from test_agent.skills import plugin_runtime as prt
    ctx = _ctx(tmp_path, lang="java")    # java 才会看到既有 active 的 jacoco 条目
    ids = [c.id for c in prt.catalog_capabilities(ctx)]
    assert "plugin.tool.defect.evidence" not in ids, "digest 空=runtime 不拾取"


def test_stage3_flags_default_states():
    """默认态（2026-12-02 拍板 A）：件①②默认开（cx1 验收配置）；件③④维持默认关（新旗标默认关铁律）。"""
    assert config.TOOL_B_ENABLED is False
    assert config.AGENT_LOOP_BUDGET_ENABLED is False
    # 拍板 A（2026-12-02）：件①②对称断言翻默认开
    assert config.HYP_GATE_ENABLED is True
    assert config.CONVENTION_EXEMPT_ENABLED is True
    assert config.TOOL_B_MAX_PER_TASK == 2


# ---------- 件④：预算表 / 画像 / 观察包 / 分层阅读 ----------

def test_budget_tier_table_and_s_equals_constants():
    """S 档四值=现 AGENT_LOOP_* 常量（关态与 S 档等价）；M/L/XL=提案 §6.2 起始值。"""
    assert budget_for("S") == {"max_steps": config.AGENT_LOOP_MAX_STEPS,
                               "max_tokens": config.AGENT_LOOP_MAX_TOKENS,
                               "max_seconds": config.AGENT_LOOP_MAX_SECONDS,
                               "observe_cap": config.AGENT_LOOP_OBSERVE_CAP}
    assert budget_for("S") == {"max_steps": 8, "max_tokens": 30000,
                               "max_seconds": 600, "observe_cap": 3}
    assert budget_for("M") == {"max_steps": 16, "max_tokens": 80000,
                               "max_seconds": 600, "observe_cap": 8}
    assert budget_for("L") == {"max_steps": 32, "max_tokens": 200000,
                               "max_seconds": 600, "observe_cap": 16}
    assert budget_for("XL") == {"max_steps": 48, "max_tokens": 300000,
                                "max_seconds": 600, "observe_cap": 24}
    assert budget_for(None) == budget_for("S"), "未知/None 档回落 S=现值"
    assert budget_for("junk") == budget_for("S")


def test_budget_table_env_override(monkeypatch):
    """MTA_BUDGET_TABLE 整体覆盖（标定实验入口）；非法 JSON=诚实回退默认表。"""
    from test_agent.skills import size_profile as sp
    monkeypatch.setenv("MTA_BUDGET_TABLE",
                       '{"S": {"max_steps": 99, "max_tokens": 111, '
                       '"max_seconds": 222, "observe_cap": 333}}')
    importlib.reload(config)
    try:
        assert config.AGENT_LOOP_BUDGET_TIERS["S"]["max_steps"] == 99
        assert budget_for("S")["max_steps"] == 99
        assert budget_for("M")["max_steps"] == 99, "整体覆盖后缺档→回落表内 S（文档化语义）"
    finally:
        monkeypatch.undo()
        importlib.reload(config)
    assert config.AGENT_LOOP_BUDGET_TIERS["S"]["max_steps"] == 8, "恢复默认表"
    monkeypatch.setenv("MTA_BUDGET_TABLE", "{not-json")
    importlib.reload(config)
    try:
        assert config.AGENT_LOOP_BUDGET_TIERS["S"]["max_steps"] == 8, "非法 JSON=回退默认"
    finally:
        monkeypatch.undo()
        importlib.reload(config)
    assert sp.budget_for("S")["max_tokens"] == 30000


def _make_ws(tmp_path, name, n_lines):
    ws = tmp_path / name
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "app.py").write_text("x = 1\n" * n_lines, encoding="utf-8")
    (ws / "src" / "test_app.py").write_text("def test_x():\n    assert True\n",
                                            encoding="utf-8")
    return ws


def test_size_profile_tiers_scope_and_tests(tmp_path):
    """分档阈值（S≤2千/M 2千–2万/L 2万–10万/XL>10万）+scope 前缀语义+test 计数。"""
    p = profile(_make_ws(tmp_path, "ws_s", 100))
    assert p["tier"] == "S" and p["files"] == 2 and p["test_files"] == 1
    assert p["max_file"] == "src/app.py" and p["max_file_lines"] == 100
    assert profile(_make_ws(tmp_path, "ws_m", 2001))["tier"] == "M", "2001 行>M 门槛下界"
    assert profile(_make_ws(tmp_path, "ws_l", 20001))["tier"] == "L"
    assert profile(_make_ws(tmp_path, "ws_xl", 100001))["tier"] == "XL"
    assert profile(_make_ws(tmp_path, "ws_edge", 1998))["tier"] == "S", "≤2 千行=S（含 test 文件合计）"
    # scope 语义：只统计命中前缀的文件（与 gen_tests 同款前缀规则）
    ws = _make_ws(tmp_path, "ws_scope", 100)
    (ws / "other").mkdir()
    (ws / "other" / "z.py").write_text("y = 2\n" * 500, encoding="utf-8")
    p2 = profile(ws, scope_paths=["src"])
    assert p2["files"] == 2 and p2["lines"] == 100 + 2, "scope 外不计入"
    assert p2["scope"] == ["src"]


def test_observation_size_line_two_states(tmp_path):
    """观察包体量行：有画像键才渲染（关态无键=输出逐字节不变——两态快照比对）。"""
    ctx_off = _ctx(tmp_path)
    kw = dict(goal="目标", mode="strategy", menu=[],
              recent_evidence=[], budget={"max_steps": 8, "max_tokens": 30000,
                                          "max_seconds": 600, "observe_cap": 3},
              used={"steps": 1, "tokens": 0, "seconds": 0})
    obs_off = build_observation(ctx_off, **kw)
    assert "体量=" not in obs_off, "无画像键不渲染"
    obs_off2 = build_observation(ctx_off, full_evidence=[{"step": 1, "capability": "c",
                                                          "status": "ok",
                                                          "summary": "s"}], **kw)
    assert obs_off2 == obs_off, "full_evidence 传入但关态=逐字节不变"
    prof = {"tier": "M", "files": 2, "lines": 10}
    ctx_on = _ctx(tmp_path, agent_size_profile=prof)
    obs_on = build_observation(ctx_on, **kw)
    assert "体量=M（files=2 lines=10）" in obs_on


def test_observation_scout_notes_l_tier(tmp_path, monkeypatch):
    """勘察笔记：只 MTA_BUDGET∧tier≥L 开；全程证据头行（summary[:100]）封顶 15 条丢最旧。"""
    monkeypatch.setattr(config, "AGENT_LOOP_BUDGET_ENABLED", True)
    long_summary = "摘要" * 200            # 400 字 > 100
    full = [{"step": i, "capability": f"cap{i}", "status": "ok",
             "summary": long_summary} for i in range(1, 21)]
    kw = dict(goal="目标", mode="strategy", menu=[],
              recent_evidence=[], budget={"max_steps": 8, "max_tokens": 30000,
                                          "max_seconds": 600, "observe_cap": 3},
              used={"steps": 1, "tokens": 0, "seconds": 0})
    ctx_l = _ctx(tmp_path, agent_size_profile={"tier": "L", "files": 2, "lines": 30000})
    obs = build_observation(ctx_l, full_evidence=full, **kw)
    assert "## 勘察笔记" in obs and obs.index("## 勘察笔记") < obs.index("## 近期证据"), \
        "勘察笔记在近期证据上方"
    head_lines = [ln for ln in obs.splitlines() if ln.startswith("- step")]
    assert len(head_lines) == 15, "封顶 15 条"
    assert "- step20 cap20=ok" in obs and "- step1 cap1=ok" not in obs, "丢最旧"
    assert any("丢最旧 5 条" in ln for ln in obs.splitlines()), "丢弃注记"
    for ln in head_lines:
        assert len(ln) <= 160, f"summary[:100] 截断：{len(ln)}"
    ctx_m = _ctx(tmp_path, agent_size_profile={"tier": "M", "files": 2, "lines": 100})
    assert "## 勘察笔记" not in build_observation(ctx_m, full_evidence=full, **kw), \
        "M 档维持近期证据现状"
    monkeypatch.setattr(config, "AGENT_LOOP_BUDGET_ENABLED", False)
    assert "## 勘察笔记" not in build_observation(ctx_l, full_evidence=full, **kw), \
        "旗标关=零渲染"


def test_gen_sources_layered_budget_and_target_priority(tmp_path):
    """L/XL 源码预算 48000 + 靶点文件优先收录；None/M=24000 现值。"""
    from test_agent.skills.gen_tests import _collect_sources_detailed
    ws = tmp_path / "ws"
    ws.mkdir()
    # 多函数结构（每函数 ≈600 字符）——预算截断走逐函数切片路径，L 档增量可见
    fn = "\n".join(f"def f{i}():\n    #{' pad' * 60}\n    x = {i}\n"
                   for i in range(40))   # ≈24000 字符/文件
    for name in ("alpha.py", "beta.py", "gamma.py"):
        (ws / name).write_text(fn, encoding="utf-8")
    s_none, sk_none = _collect_sources_detailed(ws, "python")
    s_l, sk_l = _collect_sources_detailed(ws, "python", tier="L")
    chars_none = sum(len(t) for _, t in s_none)
    chars_l = sum(len(t) for _, t in s_l)
    assert chars_none <= 24000 < chars_l <= 48000, \
        f"关态=24000 现值，L=48000：{chars_none} vs {chars_l}"
    assert any("beta.py" in rel for rel, _ in s_l), "L 档 48000 预算装下更多文件"
    # 靶点文件优先：XL + target beta.py → beta.py 排头（关态/M 不重排）
    s_xl, _ = _collect_sources_detailed(ws, "python", tier="XL", target_files=["beta.py"])
    assert s_xl[0][0].startswith("beta.py"), "靶点文件优先收录"
    s_m, _ = _collect_sources_detailed(ws, "python", tier="M", target_files=["beta.py"])
    assert s_m[0][0].startswith("alpha.py"), "M 档不重排（目录序）"


def test_state_declares_size_profile():
    """366 教训锁：agent_size_profile 必须在 TaskState 声明（未声明=LangGraph 过滤）。"""
    from test_agent.graph.state import TaskState
    assert "agent_size_profile" in TaskState.__annotations__


def _deps(tmp_path, monkeypatch):
    from test_agent.graph import agent_nodes as an
    from test_agent.store import db
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    conn = db.get_conn()
    return an, types.SimpleNamespace(conn=conn, registry=None, runner=None, skills={})


def test_strategy_node_budget_wiring_on(tmp_path, monkeypatch):
    """件④ 接线（开态）：画像进 ctx 快照与 out；budget=budget_for(tier)；
    观察包在 run_tool_loop 收到的 ctx 里可读画像。"""
    an, deps = _deps(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "AGENT_LOOP_BUDGET_ENABLED", True)
    ws = _make_ws(tmp_path, "ws_m", 2001)          # >2 千行=M 档
    captured = {}

    def _fake_loop(deps_, ctx, **kw):
        captured["budget"] = dict(kw["budget"])
        captured["profile"] = ctx.state_snapshot.get("agent_size_profile")
        return {"stop": "goal_met", "steps": 1,
                "used": {"tokens": 0, "seconds": 0}, "evidence": [],
                "payload": {"strategy": {}}, "prompt_version": "v4"}

    monkeypatch.setattr(an, "run_tool_loop", _fake_loop)
    state = {"task_id": 1, "session_id": 1, "workspace": str(ws),
             "requirement": "测试", "round_no": 1}
    out = an.make_agent_nodes(deps)["strategy"](state)
    assert captured["budget"] == budget_for("M"), "开态预算=查表 M 档"
    assert captured["profile"] and captured["profile"]["tier"] == "M", "画像进 ctx 快照"
    assert out["agent_size_profile"]["tier"] == "M", "画像随 out 跨节点"
    assert out["agent_budget"]["max_steps"] == 16


def test_strategy_node_budget_wiring_off(tmp_path, monkeypatch):
    """件④ 接线（关态）：budget=原 config 常量分支逐字节；out 无画像键。"""
    an, deps = _deps(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "AGENT_LOOP_BUDGET_ENABLED", False)
    ws = _make_ws(tmp_path, "ws_m", 2001)
    captured = {}

    def _fake_loop(deps_, ctx, **kw):
        captured["budget"] = dict(kw["budget"])
        captured["profile"] = ctx.state_snapshot.get("agent_size_profile")
        return {"stop": "goal_met", "steps": 1,
                "used": {"tokens": 0, "seconds": 0}, "evidence": [],
                "payload": {"strategy": {}}, "prompt_version": "v4"}

    monkeypatch.setattr(an, "run_tool_loop", _fake_loop)
    state = {"task_id": 1, "session_id": 1, "workspace": str(ws),
             "requirement": "测试", "round_no": 1}
    out = an.make_agent_nodes(deps)["strategy"](state)
    assert captured["budget"] == {"max_steps": config.AGENT_LOOP_MAX_STEPS,
                                  "max_tokens": config.AGENT_LOOP_MAX_TOKENS,
                                  "max_seconds": config.AGENT_LOOP_MAX_SECONDS,
                                  "observe_cap": config.AGENT_LOOP_OBSERVE_CAP}, \
        "关态走原 config 常量分支"
    assert captured["profile"] is None and "agent_size_profile" not in out, \
        "关态零画像键"
