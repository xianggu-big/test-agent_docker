"""源码路由提取补档单测（2026-12-04，旗标 MTA_ROUTE_EXTRACT_V2 默认关）。

四档：Java（Spring 注解）/ JS·TS（注册行、route 链、原生 http 条件、NestJS）/ PHP（框架注册行、
前置控制器）/ 无文档 FastAPI；外加降级链接线与默认关。
期望值全部来自逐行读靶场/合成源码，不取自解析器输出。
"""
import json
from pathlib import Path

import pytest

from test_agent import config
from test_agent.skills.endpoint_extract import (
    extract_source_routes,
    parse_java_routes,
    parse_js_routes,
    parse_php_routes,
    parse_py_routes,
    probe_endpoint_source,
)

DEMO = Path(__file__).resolve().parents[1] / "data" / "demo"


def _sig(eps):
    return sorted((e["method"], e["path"], e["success_code"]) for e in eps)


def _one(eps, method, path):
    return next(e for e in eps if e["method"] == method and e["path"] == path)


# ———— 真靶场源码（期望=读源码逐行数出来） ————
@pytest.mark.parametrize("name,source,expected", [
    ("java-api-book", "java_route", [
        ("GET", "/books", 200), ("POST", "/books", 200),
        ("GET", "/books/{id}", 200), ("GET", "/ping", 200)]),
    ("js-api-book", "js_route", [
        ("GET", "/books", 200), ("POST", "/books", 201),
        ("GET", "/books/{id}", 200), ("GET", "/ping", 200)]),
    ("php-api-book", "php_route", [
        ("GET", "/books", 200), ("POST", "/books", 200),
        ("GET", "/books/{id}", 200), ("GET", "/ping", 200)]),
    ("ts-api-book", "js_route", [           # TS 与 JS 同档解析（src/app.ts 的原生 http 条件分支）
        ("GET", "/books", 200), ("POST", "/books", 201),
        ("GET", "/books/{id}", 200), ("GET", "/ping", 200)]),
    ("db-combo-api", "py_route", [
        ("POST", "/flash-sale", 201), ("POST", "/orders", 201),
        ("DELETE", "/orders/{oid}", 204), ("GET", "/orders/{oid}", 200)]),
])
def test_demo_targets(name, source, expected):
    d = DEMO / name
    if not d.is_dir():
        pytest.skip(f"靶场缺失：{d}")
    eps = extract_source_routes(d)
    assert _sig(eps) == sorted(expected)
    assert {e["source"] for e in eps} == {source}


# ———— Java：Spring 注解 ————
JAVA_SRC = r'''
package com.demo;
@RestController
@RequestMapping("/api")
public class BookController {
    // @GetMapping("/commented-out")
    @GetMapping("/books")
    public List<Map<String, Object>> list() { return store; }

    @PostMapping(value = "/books")
    @ResponseStatus(HttpStatus.CREATED)
    public Map<String, Object> create(@RequestBody Map<String, Object> body) { return body; }

    @RequestMapping(value = "/books/{id}", method = RequestMethod.DELETE)
    public void del(@PathVariable Long id) { }

    @PutMapping(path = "/books/{id:\\d+}")
    public void put() { }
}
'''


def test_java_class_prefix_status_and_comment():
    eps = parse_java_routes({"BookController.java": JAVA_SRC})
    assert _sig(eps) == sorted([
        ("GET", "/api/books", 200), ("POST", "/api/books", 201),
        ("DELETE", "/api/books/{id}", 200), ("PUT", "/api/books/{id}", 200)])
    assert [p["name"] for p in _one(eps, "PUT", "/api/books/{id}")["params"]] == ["id"]
    # schema/文档码如实为空：源码档提取不出请求体结构，不编造
    e = _one(eps, "POST", "/api/books")
    assert e["request_schema"] is None and e["response_schema"] is None and e["documented_codes"] == []


