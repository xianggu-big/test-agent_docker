# -*- coding: utf-8 -*-
"""假设单最小件锁（2026-11-29 提案 §14，0'' 平台集成成立后开工）。

产物契约（§14.1）：策略 agent 收尾由 priorities 改 hypotheses（四元组缺一不可：
id/target/input_construction/expected/basis），机器闸=无具体靶点符号即泛指打回；
basis=惯例 的假设不进缺陷判定（只进争议区，阶段 2 lane）。
旗标 MTA_HYPOTHESIS 默认关=全部行为逐字节不变（提示词 v3、闸只认 priorities）。
"""
import json

from test_agent import config
from test_agent.skills.prompt_library import (AGENT_STRATEGY_FINISH_EXAMPLE,
                                              _agent_strategy_section,
                                              build_agent_decide_system,
                                              build_user_prompt)
from test_agent.skills.tool_loop import _strategy_is_generic


# ---------- 旗标 ----------

def test_旗标默认开_拍板A():
    """2026-12-02 拍板 A（cx1 验收配置默认化）：假设单默认开，边界=闸控+惯例豁免。"""
    assert config.HYPOTHESIS_SHEET_ENABLED is True


# ---------- 机器闸：假设单形态的泛指判定 ----------

def test_具体靶点_非泛指():
    strat = {"hypotheses": [
        {"id": "H1", "target": "booking.py::validate_duration",
         "input_construction": "时长 4 与 5", "expected": "4→201；5→400",
         "basis": "需求明示"}]}
    assert _strategy_is_generic(strat) is False


def test_无靶点_泛指打回():
    strat = {"hypotheses": [
        {"id": "H1", "target": "",
         "input_construction": "x", "expected": "y", "basis": "需求明示"}]}
    assert _strategy_is_generic(strat) is True, "§14.1：无靶点符号=泛指打回"


def test_泛指靶点_打回():
    strat = {"hypotheses": [
        {"id": "H1", "target": "核心功能",
         "input_construction": "x", "expected": "y", "basis": "惯例"}]}
    assert _strategy_is_generic(strat) is True


def test_多条假设_任一无靶点即打回():
    strat = {"hypotheses": [
        {"id": "H1", "target": "app.py::create_coupon", "input_construction": "x",
         "expected": "y", "basis": "需求明示"},
        {"id": "H2", "target": "整体质量", "input_construction": "x",
         "expected": "y", "basis": "惯例"}]}
    assert _strategy_is_generic(strat) is True, "四元组缺一不可"


def test_结构非dict_打回():
    assert _strategy_is_generic({"hypotheses": ["not-a-dict"]}) is True


def test_priorities_形态行为不变():
    generic = {"priorities": [{"order": 1, "capability_id": "c",
                               "why": "补齐测试", "args_hint": {}}]}
    assert _strategy_is_generic(generic) is True
    concrete = {"priorities": [{"order": 1, "capability_id": "c",
                                "why": "clamp 第 9 行 x==hi 边界",
                                "args_hint": {}}]}
    assert _strategy_is_generic(concrete) is False
    assert _strategy_is_generic({"hypotheses": []}) is True      # 空假设=泛指
    assert _strategy_is_generic(None) is True


# ---------- 提示词 v4（旗标开才生效） ----------

def test_关_提示词保持v3(monkeypatch):
    """旗标关 → v3 优先项形态（拍板 A 后默认开，关态由显式 setattr 覆盖）。"""
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", False)
    s = build_agent_decide_system("strategy")
    assert "priorities" in s and "hypotheses" not in s


