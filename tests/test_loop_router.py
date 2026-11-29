"""阶段 2·D5 难度路由闸（MTA_LOOP_ROUTER 默认关）锁测试——全零 LLM、零容器。

1) gate1：阈值 None → 恒判难（宁多开不漏检）；给阈值时泛需求 39 字→hard、契约需求→easy；
   S3 具体度纯文本可复算。
2) gate2：coverage_line>0.985 ∧ n_cases>26.5 → hard（AND）；阈值 None → easy。
3) strategy 直通：路由开 ∧ 判易 → 不调 run_tool_loop（monkeypatch 断言），返回
   agent_strategy=={} ∧ agent_loop_enabled False ∧ agent_route.final=="fixed"；判难 → 调循环、
   route 进 out；路由关 → 不调 gate1、返回值无 agent_route 键（逐字节不变）。
4) _after_evaluate_agent：路由关=原三分支逐字节；路由开读 gate2 判 diagnose/generate。
5) run_scale.arm_loop_enabled：route_json.final 优先，缺列/空回落 flags。
"""
import json
import sqlite3
import types

import pytest

from test_agent import config
from test_agent.graph import builder
from test_agent.skills import loop_router as lr
from test_agent.store import db

GENERIC_39 = "测试项目的核心功能：正常输入、边界值、非法输入与错误处理，覆盖主要接口/函数。"
CONTRACT = "POST /api/coupons 返回 201；金额 ≤0 应返回 400；read_order 按契约返回 200；" \
           "coupon_id 字段必填"