def test_java_method_level_created_not_swallowed_by_request_body_brace():
    eps = parse_java_routes({"A.java": (
        '@PostMapping("/a")\npublic Map<String, Object> c(@RequestBody Map<String, Object> b) { return b; }\n'
        '@PostMapping("/b")\n@ResponseStatus(HttpStatus.CREATED)\n'
        'public Map<String, Object> d(@RequestBody Map<String, Object> b) { return b; }\n')})
    assert _one(eps, "POST", "/a")["success_code"] == 200
    assert _one(eps, "POST", "/b")["success_code"] == 201


# ———— JS/TS ————
EXPRESS_SRC = r'''
const express = require("express");
const app = express();
const router = express.Router();
app.use("/api", router);
router.post("/books", (req, res) => { res.status(201).json(create(req.body)); });
router.get("/books/:id", (req, res) => { res.json({}); });
// router.get("/commented-out", (req, res) => res.send("x"));
app.get("/health", (req, res) => res.send("ok"));
app.route("/pets").get(listPets).delete(clearPets);
client.get("/not-a-route");
fetch.post("/not-a-route-either");
'''


def test_js_express_prefix_chain_and_client_blacklist():
    eps = parse_js_routes({"app.js": EXPRESS_SRC})
    assert _sig(eps) == sorted([
        ("POST", "/api/books", 201), ("GET", "/api/books/{id}", 200),
        ("GET", "/health", 200), ("GET", "/pets", 200), ("DELETE", "/pets", 200)])


RAW_NODE_SRC = r'''
const http = require("http");
http.createServer((req, res) => {
  const u = new URL(req.url, "http://x");
  if (req.method === "GET" && u.pathname === "/users") { res.writeHead(200); return res.end("[]"); }
  else if (req.method === "POST" && u.pathname === "/users") { res.writeHead(201, {}); return res.end("{}"); }
  const hit = u.pathname.match(/^\/users\/(\d+)$/);
  if (hit && req.method === "DELETE") { res.writeHead(204); return res.end(); }
  if (req.method === "PUT") { res.writeHead(200); return res.end(); }
  res.writeHead(404); res.end();
});
'''


def test_js_raw_node_conditions_success_code_scoped_to_own_branch():
    eps = parse_js_routes({"server.js": RAW_NODE_SRC})
    # PUT 分支没有路径条件：不提取（不猜路径）
    assert _sig(eps) == sorted([
        ("GET", "/users", 200), ("POST", "/users", 201), ("DELETE", "/users/{id}", 204)])


def test_js_success_code_does_not_leak_from_next_branch():
    eps = parse_js_routes({"a.js": (
        'if (url.pathname === "/x" && req.method === "GET") { res.writeHead(200); return; }\n'
        'if (url.pathname === "/y" && req.method === "POST") { res.writeHead(201); return; }\n')})
    assert _one(eps, "GET", "/x")["success_code"] == 200
    assert _one(eps, "POST", "/y")["success_code"] == 201


NEST_SRC = r'''
@Controller("books")
export class BooksController {
  @Get(":id")
  findOne(@Param("id") id: string) {}

  @Post()
  @HttpCode(HttpStatus.CREATED)
  create() {}
}
'''


def test_ts_nestjs_controller_and_http_code():
    eps = parse_js_routes({"books.controller.ts": NEST_SRC})
    assert _sig(eps) == sorted([("GET", "/books/{id}", 200), ("POST", "/books", 201)])


# ———— PHP ————
PHP_FRAMEWORK_SRC = r'''<?php
// 框架注册行（Laravel）
Route::get('/users', [UserController::class, 'index']);
Route::post('/users', fn (Request $r) => response()->json([], 201));
// Slim
$app = App::create();
$app->get('/slim', function ($req, $res) { return $res; });
// $app->get('/commented-out', function () {});
# $app->get('/also-commented', function () {});
'''


def test_php_framework_registration_lines():
    eps = parse_php_routes({"routes.php": PHP_FRAMEWORK_SRC})
    assert _sig(eps) == sorted([
        ("GET", "/users", 200), ("POST", "/users", 201), ("GET", "/slim", 200)])


