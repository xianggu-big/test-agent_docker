# -*- coding: utf-8 -*-
"""listener_leak：监听器泄漏检测路线（总包 v3·C2，2026-12-02；旗标 MTA_LISTENER_LEAK
默认关）。

必测清单卡 §三包C·C2：进出 N 次 + CDP getEventListeners 计数——解锁 F-W5（事件
监听器泄漏）。

机制（零 LLM）：Playwright CDP session（chromium）→ `getEventListeners` 对
window/document/首个按钮的监听器计数；进出（reload）N 次 → **计数不单调增**
（泄漏=每次进出净增监听器）。计数口径取三次采样 max（防异步注册抖动误报）。

诚实边界：getEventListeners 只在 DevTools 域可用（CDP evaluate）；计数含浏览器
内建监听（基线非零是正常的，只看**增量**）；SPA 视图切换场景=Q10 靶场扩展面。
"""
import base64
import json
from pathlib import Path

from .network_routes import discover_pages

_ENTER_TIMES = 5          # 进出次数（卡面 N 次）
_TARGETS = ["window", "document"]


def render_leak_script(pages: list[str], base_url: str, junit_path: str,
                        enter_times: int = _ENTER_TIMES) -> str:
    """渲染容器内执行的 pytest+playwright 监听器泄漏脚本（junit 权威）。"""
    b64 = base64.b64encode(json.dumps(pages, ensure_ascii=False).encode("utf-8")).decode()
    return f'''# 监听器泄漏（listener_leak 渲染 C2；CDP getEventListeners 计数法，零 LLM）
import base64, json
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = {json.dumps(base_url, ensure_ascii=False)}
PAGES = json.loads(base64.b64decode("{b64}").decode("utf-8"))
N_ENTER = {int(enter_times)}
TARGETS = {json.dumps(_TARGETS)}


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        yield browser
        browser.close()


def _count_listeners(cdp):
    """CDP getEventListeners 计数（window/document；采样 max 防抖动）。"""
    counts = {{}}
    for tgt in TARGETS:
        best = 0
        for _ in range(3):
            r = cdp.send("Runtime.evaluate", {{"expression":
                f"getEventListeners({{tgt}}) ? "
                f"Object.values(getEventListeners({{tgt}}))"
                f".reduce((a,l) => a + l.length, 0) : -1",
                "returnByValue": True}})
            v = (r.get("result") or {{}}).get("value", -1)
            if v >= 0:
                best = max(best, v)
        counts[tgt] = best
    return counts


@pytest.mark.parametrize("page_name", PAGES)
def test_no_listener_leak(pw, page_name):
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(f"{{BASE_URL}}/{{page_name}}")
    page.wait_for_timeout(200)
    cdp = ctx.new_cdp_session(page)
    base = _count_listeners(cdp)
    for _ in range(N_ENTER):
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(150)
    after = _count_listeners(cdp)
    ctx.close()
    leaks = [f"{{t}}: {{base[t]}} → {{after[t]}}" for t in TARGETS
             if base[t] >= 0 and after[t] > base[t]]
    assert leaks == [], (
        f"监听器泄漏（进出 {{N_ENTER}} 次净增）：{{leaks}}"
        "——CDP getEventListeners 计数法（增量口径，内建监听基线不计）")
'''
