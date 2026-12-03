# -*- coding: utf-8 -*-
"""A2 并发编排用例生成（MTA_CONCURRENCY_GEN 默认开 默认关）单测——必测清单卡 §三包A·A2。

oracle 语义锁定：无 5xx（普适）/一致性（2xx 数==db 新增行数，普适正确不误报无约束
端点）/唯一与上限（调用方显式声明，不猜库存字段）。B-B5 对象=db-combo-api /flash-sale
（库存 1 秒杀端点，expected_max_success=1 显式声明）。
"""
import ast

from test_agent import config
from test_agent.skills.concurrency_gen import render_concurrency_module

ENDPOINTS = [
    {"method": "POST", "path": "/flash-sale", "request_schema": {"type": "object"},
     "response_schema": None, "success_code": 201, "documented_codes": []},
    {"method": "GET", "path": "/orders/{oid}", "request_schema": None,
     "response_schema": None, "success_code": 200, "documented_codes": []},
]

SPECS = [
    {"route": "POST /flash-sale", "payload": {"buyer": "alice"}, "kind": "stock",
     "expected_max_success": 1, "table": "orders",
     "expected": "库存 1 秒杀：N 并发应恰 1 单成功（B-B5）"},
    {"route": "POST /flash-sale", "payload": {"buyer": "bob"}, "kind": "unique",
     "expected_unique": True, "table": "orders",
     "expected": "同键 N 并发应至多 1 成功（B-B4/B6）"},
    {"route": "GET /orders/{oid}", "payload": {}, "kind": "unique"},   # 非 POST：跳过
]


def test_旗标默认开():
    assert config.CONCURRENCY_GEN_ENABLED is True


def test_渲染_三oracle齐():
    code, cases = render_concurrency_module(
        ENDPOINTS, "http://127.0.0.1:9000",
        db_combo={"db_file": "shop.db", "tables": {"orders"}}, specs=SPECS)
    assert "并发下出现 5xx" in code                      # 无 5xx
    assert "并发响应与落库不一致" in code                 # 一致性
    assert "len(ok) <= 1" in code                        # 唯一
    assert "len(ok) <= 1" in code and "并发超上限" in code  # 上限（max=1 同形态）
    assert "ThreadPoolExecutor" in code
    assert "N = 8" in code
    assert len(cases) == 2                               # GET 端点跳过


def test_无db_一致性降级不硬断():
    code, cases = render_concurrency_module(
        ENDPOINTS, "http://127.0.0.1:9000", db_combo=None, specs=SPECS)
    assert "一致性降级" in code
    assert "SELECT COUNT(*)" not in code


def test_生成可编译():
    code, _ = render_concurrency_module(
        ENDPOINTS, "http://127.0.0.1:9000",
        db_combo={"db_file": "shop.db", "tables": {"orders"}}, specs=SPECS)
    ast.parse(code)


def test_同名去重():
    specs = [dict(SPECS[0]), dict(SPECS[0])]
    code, cases = render_concurrency_module(
        ENDPOINTS, "http://127.0.0.1:9000",
        db_combo={"db_file": "shop.db", "tables": {"orders"}}, specs=specs)
    names = [c["name"] for c in cases]
    assert len(set(names)) == len(names)


def test_flashsale靶场端点在():
    """B-B5 真机对象：db-combo-api 的 /flash-sale 端点（库存 1）在 openapi 里。"""
    import json
    from pathlib import Path
    spec = json.loads((Path(__file__).resolve().parent.parent
                       / "data" / "demo" / "db-combo-api" / "openapi.json")
                      .read_text(encoding="utf-8"))
    assert "/flash-sale" in spec["paths"]
    assert spec["paths"]["/flash-sale"]["post"]["responses"].get("409")
