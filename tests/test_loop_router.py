"""阶段 2·D5 难度路由闸（MTA_LOOP_ROUTER 默认关）锁测试——全零 LLM、零容器。

1) gate1：阈值 None → 恒判难（宁多开不漏检）；给阈值时泛需求 39 字→hard、真实样例 REQUIREMENT.md→easy
   （卡面原文「REQUIREMENT.md→easy」，不用手拼契约串）；S3 具体度纯文本可复算。
2) gate2：coverage_line>0.985 ∧ n_cases>26.5 → hard（AND）；阈值 None → easy；n_cases 与 A1 回测
   同口径（test_case_results 首轮执行结果行数，非 test_cases 定义数）。
3) strategy 直通：路由开 ∧ 判易 → 不调 run_tool_loop（monkeypatch 断言），返回
   agent_strategy=={} ∧ agent_loop_enabled False ∧ agent_route.final=="fixed"；判难 → 调循环、
   route 进 out；路由关 → 不调 gate1、返回值无 agent_route 键（逐字节不变）。
4) _after_evaluate_agent：路由关=原三分支逐字节；路由开读 gate2 判 diagnose/generate。
5) 真实 evaluate 节点驱动：闸 2 拿到本轮解析覆盖率（非 state 键）→ gate2.hard → final=escalated
   → _after_evaluate_agent 路由 diagnose；路由关时 evaluate 返回值无 agent_route 键。
6) run_scale.arm_loop_enabled：route_json.final 优先，缺列/空回落 flags。
7) 真实 analyze 节点驱动：index_hit 摘要按 LOOP_ROUTER_ENABLED 门写——关=state/out 都不多出该键
   （索引闭包/端点路由本身照常）；开=state 与 out 同一份、kind/module/confidence/endpoints_n 四字段齐全。
"""
import json
import sqlite3
import types
from pathlib import Path

import pytest

from test_agent import config
from test_agent.graph import builder
from test_agent.skills import loop_router as lr
from test_agent.store import db

GENERIC_39 = "测试项目的核心功能：正常输入、边界值、非法输入与错误处理，覆盖主要接口/函数。"
CONTRACT = "POST /api/coupons 返回 201；金额 ≤0 应返回 400；read_order 按契约返回 200；" \
           "coupon_id 字段必填"
# 卡面「REQUIREMENT.md→easy」：真实样例项目的需求文件（带端点/字段/状态码），不手拼
REQ_MD_PATH = (Path(__file__).resolve().parents[1]
               / "data" / "demo" / "L2场景-coupon-api" / "REQUIREMENT.md")


def _requirement_md() -> str:
    return REQ_MD_PATH.read_text(encoding="utf-8")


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


