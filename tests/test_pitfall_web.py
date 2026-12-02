# -*- coding: utf-8 -*-
"""A3 陷阱库 web 组转正（MTA_PITFALL_KB 默认开）单测——必测清单卡 §三包A·A3。

转正依据：消融已证 coupon 误报主因是假设单形态，陷阱条目不背误报锅（必测清单卡
A3 行原文）；按新口径（用户 12-02：误报两向不许）复核 web 组条目——test_hint 必须
黑盒可判定（缓存穿透原 hint 要求"断言不再触发底层"需底层计数器=不可判定，改写为
响应稳定可判定形态；部分失败原子性 hint 与 A1 组合断言联动）。
"""
from test_agent import config
from test_agent.skills.prompt_library import PITFALL_KB as TRAPS, build_pitfall_section, select_pitfalls

WEB_REQ_IDEM = "下单接口：同一订单重复提交应只生效一次"
WEB_REQ_PAGE = "分页列表接口：page/limit 参数"
WEB_REQ_CACHE = "详情查询接口带缓存"


def test_旗标默认开_转正():
    """转正=默认开（原硬编码 False；env MTA_PITFALL_KB=0 可关）。"""
    assert config.PITFALL_KB_ENABLED is True


def test_web组四条目在库():
    patterns = {p["pattern"] for p in TRAPS["web"]}
    assert {"并发幂等", "分页边界", "缓存穿透", "部分失败原子性"} <= patterns


def test_select_并发幂等_需求命中():
    items = select_pitfalls("python", WEB_REQ_IDEM)
    assert any(p["pattern"] == "并发幂等" for p in items)


def test_select_分页边界_需求命中():
    items = select_pitfalls("python", WEB_REQ_PAGE)
    assert any(p["pattern"] == "分页边界" for p in items)


def test_缓存穿透hint_黑盒可判定改写():
    """新口径复核：原 hint"断言第二次不再触发底层"需底层计数器（黑盒不可判定）→
    改写为响应形态断言（不 5xx+两次响应一致）。"""
    hint = next(p["test_hint"] for p in TRAPS["web"] if p["pattern"] == "缓存穿透")
    assert "不再触发底层" not in hint
    assert "5xx" in hint or "一致" in hint


def test_部分失败原子性hint_组合断言联动():
    """新口径复核：原 hint"断言无残留副作用"判定面弱 → 改写与 A1 组合断言联动
    （查库断状态不残留）。"""
    hint = next(p["test_hint"] for p in TRAPS["web"] if p["pattern"] == "部分失败原子性")
    assert "残留副作用" not in hint
    assert "查库" in hint or "组合断言" in hint or "状态" in hint


def test_build_pitfall_section_web命中带实质来源约束():
    text = build_pitfall_section("python", WEB_REQ_IDEM)
    assert "并发幂等" in text
    assert "expected_basis 必须标注实质来源" in text      # 依据约束随段注入
    assert "禁止硬凑" in text
