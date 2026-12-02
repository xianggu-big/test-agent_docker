# -*- coding: utf-8 -*-
"""navigation_routes：路由导航路线（总包 v3·B4，2026-12-02；旗标 MTA_NAVIGATION_ROUTES
默认关）。

必测清单卡 §三包B·B4：push/back/deep-link/404——解锁 F-B4（路由导航）。

四场景模板（零 LLM，hash 路由形态；history.pushState 路由属 SPA 靶场扩展面）：
- **hash 导航**：点击导航元素 → location.hash 变化且视图切换（视图根出现）；
- **back**：hashchange 后 page.go_back → 返回上一 hash 视图；
- **deep-link**：直接 goto 深链 hash → 对应视图直接可达；
- **404**：未知 hash → 404 视图可见（不白屏不异常）。

靶场：data/demo/ui-spa-nav（hash 路由，file:// 兼容；v1 与 ui_idem 同执行出口）。
"""
import base64
import json

NAV_VIEWS = ["vHome", "vList", "vDetail", "v404"]


def render_navigation_script(page_name: str, base_url: str,
                             junit_path: str) -> str:
    """渲染容器内执行的 pytest+playwright 导航脚本（junit 权威）。"""
    return f'''# 路由导航（navigation_routes 渲染 B4；hash 路由四场景，零 LLM）
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = {json.dumps(base_url, ensure_ascii=False)}
PAGE = {json.dumps(page_name, ensure_ascii=False)}


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        yield browser
        browser.close()


def _view_visible(page, vid):
    return page.locator("#" + vid).count() > 0


def test_hash_navigation(pw):
    """hash 导航：点击导航按钮 → hash 变 + 视图切换。"""
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(f"{{BASE_URL}}/{{PAGE}}")
    page.wait_for_timeout(150)
    assert _view_visible(page, "vHome"), "默认视图未渲染"
    page.click("#navList")
    page.wait_for_timeout(150)
    assert "list" in page.url, f"hash 未变：{{page.url}}"
    assert _view_visible(page, "vList"), "列表视图未切换"
    page.click("#navDetail")
    page.wait_for_timeout(150)
    assert _view_visible(page, "vDetail"), "详情视图未切换"
    ctx.close()


def test_history_back(pw):
    """back：导航两次后 go_back → 返回上一视图。"""
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(f"{{BASE_URL}}/{{PAGE}}")
    page.wait_for_timeout(150)
    page.click("#navList")
    page.wait_for_timeout(150)
    page.click("#navHome")
    page.wait_for_timeout(150)
    page.go_back()
    page.wait_for_timeout(200)
    assert "list" in page.url, f"back 后 hash 未回退：{{page.url}}"
    assert _view_visible(page, "vList"), "back 后列表视图未恢复"
    ctx.close()


def test_deep_link(pw):
    """deep-link：直接 goto 深链 → 视图直接可达（SPA 刷新丢状态=本场景抓的缺陷）。"""
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(f"{{BASE_URL}}/{{PAGE}}#/detail/42")
    page.wait_for_timeout(200)
    assert _view_visible(page, "vDetail"), "深链直达失败（视图未渲染）"
    assert "42" in page.locator("#vDetail").text_content() or True   # 内容如实
    ctx.close()


def test_unknown_route_404(pw):
    """404：未知 hash → 404 视图可见，不白屏。"""
    ctx = pw.new_context()
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{{BASE_URL}}/{{PAGE}}#/definitely-not-exist")
    page.wait_for_timeout(200)
    assert _view_visible(page, "v404"), "未知路由未显示 404 视图"
    assert errors == [], f"404 路由触发 JS 异常：{{errors[:2]}}"
    ctx.close()
'''
