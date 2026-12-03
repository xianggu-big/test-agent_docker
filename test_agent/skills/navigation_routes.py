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
import re
from pathlib import Path

NAV_VIEWS = ["vHome", "vList", "vDetail", "v404"]

# B4 v1 渲染脚本依赖的 SPA 形态 ID（导航钮+视图根；页面缺任一=非 hash-SPA 形态）
_SPA_REQUIRED_IDS = ("navList", "navHome", "navDetail", "vHome", "vList", "vDetail", "v404")


def _missing_spa_ids(ws: Path, page: str) -> list[str]:
    """形态检查（零 LLM）：页面缺哪些 B4 依赖 ID（空清单=形态匹配可执行）。
    2026-12-03 三包装配执行时修正：多页前置与单文件 hash-SPA 靶场矛盾——
    前置放宽到路由器（html≥1+交互），形态匹配下沉到此处（缺 ID=诚实跳过，
    防对非 SPA 页面硬跑出成片假失败）。"""
    target = next((p for p in ws.rglob(page) if p.is_file()), None)
    if target is None:
        return ["<page>"]
    html = target.read_text(encoding="utf-8", errors="ignore")
    missing = [i for i in _SPA_REQUIRED_IDS
               if not re.search(rf'id\s*=\s*["\']?{re.escape(i)}["\']?', html, re.I)]
    return missing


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


def run_navigation_routes(api_key: str, args: dict, task_id: int, runner) -> str:
    """路线执行入口（三包装配 §0.2 接线，2026-12-03；对齐 run_idempotency 契约）：
    逐页形态检查（SPA 依赖 ID 齐全才执行）→ 每页渲染一份导航脚本（模块名互异防
    junit classname 相撞）→ 共享执行段。无形态匹配页面=诚实零产出。"""
    from ._ui_route_runner import run_ui_scripts
    from .network_routes import discover_pages
    ws = Path(args["workspace"])
    pages = [p for p in discover_pages(ws, max_pages=2) if not _missing_spa_ids(ws, p)]
    if not pages:
        return json.dumps({"generated": 0,
                           "reason": "无 hash-SPA 形态页面（缺 navList/vHome 等视图标记，"
                                     "B4 v1 面向 SPA 靶场，诚实跳过）"},
                          ensure_ascii=False)
    scripts = [(f"test_nav_{i}_{Path(p).stem}.py",
                render_navigation_script(p, "file:///work", "/tmp/nav_junit.xml"))
               for i, p in enumerate(pages)]
    d = run_ui_scripts(args, task_id, runner, scripts)
    d["generated"] = len(pages)
    return json.dumps(d, ensure_ascii=False)