def test_开_提示词升v4示例合法json(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    s = build_agent_decide_system("strategy")
    assert "hypotheses" in s and "假设单形态" in s
    from test_agent.skills.prompt_library import AGENT_STRATEGY_FINISH_EXAMPLE_V4
    idx = AGENT_STRATEGY_FINISH_EXAMPLE_V4.index('{"action": "finish"')
    strat = json.loads(AGENT_STRATEGY_FINISH_EXAMPLE_V4[idx:])["strategy"]
    h = strat["hypotheses"][0]
    for k in ("id", "target", "input_construction", "expected", "basis"):
        assert h.get(k), f"四元组字段 {k} 缺失"
    assert "booking.py::validate_duration" in h["target"]


def test_开_诊断模式不受影响(monkeypatch):
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    s = build_agent_decide_system("diagnose")
    assert "hypotheses" not in s and "diagnosis" in s


# ---------- 生成提示词注入（共用 _agent_strategy_section 两路径） ----------

def test_关_策略段保持priorities形态():
    strat = {"priorities": [{"order": 1, "capability_id": "c", "why": "w",
                             "args_hint": {"targets": ["src/calc.js"]}}],
             "fallback": ""}
    sec = _agent_strategy_section(strat)
    assert "src/calc.js" in sec and "假设单" not in sec


def test_开_假设单段含四元组(monkeypatch):
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    strat = {"hypotheses": [
        {"id": "H1", "target": "booking.py::validate_duration",
         "input_construction": "时长 4/5", "expected": "4→201；5→400",
         "basis": "需求明示"}], "fallback": "人工审查"}
    sec = _agent_strategy_section(strat)
    assert "假设单" in sec and "booking.py::validate_duration" in sec
    assert "需求明示" in sec and "人工审查" in sec


def test_开_无假设仍走priorities(monkeypatch):
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    strat = {"priorities": [{"order": 1, "capability_id": "c", "why": "w",
                             "args_hint": {"targets": ["src/calc.js"]}}]}
    sec = _agent_strategy_section(strat)
    assert "src/calc.js" in sec and "假设单" not in sec


def test_开_build_user_prompt注入假设单段(monkeypatch):
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    strat = {"hypotheses": [
        {"id": "H1", "target": "booking.py::validate_duration",
         "input_construction": "时长 4/5", "expected": "4→201；5→400",
         "basis": "需求明示"}]}
    p = build_user_prompt([("booking.py", "def f():\n    pass\n")], "测核心功能",
                          agent_strategy=strat)
    assert "假设单" in p and "validate_duration" in p
    # 关=不注入（基线保护）
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", False)
    p2 = build_user_prompt([("booking.py", "def f():\n    pass\n")], "测核心功能",
                           agent_strategy=strat)
    assert "假设单" not in p2


# ---------- 目标提取（gen_tests 下游） ----------

def test_目标提取_假设单形态(monkeypatch):
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    from test_agent.skills.gen_tests import strategy_gen_targets
    strat = {"hypotheses": [
        {"id": "H1", "target": "booking.py::validate_duration"},
        {"id": "H2", "target": "  "},
        {"id": "H3", "target": "app.py::create_coupon"}]}
    assert strategy_gen_targets(strat) == ["booking.py::validate_duration",
                                           "app.py::create_coupon"]
    # 关=假设单形态不取（基线保护：旧行为只认 priorities）
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", False)
    assert strategy_gen_targets(strat) == []


def test_目标提取_priorities形态不变():
    from test_agent.skills.gen_tests import strategy_gen_targets
    strat = {"priorities": [{"args_hint": {"targets": ["src/calc.js"]}}]}
    assert strategy_gen_targets(strat) == ["src/calc.js"]
    assert strategy_gen_targets({}) == []


# ---------- 阶段 3·件①：build_agent_decide_system 加 hyp_sheet 形参（设计方案 §2.2#4） ----------


def test_阶段3_hyp_sheetFalse_旗标开_走v3分支逐字(monkeypatch):
    """闸控格：旗标开（v4 族）但闸控判干净 → hyp_sheet=False 走 v3 键/示例分支，
    输出与旗标关基线逐字相同（v3 优先项形态）——False 分支原样复用既有代码。"""
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", False)
    s_v3_baseline = build_agent_decide_system("strategy")          # 旗标关基线（拍板 A 后显式关）
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    s_forced = build_agent_decide_system("strategy", hyp_sheet=False)
    assert s_forced == s_v3_baseline
    assert "hypotheses" not in s_forced and "priorities" in s_forced


def test_阶段3_hyp_sheetNone_旗标开_仍走v4(monkeypatch):
    """默认 None → 沿用 config 判定（关态等价承诺）：旗标开时与不传参逐字相同。"""
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    assert build_agent_decide_system("strategy", hyp_sheet=None) == \
        build_agent_decide_system("strategy")
    assert "hypotheses" in build_agent_decide_system("strategy", hyp_sheet=None)


def test_阶段3_hyp_sheetTrue_旗标关_强制v4(monkeypatch):
    """对称语义：hyp_sheet=True 旗标关时强制假设单形态（闸控格不会用到，锁语义防漂；
    拍板 A 后默认开，旗标关由显式 setattr 覆盖）。"""
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", False)
    s = build_agent_decide_system("strategy", hyp_sheet=True)
    assert "hypotheses" in s and "假设单形态" in s


def test_阶段3_诊断模式不受hyp_sheet影响(monkeypatch):
    """diagnose 无形态切换：hyp_sheet 任意值都走诊断分支。"""
    assert build_agent_decide_system("diagnose", hyp_sheet=False) == \
        build_agent_decide_system("diagnose")
    monkeypatch.setattr(config, "HYPOTHESIS_SHEET_ENABLED", True)
    assert "hypotheses" not in build_agent_decide_system("diagnose", hyp_sheet=None)
