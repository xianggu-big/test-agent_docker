# -*- coding: utf-8 -*-
"""A4（Q5）Go 契约轨完备对码验证单测——必测清单卡 §三包A·A4 + F-1109-02 对码。

对码结论（2026-12-02）：①go_route/swag 提取已在库（F2 阶段1 #6，正则匹配 go-api-book
实锤）；⑧Go 陷阱库三条目已在库（任务卡-F2 阶段1 #3，2026-11-10）——待办清单"①②③⑧
归 Q5"计数过时。本文件锁定：提取四形态+swag+陷阱 go 组命中+HTTP 框架 Go 信号（本批
新增）。
L2/L3/L4 的 Go 执行链（双容器编排）=登记残留（A4 特别注记改如实），不在本批硬塞。
"""
import json
from pathlib import Path

from test_agent.skills.endpoint_extract import parse_go_routes, parse_swag_annotations
from test_agent.skills.prompt_library import PITFALL_KB, select_pitfalls
from test_agent.skills.routes import extract_route_features

GOAPIBOOK = Path(__file__).resolve().parent.parent / "data" / "demo" / "go-api-book"


def test_go_route提取_gin形态():
    text = '\n'.join([
        "package main",
        "func setupRouter() *gin.Engine {",
        "\tr := gin.New()",
        "\tr.GET(\"/ping\", func(c *gin.Context) {})",
        "\tr.POST(\"/books\", func(c *gin.Context) {})",
        "\tr.DELETE(\"/books/:id\", func(c *gin.Context) {})",
        "\t// r.GET(\"/commented-out\", nil)",
        "}",
    ])
    eps = parse_go_routes(text)
    got = {(e["method"], e["path"]) for e in eps}
    assert ("GET", "/ping") in got
    assert ("POST", "/books") in got
    assert ("DELETE", "/books/{id}") in got          # :id → {id}
    assert all("commented-out" not in e["path"] for e in eps)
    assert next(e for e in eps if e["method"] == "POST")["success_code"] == 201


def test_go_route提取_handlefunc形态():
    text = 'http.HandleFunc("/health", handler)\nhttp.HandleFunc("/metrics", m)'
    eps = parse_go_routes(text)
    assert {e["path"] for e in eps} == {"/health", "/metrics"}


def test_swag注解提取():
    text = '\n'.join([
        "// @Router /books/{id} [get]",
        "// @Param id path int true \"Book ID\"",
        "// @Success 200 {object} Book",
    ])
    eps = parse_swag_annotations(text)
    assert any(e["path"] == "/books/{id}" for e in eps)


def test_goapibook真靶提取非空():
    text = (GOAPIBOOK / "main.go").read_text(encoding="utf-8")
    eps = parse_go_routes(text)
    assert len(eps) >= 3                              # ping/books GET/POST/DELETE
    assert {(e["method"], e["path"]) for e in eps} >= {
        ("GET", "/ping"), ("GET", "/books"), ("POST", "/books")}


def test_go陷阱库三条目在库_转正后可选中():
    patterns = {p["pattern"] for p in PITFALL_KB["go"]}
    assert {"error shadowing（:= 误用吞错）", "nil map 写入 panic",
            "goroutine 泄漏"} <= patterns             # F-1109-02 ⑧
    items = select_pitfalls("go", "并发 goroutine channel 超时与错误处理")
    assert any(p["pattern"] == "goroutine 泄漏" for p in items)


def test_路由特征_Go框架信号():
    f = extract_route_features(GOAPIBOOK)             # gin 项目
    assert f["has_go_mod"] is True
    assert f["has_http_framework"] is True            # 本批新增 Go 信号（修前 False）


def test_python框架信号_零变化():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        (p / "app.py").write_text("from fastapi import FastAPI\n", encoding="utf-8")
        f = extract_route_features(p)
        assert f["has_http_framework"] is True
