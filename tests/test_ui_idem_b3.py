# -*- coding: utf-8 -*-
"""B3 幂等路线增强（MTA_UI_IDEM_B3 默认关）单测——必测清单卡 §三包B·B3。

增强三点：①连点 N 次（click_count 参数化）②dblclick vs 两次独立 click 对照
（有的实现只防 dblclick 不防快速两次 click，或反之——对照区分防护形态）
③串 db_assert 查后端记录（服务型页面 sqlite 家族，A1 db_combo 基建复用；
静态页 file:// 无后端如实不注入）。
"""
from pathlib import Path

from test_agent.skills.ui_idempotency import (
    extract_idem_candidates, render_idem_script)

CASES = [{"name": "test_交互幂等_index_submitBtn", "page": "index.html",
          "selector": {"spec": ["id", "submitBtn"], "label": "提交订单"},
          "count_selector": "orderBody", "count_kind": "rows"}]


def test_旗标默认关():
    from test_agent import config
    assert config.UI_IDEM_B3_ENABLED is False


def test_v1脚本_无对照形态_逐字节保留():
    code = render_idem_script(CASES, "file:///work", "/tmp/e", "/tmp/j.xml")
    assert '"double"' in code and "dblclick" in code
    assert "two_separate" not in code
    assert "_db_" not in code


def test_v2脚本_两形态对照():
    code = render_idem_script(CASES, "file:///work", "/tmp/e", "/tmp/j.xml",
                              variant="v2")
    assert "two_separate" in code
    # 对照语义：dblclick 后计数不变 且 两次独立 click 后计数不变，两条断言都要有
    assert code.count("重复提交缺陷") >= 3          # 双击/独立两次/N 连击三条
    assert "click_count" in code                    # N 连击保留


def test_v2_静态页不注入db():
    code = render_idem_script(CASES, "file:///work", "/tmp/e", "/tmp/j.xml",
                              variant="v2",
                              db_info={"db_file": "shop.db", "table": "orders"})
    assert "_db_" not in code                       # file:// 无后端，如实不注入


def test_v2_服务型注入db核对段():
    code = render_idem_script(CASES, "http://127.0.0.1:8080", "/tmp/e", "/tmp/j.xml",
                              variant="v2",
                              db_info={"db_file": "shop.db", "table": "orders"})
    assert "SELECT COUNT(*) FROM orders" in code
    assert "_db_count(" in code
    assert "_c0 + 1" in code                        # 后端只 +1 条（幂等基线）


def test_候选提取_缺陷标本页():
    cases = extract_idem_candidates(Path(__file__).resolve().parent.parent
                                    / "data" / "demo" / "ui-idem-defect")
    assert cases, "缺陷标本页应产出候选"
    assert any(c["selector"]["spec"][1] == "submitBtn" for c in cases)