PHP_FRONT_SRC = r'''<?php
$method = $_SERVER['REQUEST_METHOD'];
$path = parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
if ($path === '/items' && $method === 'POST') {
    http_response_code(201);
    echo json_encode(["ok" => true]);
    exit;
}
if (preg_match('#^/items/(\d+)$#', $path, $m) && $_SERVER['REQUEST_METHOD'] === 'DELETE') {
    http_response_code(204);
    exit;
}
'''


def test_php_front_controller_conditions():
    eps = parse_php_routes({"index.php": PHP_FRONT_SRC})
    assert _sig(eps) == sorted([("POST", "/items", 201), ("DELETE", "/items/{id}", 204)])


# ———— Python：无文档 FastAPI ————
PY_SRC = r'''
from fastapi import APIRouter, FastAPI, status
app = FastAPI()
r = APIRouter(prefix="/api", tags=["x"])

@app.post("/orders", status_code=status.HTTP_201_CREATED)
def create_order(body: dict):
    return body

@r.get("/books/{bid}")
def read_book(bid: int):
    return {"id": bid}

@app.api_route("/ping", methods=["GET", "POST"])
def ping():
    return {"ok": True}

@app.delete("/orders/{oid}", status_code=204)
def delete_order(oid: int):
    return None
'''


def test_py_fastapi_decorators_prefix_and_status_code():
    eps = parse_py_routes({"app.py": PY_SRC})
    assert _sig(eps) == sorted([
        ("POST", "/orders", 201), ("GET", "/api/books/{bid}", 200),
        ("GET", "/ping", 200), ("POST", "/ping", 200), ("DELETE", "/orders/{oid}", 204)])


def test_py_guard_non_fastapi_project_is_not_extracted(tmp_path):
    # Flask 启动分支未接线：提了端点也起不来服务=白跑，整档不提取（诚实留空）
    (tmp_path / "app.py").write_text(
        'from flask import Flask\napp = Flask(__name__)\n\n@app.route("/x")\ndef x():\n    return "x"\n',
        encoding="utf-8")
    assert extract_source_routes(tmp_path) == []


# ———— 文件收集与降级链接线 ————
def test_dep_and_test_files_are_skipped(tmp_path):
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text('app.get("/dep-route", h);', encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "a.test.js").write_text('app.get("/test-route", h);', encoding="utf-8")
    (tmp_path / "server.js").write_text('app.get("/real-route", h);', encoding="utf-8")
    assert _sig(extract_source_routes(tmp_path)) == [("GET", "/real-route", 200)]


def test_default_is_off():
    assert config.ROUTE_EXTRACT_V2_ENABLED is False


def test_chain_flag_off_keeps_old_behavior(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROUTE_EXTRACT_V2_ENABLED", False)
    (tmp_path / "DemoApplication.java").write_text(JAVA_SRC, encoding="utf-8")
    assert probe_endpoint_source(tmp_path) == (None, "no_spec")


def test_chain_flag_on_picks_up_source_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROUTE_EXTRACT_V2_ENABLED", True)
    (tmp_path / "DemoApplication.java").write_text(JAVA_SRC, encoding="utf-8")
    eps, how = probe_endpoint_source(tmp_path)
    assert how == "java_route" and len(eps) == 4


def test_chain_spec_still_wins_over_source_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROUTE_EXTRACT_V2_ENABLED", True)
    (tmp_path / "openapi.json").write_text(json.dumps(
        {"paths": {"/from-spec": {"get": {"responses": {"200": {"description": "ok"}}}}}}),
        encoding="utf-8")
    (tmp_path / "DemoApplication.java").write_text(JAVA_SRC, encoding="utf-8")
    eps, how = probe_endpoint_source(tmp_path)
    assert how == "spec:openapi.json" and [e["path"] for e in eps] == ["/from-spec"]