def test_gate1_给阈值_泛需求难_REQUIREMENT_md易(monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE1", {"s1_lt": 0.3, "vague_gte": 2})
    r_hard = lr.gate1({"requirement": GENERIC_39, "index_hit": {"kind": "endpoints", "endpoints_n": 7}})
    req_md = _requirement_md()                       # 真实 REQUIREMENT.md（非手拼契约串）
    assert "201" in req_md and "404" in req_md and "discount" in req_md, REQ_MD_PATH
    r_easy = lr.gate1({"requirement": req_md, "index_hit": {"kind": "module", "confidence": "high"}})
    assert r_hard["decision"] == "hard"          # 模糊词 3 ≥2 ∧ 零数字
    assert r_easy["decision"] == "easy"
    s3 = r_easy["signals"]["S3"]
    assert s3["vague_words"] == 0 and s3["status_codes_per_clause"] > 0
    assert r_hard["signals"]["S1"] is None       # S1 需索引文档，strategy 节点不可得→如实 None
    assert r_hard["signals"]["S2"]["kind"] == "endpoints" and r_hard["signals"]["S2"]["endpoints_n"] == 7
    assert r_easy["signals"]["S2"]["confidence"] == "high"


def test_gate1_index_hit缺失不炸(monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE1", {"s1_lt": 0.3, "vague_gte": 2})
    r = lr.gate1({"requirement": GENERIC_39})
    assert r["decision"] == "hard" and r["signals"]["S2"]["kind"] is None


# ---------------- gate2 ----------------
def _conn_with_cases(tmp_path, n_cases, n_explicit=0, n_results=None):
    """n_cases＝test_cases 定义数；n_results＝首轮 test_case_results 执行行数（缺省=同定义数）。"""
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
    for i in range(n_cases if n_results is None else n_results):
        c.execute("INSERT INTO test_case_results(task_id, round_no, level, nodeid, name, status, origin) "
                  "VALUES (?, 1, 'L1', ?, ?, 'passed', 'generated')", (tid, f"t.py::c{i}", f"c{i}"))
    c.commit()
    return c, tid


def test_gate2_覆盖率与用例数AND_判难(tmp_path):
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


def test_gate2_n_cases按A1口径_执行结果行数而非定义数(tmp_path):
    """阈值 26.5 选自 A1 回测 s4_of 的 n_cases（首轮 test_case_results 行数）——闸必须同源：
    定义 40 条但首轮只执行 10 条 → 易；定义 10 条但执行 30 行 → 难；零执行行 → None → 易。"""
    c, tid = _conn_with_cases(tmp_path, 40, n_results=10)
    r = lr.gate2(c, tid, {"coverage_line": 1.0})
    assert r["decision"] == "easy"
    assert r["signals"]["n_cases"] == 10 and r["signals"]["n_cases_defined"] == 40
    c2, tid2 = _conn_with_cases(tmp_path / "b", 10, n_results=30)
    assert lr.gate2(c2, tid2, {"coverage_line": 1.0})["decision"] == "hard"
    c3, tid3 = _conn_with_cases(tmp_path / "c", 40, n_results=0)
    r3 = lr.gate2(c3, tid3, {"coverage_line": 1.0})
    assert r3["decision"] == "easy" and r3["signals"]["n_cases"] is None
    assert "n_cases 不可得" in r3["reason"]


def test_gate2_显式coverage_line优先于state键(tmp_path):
    c, tid = _conn_with_cases(tmp_path, 30)
    # evaluate 首轮 state 无 coverage_line 键：显式传入的 0.99 必须生效（修复前恒 None→易）
    r = lr.gate2(c, tid, {}, coverage_line=0.99)
    assert r["decision"] == "hard" and r["signals"]["覆盖率"] == 0.99
    # 显式传入 None（解析失败）→ 不拿 state 旧值顶替
    assert lr.gate2(c, tid, {"coverage_line": 0.99}, coverage_line=None)["signals"]["覆盖率"] == 0.99
    assert lr.gate2(c, tid, {})["decision"] == "easy"


def test_gate2_阈值None_闸关恒易(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE2", None)
    c, tid = _conn_with_cases(tmp_path, 40)
    r = lr.gate2(c, tid, {"coverage_line": 1.0})
    assert r["decision"] == "easy" and r["thresholds"] is None


def test_gate2_端点缺口计入信号(tmp_path):
    c, tid = _conn_with_cases(tmp_path, 5)
    r = lr.gate2(c, tid, {"coverage_line": 0.5, "index_endpoint_gaps": ["GET /a", "POST /b"]})
    assert r["signals"]["端点缺口"] == 2 and r["signals"]["dispute 占比"] is None


def test_模块不再有第二个路由真源():
    """A5 修复轮：route_after_gate2 为死代码且不查 DIAG_MAX_ROUNDS，已删；路由唯一真源=builder。"""
    assert not hasattr(lr, "route_after_gate2")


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
    monkeypatch.setattr(config, "HYP_GATE_ENABLED", False)   # 拍板 A 后默认开：本测关态须双关（闸控也写 route）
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


# ---------------- 阶段 3·件① 假设单闸控（MTA_HYP_GATE 默认关；设计方案-阶段3 §2） ----------------

def test_hyp_gate_clean_歧义_模糊词(monkeypatch):
    """泛需求（模糊词 3≥1）→ ambiguous：假设单保留（宁歧义不干净）。"""
    r = lr.hyp_gate_clean({"requirement": GENERIC_39,
                           "index_hit": {"kind": "endpoints", "endpoints_n": 7}})
    assert r["decision"] == "ambiguous" and "模糊词 3≥1" in r["reason"]
    assert r["signals"]["S3"]["vague_words"] == 3


def test_hyp_gate_clean_干净_契约需求加索引命中():
    """契约需求（零模糊词、状态码密度>0）∧ 索引命中 → clean：三信号全假。"""
    r = lr.hyp_gate_clean({"requirement": CONTRACT,
                           "index_hit": {"kind": "endpoints", "endpoints_n": 7}})
    assert r["decision"] == "clean" and r["reason"].startswith("零歧义信号")
    assert r["signals"]["S2"]["kind"] == "endpoints" and r["signals"]["S2"]["endpoints_n"] == 7


def test_hyp_gate_clean_歧义_零数字零状态码():
    """无模糊词但零数字∧零状态码（need_number=True）→ 歧义（摸不到可判定的数值预期）。"""
    req = "POST /api/x 创建订单：字段校验与错误处理全盖。"   # 无模糊词、零数字、零状态码
    assert lr.specificity(req)["vague_words"] == 0
    assert lr.specificity(req)["numbers_per_clause"] == 0
    r = lr.hyp_gate_clean({"requirement": req,
                           "index_hit": {"kind": "module", "endpoints_n": None}})
    assert r["decision"] == "ambiguous" and "零数字" in r["reason"]


def test_hyp_gate_clean_index_hit无键_按歧义(monkeypatch):
    """依赖声明（设计卡复审补）：index_hit 仅 LOOP_ROUTER 开时由 analyze 写入——
    无该键（件①单独开）→ 按歧义处理=安全默认，不会误判干净。"""
    r = lr.hyp_gate_clean({"requirement": CONTRACT})   # 无 index_hit 键
    assert r["decision"] == "ambiguous" and "index_hit 无键" in r["reason"]
    assert r["signals"]["S2"]["index_hit_present"] is False


def test_hyp_gate_clean_阈值None退化用默认(monkeypatch):
    """阈值 None/空 dict → 退化用默认 {vague_gte:1, need_number:True}
    （与路由阈值的 None=恒难语义不同，闸控不做死闸）。"""
    monkeypatch.setattr(config, "LOOP_ROUTER_HYP_GATE", None)
    r = lr.hyp_gate_clean({"requirement": GENERIC_39})
    assert r["decision"] == "ambiguous" and r["thresholds"] == {"vague_gte": 1, "need_number": True}


def test_hyp_gate_clean_阈值可调(monkeypatch):
    """vague_gte=2：模糊词 1 的需求不再因模糊词歧义（若无其它信号→clean）。"""
    monkeypatch.setattr(config, "LOOP_ROUTER_HYP_GATE", {"vague_gte": 2, "need_number": True})
    req = "对下单功能写主要测试"   # 模糊词 1（"主要"）、零数字
    assert lr.specificity(req)["vague_words"] == 1
    st = {"requirement": req, "index_hit": {"kind": "module", "endpoints_n": 3}}
    assert lr.hyp_gate_clean(st)["decision"] == "ambiguous"     # 默认 gte=1
    monkeypatch.setattr(config, "LOOP_ROUTER_HYP_GATE", {"vague_gte": 2, "need_number": False})
    r2 = lr.hyp_gate_clean(st)
    assert r2["decision"] == "clean"                          # gte=2∧need_number 关
    assert r2["thresholds"] == {"vague_gte": 2, "need_number": False}


def test_strategy_hyp_gate开_判干净_hyp_sheetFalse_留痕(tmp_path, monkeypatch):
    """接线：HYP_GATE 开∧判干净 → run_tool_loop 收到 hyp_sheet=False、route 落账本、
    out[agent_route][hyp_gate] 进 out（366 教训）、_msg 留痕。"""
    from test_agent.graph import agent_nodes
    monkeypatch.setattr(config, "AGENT_LOOP_ENABLED", True)
    monkeypatch.setattr(config, "HYP_GATE_ENABLED", True)
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", False)
    calls = []

    def fake_loop(deps, ctx, **k):
        calls.append(k)
        return {"payload": {"strategy": {"priorities": [{"id": "p1"}]}}, "steps": 2,
                "stop": "goal_met", "evidence": [], "used": {}, "prompt_version": "v3-nohyp"}
    monkeypatch.setattr(agent_nodes, "run_tool_loop", fake_loop)
    nodes = agent_nodes.make_agent_nodes(_agent_deps(tmp_path, monkeypatch))
    st = _state(tmp_path)
    st["requirement"] = CONTRACT                              # 判干净
    out = nodes["strategy"](st)
    assert len(calls) == 1 and calls[0].get("hyp_sheet") is False
    assert out["agent_route"]["hyp_gate"]["decision"] == "clean"
    assert out["agent_route"]["final"] == "loop"
    assert out["agent_prompt_version"] == "v3-nohyp"


def test_strategy_hyp_gate开_判歧义_不传hyp_sheet(tmp_path, monkeypatch):
    """判歧义 → 维持现调用形态（无 hyp_sheet 参数），假设单保留；hyp_gate 读数仍进 out。"""
    from test_agent.graph import agent_nodes
    monkeypatch.setattr(config, "AGENT_LOOP_ENABLED", True)
    monkeypatch.setattr(config, "HYP_GATE_ENABLED", True)
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", False)
    calls = []

    def fake_loop(deps, ctx, **k):
        calls.append(k)
        return {"payload": {"strategy": {"hypotheses": [{"id": "H1", "target": "a.py::f"}]}},
                "steps": 1, "stop": "goal_met", "evidence": [], "used": {}, "prompt_version": "v4"}
    monkeypatch.setattr(agent_nodes, "run_tool_loop", fake_loop)
    nodes = agent_nodes.make_agent_nodes(_agent_deps(tmp_path, monkeypatch))
    out = nodes["strategy"](_state(tmp_path))                 # GENERIC_39 → 歧义
    assert "hyp_sheet" not in calls[0]
    assert out["agent_route"]["hyp_gate"]["decision"] == "ambiguous"


def test_strategy_hyp_gate关_零引用_不调hyp_gate_clean(tmp_path, monkeypatch):
    """关态承诺：HYP_GATE 关 → hyp_gate_clean 零引用、调用无 hyp_sheet、无 agent_route 键。"""
    from test_agent.graph import agent_nodes
    monkeypatch.setattr(config, "AGENT_LOOP_ENABLED", True)
    monkeypatch.setattr(config, "HYP_GATE_ENABLED", False)
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", False)
    monkeypatch.setattr(lr, "hyp_gate_clean",
                        lambda s: pytest.fail("HYP_GATE 关时不得调 hyp_gate_clean"))
    calls = []

    def fake_loop(deps, ctx, **k):
        calls.append(k)
        return {"payload": {"strategy": {}}, "steps": 1, "stop": "goal_met",
                "evidence": [], "used": {}, "prompt_version": "v3"}
    monkeypatch.setattr(agent_nodes, "run_tool_loop", fake_loop)
    nodes = agent_nodes.make_agent_nodes(_agent_deps(tmp_path, monkeypatch))
    out = nodes["strategy"](_state(tmp_path))
    assert "hyp_sheet" not in calls[0] and "agent_route" not in out


def test_strategy_hyp_gate开_路由开判难_route含三键(tmp_path, monkeypatch):
    """LOOP_ROUTER 开∧判难∧HYP_GATE 开：route={gate1, final, hyp_gate} 三键齐全
    （gate1 后写的 route_json 被 hyp_gate 覆盖更新，账本终值含三键）。"""
    from test_agent.graph import agent_nodes
    from test_agent.skills import run_ledger
    monkeypatch.setattr(config, "AGENT_LOOP_ENABLED", True)
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", True)
    monkeypatch.setattr(config, "HYP_GATE_ENABLED", True)
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE1", None)     # 恒难
    written = []
    monkeypatch.setattr(run_ledger, "set_route",
                        lambda conn, rid, route: written.append(route))
    monkeypatch.setattr(run_ledger, "set_prompt_version", lambda *a, **k: None)
    monkeypatch.setattr(agent_nodes, "run_tool_loop",
                        lambda deps, ctx, **k: {"payload": {"strategy": {}}, "steps": 1,
                                                "stop": "goal_met", "evidence": [],
                                                "used": {}, "prompt_version": "v3-nohyp"})
    nodes = agent_nodes.make_agent_nodes(_agent_deps(tmp_path, monkeypatch))
    st = _state(tmp_path)
    st["run_id"] = 1                                          # 账本开（无 run_id 则 route 不落账本）
    out = nodes["strategy"](st)                                # GENERIC_39 → 判难+歧义
    assert out["agent_route"]["final"] == "loop"
    assert out["agent_route"]["gate1"]["decision"] == "hard"
    assert out["agent_route"]["hyp_gate"]["decision"] == "ambiguous"
    assert written and written[-1].get("hyp_gate", {}).get("decision") == "ambiguous"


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


# ---------------- 真实 evaluate 节点驱动（A5 修复轮：闸 2 死闸回归锁） ----------------
from test_agent.graph.nodes import GraphDeps, make_nodes   # noqa: E402


def _eval_env(tmp_path, monkeypatch, n_results):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    c, tid = _conn_with_cases(tmp_path, n_results, n_results=n_results)
    ses = c.execute("INSERT INTO agent_sessions(task_id) VALUES (?)", (tid,)).lastrowid
    c.commit()
    return c, tid, ses


def _eval_state(tid, ses, tmp_path, stdout):
    # 首轮全过但覆盖率 99% < 目标 100% → verdict=repair_gen（补测）——闸 2 的真实触发场景
    return {"task_id": tid, "session_id": ses, "primary_language": "python", "container_name": "c",
            "coverage_target": 1.0,
            "last_exit": 0, "last_stdout": stdout, "last_stderr": "", "round_no": 1,
            "fingerprints": [], "workspace": str(tmp_path)}


HARD_STDOUT = "30 passed in 1.00s\nName                       Stmts   Miss  Cover\nTOTAL                       30      0   99%\n"
EASY_STDOUT = "10 passed in 1.00s\nName                       Stmts   Miss  Cover\nTOTAL                       10      0   99%\n"


def test_evaluate_路由开_闸2拿到本轮覆盖率_升级escalated_路由diagnose(tmp_path, monkeypatch):
    """修复前：evaluate 首轮读 state["coverage_line"] 恒 None → gate2 恒判易 → diagnose 不可达。
    本例驱动真实 evaluate 节点（非桩）：覆盖率只在 stdout 里（state 无该键），闸 2 必须拿到
    0.99 并判难，final=escalated，_after_evaluate_agent 读到 diagnose。"""
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", True)
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE2",
                        {"coverage_line_gt": 0.985, "n_cases_gt": 26.5, "directional": True})
    c, tid, ses = _eval_env(tmp_path, monkeypatch, 30)
    seen = []
    real_gate2 = lr.gate2

    def spy(conn, t, state, coverage_line=None):
        seen.append((coverage_line, state.get("coverage_line")))
        return real_gate2(conn, t, state, coverage_line=coverage_line)
    monkeypatch.setattr(lr, "gate2", spy)
    nodes = make_nodes(GraphDeps(conn=c, runner=None, registry=None, skills={}))
    st = _eval_state(tid, ses, tmp_path, HARD_STDOUT)
    assert "coverage_line" not in st                      # 首轮 state 确无该键（复现死闸前提）
    out = nodes["evaluate"](st)
    assert seen == [(0.99, None)], seen                   # 显式传入本轮解析值；state 键仍 None
    g2 = out["agent_route"]["gate2"]
    assert g2["decision"] == "hard" and g2["signals"]["覆盖率"] == 0.99
    assert g2["signals"]["n_cases"] == 30
    assert out["agent_route"]["final"] == "escalated"
    assert out["verdict"] == "repair_gen"                # 闸不改判决
    assert builder._after_evaluate_agent({**st, **out}) == "diagnose"
    # 路由真源处：超轮次预算仍留给补测
    assert builder._after_evaluate_agent({**st, **out, "round_no": config.AGENT_LOOP_DIAG_MAX_ROUNDS + 1}) \
        == "generate"


def test_evaluate_路由开_首轮执行行数不足_闸2判易_路由generate(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", True)
    monkeypatch.setattr(config, "LOOP_ROUTER_GATE2",
                        {"coverage_line_gt": 0.985, "n_cases_gt": 26.5, "directional": True})
    c, tid, ses = _eval_env(tmp_path, monkeypatch, 10)
    nodes = make_nodes(GraphDeps(conn=c, runner=None, registry=None, skills={}))
    st = _eval_state(tid, ses, tmp_path, EASY_STDOUT)
    out = nodes["evaluate"](st)
    assert out["verdict"] == "repair_gen"
    assert out["agent_route"]["gate2"]["decision"] == "easy"
    assert out["agent_route"]["final"] == "loop"      # 无 gate1 时缺省 loop（不是 escalated）
    assert builder._after_evaluate_agent({**st, **out}) == "generate"


def test_evaluate_路由关_返回值无route键_不调gate2(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", False)
    c, tid, ses = _eval_env(tmp_path, monkeypatch, 30)
    monkeypatch.setattr(lr, "gate2", lambda *a, **k: pytest.fail("路由关时不得调 gate2"))
    nodes = make_nodes(GraphDeps(conn=c, runner=None, registry=None, skills={}))
    st = _eval_state(tid, ses, tmp_path, HARD_STDOUT)
    out = nodes["evaluate"](st)
    assert "agent_route" not in out and "agent_route" not in st
    assert out["coverage_line"] == 0.99                 # 节点本身照常返回覆盖率
    assert builder._after_evaluate_agent({**st, **out}) == "diagnose"   # 关态原逻辑：首轮 repair_gen→diagnose


# ---------------- 真实 analyze 节点驱动（A5 修复轮：index_hit 旗标门锁） ----------------
REQ_ORDER = "测试 order 模块的边界"


def _analyze_env(tmp_path, monkeypatch):
    """真 analyze 节点所需最小环境：tmp 库 + user→order 两模块工作区（需求命中 order）。
    索引文件落 config.DATA_DIR/index（_index_dir 调用时读），故 DATA_DIR 必须指向 tmp。"""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    c, tid = _conn_with_cases(tmp_path, 0)
    ses = c.execute("INSERT INTO agent_sessions(task_id) VALUES (?)", (tid,)).lastrowid
    c.commit()
    ws = tmp_path / "ws"
    (ws / "user").mkdir(parents=True)
    (ws / "order").mkdir(parents=True)
    (ws / "user" / "service.py").write_text(
        "from order.repo import create_order\n\n\ndef place(u):\n    return create_order(u)\n", encoding="utf-8")
    (ws / "order" / "repo.py").write_text(
        "def create_order(i):\n    return {'id': 1}\n", encoding="utf-8")
    return c, tid, ses, ws


def _analyze_nodes(c):
    return make_nodes(GraphDeps(conn=c, runner=None, registry=None, skills={}))


def test_analyze_路由关_state与out都无index_hit键_索引路由照常(tmp_path, monkeypatch):
    """50e46dd 旗标门：LOOP_ROUTER_ENABLED=False 时 analyze 不得写 state["index_hit"]、
    返回值也不得多出 index_hit（关态逐字节不变）；索引闭包本身不受旗标影响，证明走到了命中分支。"""
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", False)
    c, tid, ses, ws = _analyze_env(tmp_path, monkeypatch)
    st = {"task_id": tid, "session_id": ses, "workspace": str(ws), "requirement": REQ_ORDER}
    out = _analyze_nodes(c)["analyze"](st)
    assert "index_hit" not in out, out.get("index_hit")
    assert "index_hit" not in st, st.get("index_hit")
    assert out["index_closure"] and out["index_closure"][0] == "order"   # 命中成立
    assert st["index_closure"] == out["index_closure"]                  # 原有键照旧


def test_analyze_路由开_index_hit进state与out_四字段齐全(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOOP_ROUTER_ENABLED", True)
    c, tid, ses, ws = _analyze_env(tmp_path, monkeypatch)
    analyze = _analyze_nodes(c)["analyze"]
    st = {"task_id": tid, "session_id": ses, "workspace": str(ws), "requirement": REQ_ORDER}
    out = analyze(st)
    assert st["index_hit"] == {"kind": "module", "module": "order",
                                "confidence": "high", "endpoints_n": None}
    assert out["index_hit"] == st["index_hit"]            # 366 教训：必须同时进 out
    assert set(out["index_hit"]) == {"kind", "module", "confidence", "endpoints_n"}
    # endpoints 命中：endpoints_n 取 hit["count"]（闸 1 S2 信号）
    from test_agent.skills import project_index
    monkeypatch.setattr(project_index, "match_requirement",
                        lambda idx, req: {"kind": "endpoints", "endpoints": ["GET /a", "POST /b", "GET /c"],
                                         "count": 3})
    st2 = {"task_id": tid, "session_id": ses, "workspace": str(ws), "requirement": REQ_ORDER}
    out2 = analyze(st2)
    assert out2["index_hit"] == {"kind": "endpoints", "module": None,
                                  "confidence": None, "endpoints_n": 3}
    assert out2["index_hit"] is st2["index_hit"]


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
