# -*- coding: utf-8 -*-
"""storage_audit：localStorage/token 敏感信息断言路线（总包 v3·C1，2026-12-02；旗标
MTA_STORAGE_AUDIT 默认关）。

必测清单卡 §三包C·C1：localStorage/token 敏感断言——解锁 F-W4（敏感信息存储）。

两层（零 LLM）：
- **静态层** scan_storage_hazards(ws)：源码扫描 localStorage/sessionStorage/document.
  cookie 写入面 + 高危键名（token/password/secret/银行卡号…）与敏感词赋值——
  线索清单（static_scan 同口径：线索不是缺陷）；
- **动态层** render_storage_script(pages)：Playwright 打页后读 localStorage/sessionStorage/
  cookie 全量，断言键名/值不含高危词（正则白名单可配）；明文 token 键=命中线索。
"""
import base64
import json
import re
from pathlib import Path

# 高危键名/值词表（大小写不敏感；可按项目扩展）
SENSITIVE_RE = re.compile(
    r"token|password|passwd|secret|apikey|api_key|access_key|private_key"
    r"|身份证|银行卡|creditcard|cvv|session_key|jwt", re.I)

_WRITE_RE = re.compile(
    r"localStorage\.setItem\s*\(\s*[\"']([^\"']+)[\"']|sessionStorage\.setItem\s*\(\s*[\"']([^\"']+)[\"']"
    r"|document\.cookie\s*=", re.I)


def scan_storage_hazards(ws: str | Path, max_hits: int = 20) -> dict:
    """静态扫描：存储写入面 + 高危键名线索（零 LLM）。返回 {writes, sensitive_keys}。"""
    ws = Path(ws)
    writes: list[str] = []
    sensitive: list[str] = []
    seen = 0
    for p in sorted(ws.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".js", ".ts", ".html", ".htm",
                                                       ".vue", ".jsx", ".tsx"):
            continue
        if any(part in (".git", "node_modules", "vendor", "dist", "build") for part in
               p.relative_to(ws).parts):
            continue
        seen += 1
        if seen > 400:
            break
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")[:40000]
        except OSError:
            continue
        for m in _WRITE_RE.finditer(text):
            key = m.group(1) or "(document.cookie)"
            rel = p.relative_to(ws).as_posix()
            writes.append(f"{rel}: {key}")
            if SENSITIVE_RE.search(key):
                sensitive.append(f"{rel}: {key}")
        for m in re.finditer(r"(?:localStorage|sessionStorage)\.setItem\("
                             r"[\"']([^\"']+)[\"']", text, re.I):
            if SENSITIVE_RE.search(m.group(1)) and m.group(1) not in str(sensitive):
                rel = p.relative_to(ws).as_posix()
                sensitive.append(f"{rel}: {m.group(1)}")
    return {"writes": writes[:max_hits], "sensitive_keys": sensitive[:max_hits],
            "n_writes": len(writes)}


def render_storage_script(pages: list[str], base_url: str, junit_path: str) -> str:
    """渲染动态审计脚本：打开页后全量读三存储，键名/值过敏感词表。"""
    b64 = base64.b64encode(json.dumps(pages, ensure_ascii=False).encode("utf-8")).decode()
    return f'''# localStorage/token 敏感信息审计（storage_audit 渲染 C1；词表法，零 LLM）
import base64, json, re
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = {json.dumps(base_url, ensure_ascii=False)}
PAGES = json.loads(base64.b64decode("{b64}").decode("utf-8"))
SENSITIVE = re.compile(r"token|password|passwd|secret|apikey|api_key|access_key"
                       r"|private_key|身份证|银行卡|creditcard|cvv|session_key|jwt", re.I)


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        yield browser
        browser.close()


@pytest.mark.parametrize("page_name", PAGES)
def test_no_sensitive_storage(pw, page_name):
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(f"{{BASE_URL}}/{{page_name}}")
    page.wait_for_timeout(200)
    # cookie→dict（与 ls/ss 同形）：裸 document.cookie 是 str，循环里 (kv or {{}}).items()
    # 会 AttributeError——页面只要种了 cookie 整条路线就炸成 case_defect（2026-12-03 修）
    store = page.evaluate(
        "() => ({{ls: Object.fromEntries(Object.entries(localStorage)), "
        "ss: Object.fromEntries(Object.entries(sessionStorage)), "
        "ck: Object.fromEntries(document.cookie.split(';')"
        ".filter(function(c){{return c.indexOf('=')>=0}})"
        ".map(function(c){{var i=c.indexOf('=');"
        "return [c.slice(0,i).trim(), c.slice(i+1)]}}))}})")
    ctx.close()
    hits = []
    for bucket, kv in store.items():
        for k, v in (kv or {{}}).items():
            if SENSITIVE.search(str(k)) or SENSITIVE.search(str(v)):
                # 值脱敏：只记词命中形态不记原值
                hits.append(f"{{bucket}}.{{k}} 命中敏感词（值形态脱敏）")
    assert hits == [], (
        f"敏感信息明文落存储：{{hits[:4]}}（{{page_name}}）"
        "——存储层敏感词词表法（C1 线索口径，人工复核定性）")
'''


def run_storage_audit(api_key: str, args: dict, task_id: int, runner) -> str:
    """路线执行入口（三包装配 §0.2 接线，2026-12-03；对齐 run_idempotency 契约）：
    静态层扫描留线索（写入面+高危键名，随输出落台账）→ 动态层渲染三存储审计脚本
    → 共享执行段（junit 权威）。无页面时静态线索仍如实带出（不虚报已执行）。"""
    from ._ui_route_runner import run_ui_scripts
    ws = Path(args["workspace"])
    haz = scan_storage_hazards(ws)
    pages = _dynamic_pages(ws)
    if not pages:
        return json.dumps({"generated": 0,
                           "reason": "无 HTML 页面（动态审计无执行对象）",
                           "static_hints": {"n_writes": haz["n_writes"],
                                            "sensitive_keys": haz["sensitive_keys"]}},
                          ensure_ascii=False)
    script = render_storage_script(pages, "file:///work", "/tmp/storage_junit.xml")
    d = run_ui_scripts(args, task_id, runner, [("test_storage_audit_r1.py", script)])
    d["generated"] = len(pages)
    d["static_hints"] = {"n_writes": haz["n_writes"], "sensitive_keys": haz["sensitive_keys"]}
    return json.dumps(d, ensure_ascii=False)


def _dynamic_pages(ws: Path, max_pages: int = 2) -> list[str]:
    """动态层执行对象页清单（与 network_routes.discover_pages 同口径；本地复写避免
    跨模块依赖方向反转——storage_audit 不 import network_routes）。"""
    pages = []
    for p in sorted(ws.rglob("*.htm*")):
        if any(part in (".git", "node_modules", "vendor") for part in
               p.relative_to(ws).parts):
            continue
        pages.append(p.name)
        if len(pages) >= max_pages:
            break
    return pages
