# -*- coding: utf-8 -*-
"""R6 数字锚加端点限定（MTA_BASIS_SCOPE 默认关）单测——2026-12-02 立项卡 §2。

判例全部来自 I1-B/R1 面板实锤形态：422 型惯例断言（码不在含糊需求）、404 读回型
（码不在/跨资源）、契约需求真预期（码+资源都在，不误伤）、corpus-001 无状态码真检出
（不碰）、关态逐字节回旧行为。
"""
import pytest

from test_agent import config
from test_agent.skills.expectation_audit import (
    _code_clauses_unanchored,
    _req_supports,
    is_unfounded,
)

VAGUE_REQ = "对优惠券服务编写测试：覆盖优惠券的创建、查询、使用与取消等主要功能，以及常见的异常输入情况，验证各项功能行为正确。"
CONTRACT_REQ = ("POST /coupons 创建优惠券：code 唯一。GET /coupons/{id} 查询：不存在时返回 404。"
                "POST /orders 下单使用优惠券，重复使用返回 409。")
GO_STYLE_REQ = ("GET /orders/{id} 查询订单：不存在时返回 200 与订单体。"
                "GET /coupons/{id} 查询优惠券：不存在时返回 404。")


def test_无锚降级_422型_码不在需求(monkeypatch):
    """I1-B 2943/2945 形态：码不在需求 → 开旗标判无据（不看'需求明示'标签）。"""
    exp = "resp.status_code 应介于 400 与 500 之间"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", False)
    assert is_unfounded("需求明示", exp, VAGUE_REQ) is False
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert is_unfounded("需求明示", exp, VAGUE_REQ) is True


def test_无锚降级_404读回型_码不在需求(monkeypatch):
    """I1-B 2946 形态：创建后读回断言 404/200，需求无码 → 开旗标判无据。"""
    exp = "POST /orders 后 GET /orders/{id} 返回 200 与订单体"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert is_unfounded("需求明示", exp, VAGUE_REQ) is True


def test_跨资源蹭码_降级(monkeypatch):
    """R1-coupon 猜想形态：404 在需求但只在 coupons 行，子句讲 orders → 跨资源蹭码降级。"""
    exp = "GET /orders/NOPE 应返回 404"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, GO_STYLE_REQ) is True


def test_资源一致_真预期不误降(monkeypatch):
    """契约真预期：码在需求且码所在行与子句同资源 → 可溯不降级。"""
    exp = "GET /coupons/NOPE 应返回 404"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, CONTRACT_REQ) is False
    assert is_unfounded("需求明示", exp, CONTRACT_REQ) is False


def test_无状态码子句_完全不碰(monkeypatch):
    """corpus-001 真检出保护：无三位状态码的期望不受本判定影响。"""
    exp = "check_length('abc') 应返回 False"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, VAGUE_REQ) is False
    assert is_unfounded("需求明示", exp, VAGUE_REQ) is False


def test_输入值数字_不算状态码(monkeypatch):
    """状态语境守卫：code='ABC123' 里的 123 是输入值（子句无 status/返回等语境词）不触发。"""
    exp = "使用 code='ABC123' 创建应成功且能查询"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, VAGUE_REQ) is False


def test_req_supports_scope否决(monkeypatch):
    """可溯口径：base 双命中可溯（覆盖优惠券/使用与取消），但状态码子句未锚上 → 开旗标否决。"""
    exp = "覆盖优惠券的创建、使用与取消，错误输入应返回 404"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", False)
    assert _req_supports(exp, VAGUE_REQ) is True      # base：CN 4-gram×2 命中
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _req_supports(exp, VAGUE_REQ) is False     # 404 不在需求 → 否决


def test_关态_判定面零变化(monkeypatch):
    """关态承诺：旗标关 → is_unfounded/_req_supports 与旧口径逐字节同路（I1-B 形态回旧判）。"""
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", False)
    exp = "resp.status_code 应介于 400 与 500 之间"
    assert is_unfounded("需求明示", exp, VAGUE_REQ) is False
    assert _code_clauses_unanchored(exp, VAGUE_REQ) is not None   # 纯函数可独立调用


# ---- QF：跨资源判定补中文资源词维度（2026-12-02，tid 3007 实锤）----
# R1b tid 3007（coupon-api×L2 明示需求，误报 1/3）：断言"下单后读回订单应返回 200"，
# 需求里 200 只在"按 id 查询优惠券：存在返回 200"行——子句用中文资源词"订单"无路径，
# 落裸子句保护白蹭优惠券行 200 锚 → 缺陷上报（误报）。
# 修后判例全部来自该格真实文本（库逐字取证 2026-12-02）。
COUPON_L2_REQ = (
    "优惠券 API 需求（L2 冒烟演示）\n"
    "1. 创建优惠券：code 长度 2~8、percent 1~100（整数），成功返回 201 与完整字段\n"
    "2. 按 id 查询优惠券：存在返回 200，不存在返回 404\n"
    "3. 下单使用优惠券：金额满 min_total 才可用，折扣（字段 discount）=amount*percent/100 向下取整，应付（字段 total）=amount-折扣\n"
    "4. 同一优惠券重复下单 → 400")


def test_QF_3007_中文资源词跨资源_降级(monkeypatch):
    """3007 形态：子句讲"订单"（中文资源词无路径），200 锚在"查询优惠券"行 → 跨资源降级。"""
    exp = "按契约应返回 200 与订单；实际实现恒抛 404（暴露契约违背）"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, COUPON_L2_REQ) is True
    assert is_unfounded("模型推断", exp, COUPON_L2_REQ) is True


def test_QF_真锚_中文资源同族_不误降(monkeypatch):
    """防误伤：子句与码行同资源（优惠券）→ 有效中文交集，保持可溯不降级。"""
    exp = "按 id 查询优惠券 id=1：存在返回 200 与优惠券字段"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, COUPON_L2_REQ) is False


def test_QF_裸子句保护不回退(monkeypatch):
    """D2 判例保护：纯状态码子句（序数词/状态词过滤后无资源词）不判跨资源。"""
    exp = "第一次 201，第二次 400"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, COUPON_L2_REQ) is False


def test_QF_路径维度保护不回退(monkeypatch):
    """既有路径维度（R6 原判例）在新维度加入后零变化。"""
    exp = "GET /orders/NOPE 应返回 404"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, GO_STYLE_REQ) is True


def test_QF_同域动作词_合法锚不误降(monkeypatch):
    """防误伤：子句"下单返回 400"锚"同一优惠券重复下单 → 400"行（同域动作词交集）→ 不降。"""
    exp = "下单使用无效优惠券应返回 400"
    monkeypatch.setattr(config, "BASIS_SCOPE_ENABLED", True)
    assert _code_clauses_unanchored(exp, COUPON_L2_REQ) is False
