# -*- coding: utf-8 -*-
"""Q0 预期族锚定（MTA_EXPECT_ANCHOR 默认关）单测——任务卡-Q0-go场景预期锚定-20261202 §6。

判例全部来自 R1b go 争议格实锤形态（tid 2998，2026-12-02 库取证）：
泛需求明示"非法输入与错误处理"→ 子句引用 4xx 码视为族级已锚上；
2xx 正路族本卡不启用（惯例正路断言误报回潮通道，§3 风险决策）；
coupon 明示需求（无错误处理短语）零变化；旗标关=旧行为逐字节。
"""
import pytest

from test_agent import config
from test_agent.skills.expectation_audit import _code_clauses_unanchored, is_unfounded

GO_VAGUE_REQ = "测试项目的核心功能：正常输入、边界值、非法输入与错误处理，覆盖主要接口/函数。"
COUPON_L2_REQ = (
    "优惠券 API 需求（L2 冒烟演示）\n"
    "1. 创建优惠券：code 长度 2~8、percent 1~100（整数），成功返回 201 与完整字段\n"
    "2. 按 id 查询优惠券：存在返回 200，不存在返回 404\n"
    "3. 下单使用优惠券：金额满 min_total 才可用，折扣（字段 discount）=amount*percent/100 向下取整\n"
    "4. 同一优惠券重复下单 → 400")


def test_泛需求_空title应400_族锚定(monkeypatch):
    """2998 实锤形态：泛需求明示错误处理 → 400 族级有据，不判未锚。"""
    exp = "HTTP 400（空 title 属非法取值），body 含 error"
    monkeypatch.setattr(config, "EXPECT_ANCHOR_ENABLED", False)
    assert _code_clauses_unanchored(exp, GO_VAGUE_REQ) is True      # 旧行为：码不在原文
    monkeypatch.setattr(config, "EXPECT_ANCHOR_ENABLED", True)
    assert _code_clauses_unanchored(exp, GO_VAGUE_REQ) is False     # 族锚定放行


def test_泛需求_422惯例_族锚定(monkeypatch):
    """非法输入 → 422 拒绝族：泛需求明示错误处理时放行。"""
    exp = "非法输入应返回 422（校验失败）"
    monkeypatch.setattr(config, "EXPECT_ANCHOR_ENABLED", True)
    assert _code_clauses_unanchored(exp, GO_VAGUE_REQ) is False


def test_泛需求_2xx正路_不启用(monkeypatch):
    """§3 风险决策：2xx 正路族不启用——正路惯例断言仍判未锚（防误报回潮通道）。"""
    exp = "创建成功应返回 200 与完整字段"
    monkeypatch.setattr(config, "EXPECT_ANCHOR_ENABLED", True)
    assert _code_clauses_unanchored(exp, GO_VAGUE_REQ) is True


def test_coupon明示需求_422_不变(monkeypatch):
    """coupon L2 明示需求无错误处理短语族 → 机制不触发，R6 判定原样。"""
    exp = "错误输入应返回 422（校验失败）"
    monkeypatch.setattr(config, "EXPECT_ANCHOR_ENABLED", True)
    assert _code_clauses_unanchored(exp, COUPON_L2_REQ) is True


def test_3007跨资源形态_QF不回退(monkeypatch):
    """跨资源否决不豁免：coupon 需求 200 蹭优惠券行 → 族锚定开着也照判未锚。"""
    exp = "按契约应返回 200 与订单；实际实现恒抛 404（暴露契约违背）"
    monkeypatch.setattr(config, "EXPECT_ANCHOR_ENABLED", True)
    assert _code_clauses_unanchored(exp, COUPON_L2_REQ) is True


def test_无状态码期望_不碰(monkeypatch):
    """corpus-001 真检出保护：无三位码期望不经本判定。"""
    exp = "check_length('abc') 应返回 False"
    monkeypatch.setattr(config, "EXPECT_ANCHOR_ENABLED", True)
    assert _code_clauses_unanchored(exp, GO_VAGUE_REQ) is False


def test_旗标关_旧行为逐字节(monkeypatch):
    monkeypatch.setattr(config, "EXPECT_ANCHOR_ENABLED", False)
    exp = "HTTP 400（空 title 属非法取值），body 含 error"
    assert _code_clauses_unanchored(exp, GO_VAGUE_REQ) is True
    assert is_unfounded("惯例", exp, GO_VAGUE_REQ) is True
