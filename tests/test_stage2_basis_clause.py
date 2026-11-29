# -*- coding: utf-8 -*-
"""阶段 2 依据核查收紧锁（2026-11-30，1''-ext J2-ext 实锤驱动）。

实锤（tid 2897）：expected="create 201、read_coupon 200、order 201；read_order 按契约 200"
——多子句长文本蹭到 create/read_coupon/order/200/201 等 ≥2 个需求关键词，整体判"可溯"，
于是 `源码推导` 依据进 lane=defect；而同族缺陷在 tid 2869（单子句期望）被判 dispute。
定性：需求对齐闸在多子句期望上失灵（阶段 0 H2 同族）。

本卡落地范围（保守，只改设计明确错了的一处）：
① `惯例` 进 UNFOUNDED_BASIS——oracle 三层（提案 §13.2）明写"惯例→只进争议区"，
   旧表漏收，属实现与设计不符；
② `源码推导` **不**一刀切收进无据集：库里实测它会连带埋掉 corpus-001 的真缺陷检出
   （见 ext 判读影响面测量），正确解法是子句级对齐（设计项，另卡），本卡只留证据。
需求明示/文档依据不受影响（向后兼容）。
"""
from test_agent.skills.expectation_audit import UNFOUNDED_BASIS, is_unfounded

COUPON_REQ = ("优惠券 API 需求（L2 冒烟演示）\n"
              "1. 创建优惠券：code 长度 2~8、percent 1~100（整数），成功返回 201 与完整字段\n"
              "2. 按 id 查询优惠券：存在返回 200，不存在返回 404\n"
              "3. 下单使用优惠券：金额满 min_total 才可用，折扣（字段 discount）=amount*percent/100 向下取整\n"
              "4. 同一优惠券重复下单 → 400\n")


def test_惯例归入无据集():
    assert "惯例" in UNFOUNDED_BASIS, "oracle 三层：惯例断言只进争议区"


def test_惯例断言且需求无据_判无据():
    assert is_unfounded("惯例", "read_order 按契约 200", COUPON_REQ) is True


def test_惯例断言但需求可溯_不判无据():
    """依据标签是模型自报、可能保守；需求真能对上时不因标签埋掉。"""
    assert is_unfounded("惯例", "code 长度 2~8、percent 1~100 之外创建应返回 422",
                        COUPON_REQ) is False


def test_需求明示不受影响():
    assert is_unfounded("需求明示", "read_order 按契约 200", COUPON_REQ) is False


def test_文档依据不受影响():
    assert is_unfounded("docstring文档", "read_order 按契约 200", COUPON_REQ) is False


def test_源码推导保持不进无据集():
    """一刀切会把 corpus-001 真缺陷（期望 64→False，标签写成源码推导）埋进争议区。"""
    assert is_unfounded("源码推导", "read_order 按契约 200", COUPON_REQ) is False


def test_空输入不误判():
    assert is_unfounded("", "", COUPON_REQ) is True
    assert is_unfounded("惯例", "", COUPON_REQ) is True
