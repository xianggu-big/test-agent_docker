# -*- coding: utf-8 -*-
"""A1 契约+db_assert 组合断言（MTA_DB_COMBO 默认开 默认关）单测——必测清单卡 §三包A·A1。

判据：写操作用例（POST happy/negative）自动注入 db 组合断言；表名/DB 路径源码静态
提取失败 → 不注入（fail-open）；旗标关/参数 None → render_contract_module 逐字节
不变；fixture=db-combo-api 靶场（app.py 的 _DB="shop.db" 变量转发形态）。
"""
from pathlib import Path

from test_agent import config
from test_agent.skills import contract_gen as cg
from test_agent.skills.db_combo import probe, table_for

REPO = Path(__file__).resolve().parent.parent / "data" / "demo" / "db-combo-api"

ENDPOINTS = [
    {"method": "POST", "path": "/orders", "operation_id": "create_order",
     "params": [],
     "request_schema": {"type": "object", "properties": {
         "item": {"type": "string"}, "amount": {"type": "integer"}},
         "required": ["item", "amount"]},
     "response_schema": None, "source": "openapi", "success_code": 201,
     "documented_codes": []},
    {"method": "GET", "path": "/orders/{oid}", "operation_id": "read_order",
     "params": [{"name": "oid", "in": "path", "required": True, "schema": {"type": "integer"}}],
     "request_schema": None, "response_schema": None, "source": "openapi",
     "success_code": 200, "documented_codes": []},
]


def test_probe_提取变量转发DB路径与表名():
    det = probe(REPO)
    assert det["db_file"] == "shop.db"
    assert "orders" in det["tables"]


def test_table_for_资源词匹配():
    assert table_for("/orders", {"orders"}) == "orders"
    assert table_for("/orders", {"order_items"}) is None      # 匹配不上不注入
    assert table_for("/orders/{oid}", {"orders"}) == "orders"
    assert table_for("/coupons", {"orders"}) is None


def test_旗标关_渲染零变化():
    a = cg.render_contract_module(ENDPOINTS, "http://127.0.0.1:9000")
    b = cg.render_contract_module(ENDPOINTS, "http://127.0.0.1:9000",
                                  db_combo={"db_file": "shop.db", "tables": {"orders"}})
    assert "_db_count" not in a[0] and "db 组合断言" not in a[0]
    assert "_db_count" in b[0] and "db 组合断言[落库]" in b[0]


def test_开注入_happy落库_negative不落库():
    code, cases, happy, skipped = cg.render_contract_module(
        ENDPOINTS, "http://127.0.0.1:9000",
        db_combo={"db_file": "shop.db", "tables": {"orders"}})
    assert "def _db_count_orders()" in code
    assert "_DB_COMBO_CONN = _sqlite3_combo.connect('shop.db', timeout=5)" in code
    happy_case = next(c for c in cases if c["kind"] == "happy")
    neg_case = next(c for c in cases if c["kind"] == "negative")
    assert "db 组合断言[落库]" in code and "db 组合断言[不落库]" in code
    assert happy_case["name"] in code and neg_case["name"] in code
    # happy: 请求前 _c0，断言后 +1；negative: 前后相等
    import re as _re
    m = _re.search(r"def (\w+)\(\):\n    _c0 = _db_count_orders\(\)\n"
                   r".*?assert r\.status_code == 201.*?assert _db_count_orders\(\) == _c0 \+ 1",
                   code, _re.S)
    assert m, "happy 用例注入形态不符"
    m2 = _re.search(r"assert r\.status_code == 422.*?"
                    r"assert _db_count_orders\(\) == _c0\s+# db 组合断言\[不落库\]",
                    code, _re.S)
    assert m2, "negative 用例注入形态不符"


def test_表名不可靠_不注入():
    code, *_ = cg.render_contract_module(
        ENDPOINTS, "http://127.0.0.1:9000",
        db_combo={"db_file": "shop.db", "tables": {"order_items"}})
    assert "_db_count" not in code


def test_无DB文件_不注入():
    code, *_ = cg.render_contract_module(
        ENDPOINTS, "http://127.0.0.1:9000",
        db_combo={"db_file": None, "tables": {"orders"}})
    assert "_db_count" not in code


def test_生成的模块可编译():
    import ast
    code, *_ = cg.render_contract_module(
        ENDPOINTS, "http://127.0.0.1:9000",
        db_combo={"db_file": "shop.db", "tables": {"orders"}})
    ast.parse(code)          # 语法合法（执行性由 Q6 靶场验收批真机验证）


def test_旗标默认开():
    assert config.DB_COMBO_ENABLED is True