# ---------------- gate1 ----------------
def test_gate1_阈值None_恒判难(monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE1", None)
    for req in (GENERIC_39, CONTRACT, ""):
        r = lr.gate1({"requirement": req, "index_hit": {"kind": "module"}})
        assert r["decision"] == "hard", req
        assert r["thresholds"] is None and "宁多开" in r["reason"]


def test_gate1_S3具体度_泛需求与契约需求分开():
    s_generic = lr.specificity(GENERIC_39)
    s_contract = lr.specificity(CONTRACT)
    assert s_generic["chars"] == 39 and s_generic["vague_words"] == 3
    assert s_generic["numbers_per_clause"] == 0 and s_generic["status_codes_per_clause"] == 0
    assert s_contract["vague_words"] == 0
    assert s_contract["status_codes_per_clause"] > 0 and s_contract["numbers_per_clause"] > 0


def test_gate1_给阈值_泛需求难_契约需求易(monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE1", {"s1_lt": 0.3, "vague_gte": 2})
    r_hard = lr.gate1({"requirement": GENERIC_39, "index_hit": {"kind": "endpoints", "endpoints_n": 7}})
    r_easy = lr.gate1({"requirement": CONTRACT, "index_hit": {"kind": "module", "confidence": "high"}})
    assert r_hard["decision"] == "hard"          # 模糊词 3 ≥2 ∧ 零数字
    assert r_easy["decision"] == "easy"
    assert r_hard["signals"]["S1"] is None       # S1 需索引文档，strategy 节点不可得→如实 None
    assert r_hard["signals"]["S2"]["kind"] == "endpoints" and r_hard["signals"]["S2"]["endpoints_n"] == 7
    assert r_easy["signals"]["S2"]["confidence"] == "high"


def test_gate1_index_hit缺失不炸(monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE1", {"s1_lt": 0.3, "vague_gte": 2})
    r = lr.gate1({"requirement": GENERIC_39})
    assert r["decision"] == "hard" and r["signals"]["S2"]["kind"] is None


# ---------------- gate2 ----------------
def _conn_with_cases(tmp_path, n_cases, n_explicit=0):
    db.init_db(tmp_path / "t.db")
    c = db.get_conn(tmp_path / "t.db")
    uid = c.execute("INSERT INTO users(username, password_hash) VALUES ('u','x')").lastrowid
    pid = c.execute("INSERT INTO projects(user_id, repo_url, name) VALUES (?,'r','n')", (uid,)).lastrowid
    tid = c.execute("INSERT INTO test_tasks(project_id, user_id, coverage_target, status, confirmed) "
                    "VALUES (?,?,0.7,'running',1)", (pid, uid)).lastrowid
    sid = c.execute("INSERT INTO test_scripts(task_id, filename, framework, content, content_hash) "
                    "VALUES (?, 't.py', 'pytest', 'def test_x(): pass', 'h1')", (tid,)).lastrowid
    for i in range(n_cases):
        basis = "需求明示" if i < n_explicit else "模型推断"
        c.execute("INSERT INTO test_cases(script_id, name, source, enabled, expected_basis, content) "
                  "VALUES (?, ?, 'ai', 1, ?, 'def test_x(): pass')", (sid, f"c{i}", basis))
    c.commit()
    return c, tid


def test_gate2_覆盖率与用例数AND_判难(tmp_path, monkeypatch):
    c, tid = _conn_with_cases(tmp_path, 30, n_explicit=6)
    r = lr.gate2(c, tid, {"coverage_line": 0.99, "index_endpoint_gaps": []})
    assert r["decision"] == "hard"
    assert r["signals"]["n_cases"] == 30 and r["signals"]["需求明示占比"] == 0.2
    assert r["directional"] is True and "coverage_line>0.985" in r["reason"]
    # 覆盖率高但用例少 → 易；用例多但覆盖率低 → 易
    assert lr.gate2(c, tid, {"coverage_line": 0.99})["decision"] == "hard"
    c2, tid2 = _conn_with_cases(tmp_path / "b", 10)
    assert lr.gate2(c2, tid2, {"coverage_line": 0.995})["decision"] == "easy"
    r_low = lr.gate2(c, tid, {"coverage_line": 0.7})
    assert r_low["decision"] == "easy"
    assert lr.gate2(c, tid, {"coverage_line": None})["decision"] == "easy"   # 无覆盖率=不可判→易


def test_gate2_阈值None_闸关恒易(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE2", None)
    c, tid = _conn_with_cases(tmp_path, 40)
    r = lr.gate2(c, tid, {"coverage_line": 1.0})
    assert r["decision"] == "easy" and r["thresholds"] is None


def test_gate2_端点缺口计入信号(tmp_path):
    c, tid = _conn_with_cases(tmp_path, 5)
    r = lr.gate2(c, tid, {"coverage_line": 0.5, "index_endpoint_gaps": ["GET /a", "POST /b"]})
    assert r["signals"]["端点缺口"] == 2 and r["signals"]["dispute 占比"] is None


def test_route_after_gate2():
    assert lr.route_after_gate2({"agent_route": {"gate2": {"decision": "hard"}}}, "generate") == "diagnose"
    assert lr.route_after_gate2({"agent_route": {"gate2": {"decision": "easy"}}}, "generate") == "generate"
    assert lr.route_after_gate2({}, "generate") == "generate"


# ---------------- strategy 直通 ----------------
def _agent_deps(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    conn = db.get_conn()
    return types.SimpleNamespace(
        conn=conn, registry=types.SimpleNamespace(register=lambda s: None),
        runner=types.SimpleNamespace(cleanup=lambda n: None,
                                     client=types.SimpleNamespace(containers=None)),
        skills={})


def _state(tmp_path):
    return {"task_id": 1, "session_id": 1, "requirement": GENERIC_39,
            "workspace": str(tmp_path), "round_no": 0,
            "index_hit": {"kind": "endpoints", "confidence": None, "endpoints_n": 7}}


def test_strategy_判易直通_不调LLM(tmp_path, monkeypatch):
    from test_agent.graph import agent_nodes
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", True)
    monkeypatch.setattr(config, "AGENT_LOOP_ENABLED", True)
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE1", {"s1_lt": 0.3, "vague_gte": 2})
    calls = []
    monkeypatch.setattr(agent_nodes, "run_tool_loop",
                        lambda *a, **k: calls.append(k.get("phase")) or _boom())
    nodes = agent_nodes.make_agent_nodes(_agent_deps(tmp_path, monkeypatch))
    st = _state(tmp_path); st["requirement"] = CONTRACT          # 判易
    out = nodes["strategy"](st)
    assert calls == [], "判易必须直通，不得调用 run_tool_loop"
    assert out == {"agent_loop_enabled": False, "agent_strategy": {},
                   "agent_route": {"gate1": out["agent_route"]["gate1"], "final": "fixed"}}
    assert out["agent_route"]["gate1"]["decision"] == "easy"
    assert out["agent_route"]["gate1"]["signals"]["S2"]["endpoints_n"] == 7


def test_strategy_判难_走循环且route进out(tmp_path, monkeypatch):
    from test_agent.graph import agent_nodes
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", True)
    monkeypatch.setattr(config, "AGENT_LOOP_ENABLED", True)
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE1", None)       # 恒难
    calls = []

    def fake_loop(deps, ctx, **k):
        calls.append(k.get("phase"))
        return {"payload": {"strategy": {"priorities": [{"id": "p1"}]}}, "steps": 2,
                "stop": "goal_met", "evidence": [], "used": {}, "prompt_version": "v"}
    monkeypatch.setattr(agent_nodes, "run_tool_loop", fake_loop)
    nodes = agent_nodes.make_agent_nodes(_agent_deps(tmp_path, monkeypatch))
    out = nodes["strategy"](_state(tmp_path))
    assert calls == ["agent_strategy"]
    assert out["agent_loop_enabled"] is True and out["agent_strategy"]["priorities"]
    assert out["agent_route"]["final"] == "loop" and out["agent_route"]["gate1"]["decision"] == "hard"


def test_strategy_路由关_返回值无route键_不调gate1(tmp_path, monkeypatch):
    from test_agent.graph import agent_nodes
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", False)
    monkeypatch.setattr(config, "AGENT_LOOP_ENABLED", True)
    monkeypatch.setattr(agent_nodes, "run_tool_loop",
                        lambda *a, **k: {"payload": {"strategy": {}}, "steps": 1, "stop": "goal_met",
                                         "evidence": [], "used": {}, "prompt_version": "v"})
    monkeypatch.setattr(lr, "gate1", lambda s: pytest.fail("路由关时不得调 gate1"))
    nodes = agent_nodes.make_agent_nodes(_agent_deps(tmp_path, monkeypatch))
    out = nodes["strategy"](_state(tmp_path))
    assert "agent_route" not in out and out["agent_loop_enabled"] is True


def _boom():
    raise AssertionError("run_tool_loop 不应被调用")


# ---------------- _after_evaluate_agent ----------------
def test_after_evaluate_路由关_原逻辑逐字节(monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", False)
    s = {"verdict": "repair_gen", "round_no": 1, "agent_route": {"gate2": {"decision": "hard"}}}
    assert builder._after_evaluate_agent(s) == "diagnose"       # 原逻辑：不看 gate2
    s["round_no"] = 3
    assert builder._after_evaluate_agent(s) == "generate"       # 原逻辑：超轮次直接 generate
    assert builder._after_evaluate_agent({"verdict": "pass", "round_no": 1}) == "report"
    assert builder._after_evaluate_agent({"verdict": "stop", "round_no": 1}) == "report"
    assert builder._after_evaluate_agent({"verdict": "repair_env", "round_no": 1}) == "provision"
    assert builder._after_evaluate_agent({"verdict": "repair_gen", "round_no": 1, "verify_mode": 1}) == "report"


def test_after_evaluate_路由开_读gate2(monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", True)
    hard = {"verdict": "repair_gen", "round_no": 1, "agent_route": {"gate2": {"decision": "hard"}}}
    assert builder._after_evaluate_agent(hard) == "diagnose"
    easy = {"verdict": "repair_gen", "round_no": 1, "agent_route": {"gate2": {"decision": "easy"}}}
    assert builder._after_evaluate_agent(easy) == "generate"     # 易：跳过 diagnose 省 LLM
    none = {"verdict": "repair_gen", "round_no": 1}
    assert builder._after_evaluate_agent(none) == "generate"     # 无 gate2（如 pass 轮）→ generate
    over = {"verdict": "repair_gen", "round_no": 5, "agent_route": {"gate2": {"decision": "hard"}}}
    assert builder._after_evaluate_agent(over) == "generate"     # 超轮次预算留给补测
    # pass/stop/repair_env/verify 四条前置分支不受路由影响
    assert builder._after_evaluate_agent({"verdict": "pass", "round_no": 1,
                                          "agent_route": {"gate2": {"decision": "hard"}}}) == "report"
    assert builder._after_evaluate_agent({"verdict": "repair_env", "round_no": 1,
                                          "agent_route": {"gate2": {"decision": "hard"}}}) == "provision"


# ---------------- run_scale.arm_loop_enabled ----------------
def _run_scale():
    import importlib.util
    from pathlib import Path
    p = Path(config.DATA_DIR).parent / "data/reports/agentloop_scale/run_scale.py"
    spec = importlib.util.spec_from_file_location("run_scale_a5", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_arm_loop_enabled_route_json优先_缺列回落flags(tmp_path, monkeypatch):
    m = _run_scale()
    monkeypatch.setattr(m, "PROD_DB", tmp_path / "x.db")
    # 旧库：无 route_json 列 → 回落 flags
    c = sqlite3.connect(tmp_path / "x.db")
    c.execute("CREATE TABLE agent_runs(id INTEGER PRIMARY KEY, task_id INT, config_json TEXT, route_json TEXT)")
    c.execute("INSERT INTO agent_runs(task_id, config_json, route_json) VALUES (1, ?, NULL)",
              (json.dumps({"flags": {"agent_loop_enabled": True}}),))
    c.execute("INSERT INTO agent_runs(task_id, config_json, route_json) VALUES (2, ?, ?)",
              (json.dumps({"flags": {"agent_loop_enabled": True}}), json.dumps({"final": "fixed"})))
    c.execute("INSERT INTO agent_runs(task_id, config_json, route_json) VALUES (3, ?, ?)",
              (json.dumps({"flags": {"agent_loop_enabled": True}}), json.dumps({"final": "escalated"})))
    c.execute("INSERT INTO agent_runs(task_id, config_json, route_json) VALUES (4, ?, 'not json')",
              (json.dumps({"flags": {"agent_loop_enabled": False}}),))
    c.execute("INSERT INTO agent_runs(task_id, config_json, route_json) VALUES (5, NULL, NULL)")
    c.commit(); c.close()
    assert m.arm_loop_enabled(1) is True      # 空 route → flags
    assert m.arm_loop_enabled(2) is False     # fixed：旗标开但实际走固定流程
    assert m.arm_loop_enabled(3) is True      # escalated
    assert m.arm_loop_enabled(4) is False     # 坏 JSON → 回落 flags
    assert m.arm_loop_enabled(5) is None
    assert m.arm_loop_enabled(99) is None     # 无 run 行


def test_arm_loop_enabled_老库无route列_不崩(tmp_path, monkeypatch):
    m = _run_scale()
    monkeypatch.setattr(m, "PROD_DB", tmp_path / "y.db")
    c = sqlite3.connect(tmp_path / "y.db")
    c.execute("CREATE TABLE agent_runs(id INTEGER PRIMARY KEY, task_id INT, config_json TEXT)")
    c.execute("INSERT INTO agent_runs(task_id, config_json) VALUES (1, ?)",
              (json.dumps({"flags": {"agent_loop_enabled": False}}),))
    c.commit(); c.close()
    assert m.arm_loop_enabled(1) is False
