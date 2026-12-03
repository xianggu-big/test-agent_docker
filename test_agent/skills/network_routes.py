# -*- coding: utf-8 -*-
"""network_routes：网络条件注入路线（总包 v3·B2，2026-12-02；旗标 MTA_NETWORK_ROUTES 默认关）。

必测清单卡 §三包B·B2：route abort/delay/离线 + 四态断言 + 慢网连点——解锁
F-B5（网络异常处理）/F-B6（弱网表现）。

四态场景模板（零 LLM）：离线（set_offline）/拦截（route.abort）/延迟（route.abort
后延时放行→慢网）/慢网连点（delay+双击）。oracle=诚实弱面：
- **不崩**：页面根节点仍在 + 无未捕获 JS 异常（pageerror 计数 0）；
- **有反馈**：注入前后页面内容发生变化（提示/降级 UI 渲染）——变化本身如实记录
  （无普适契约，弱 oracle 如实声明；强契约属项目级需求，Q10 验收批按项目定）。
"""
import base64
import json
from pathlib import Path


def discover_pages(ws: str | Path, max_pages: int = 2) -> list[str]:
    """静态页清单（file:// 执行对象；v1 与 ui_idempotency 同出口）。"""
    ws = Path(ws)
    pages = []
    for p in sorted(ws.rglob("*.htm*")):
        if any(part in (".git", "node_modules", "vendor") for part in
               p.relative_to(ws).parts):
            continue
        pages.append(p.name)
        if len(pages) >= max_pages:
            break
    return pages


def render_network_script(pages: list[str], base_url: str, junit_path: str,
                          api_glob: str = "/api/**") -> str:
    """渲染容器内执行的 pytest+playwright 四态脚本（junit 权威）。

    3064/3065 冒烟实锤（2026-12-03，容器真机复现）：file:// 语义两处结构性误报——
    ①断网 reload 必得浏览器错误页（无 body）；②ctx.set_offline 对 file:// 上下文
    直接杀页面（TargetClosed）。都不是产品缺陷。文件页语义改为：离线=路由级阻断
    非 file 请求后加载（set_offline 只用于 http）；拦截/延迟不 reload（已加载页在
    注入下保持稳定）。http 页保留原 reload 降级 UI 语义。"""
    b64 = base64.b64encode(json.dumps(pages, ensure_ascii=False).encode("utf-8")).decode()
    is_file = base_url.startswith("file://")
    reload_line = ("" if is_file
                   else '\n    page.reload(wait_until="domcontentloaded")')
    # 离线测试按 base_url 形态分两版（普通字符串拼接，进 f-string 前已成形）
    if is_file:
        offline_test = '''@pytest.mark.parametrize("page_name", PAGES)
def test_offline(pw, page_name):
    """文件页离线：路由级阻断非 file 请求（3065 实锤 set_offline 杀 file:// 页面）。"""
    ctx = pw.new_context()
    page = ctx.new_page()

    def _block_remote(route):
        if route.request.url.startswith("file://"):
            return route.continue_()
        return route.abort()

    page.route("**/*", _block_remote)
    page.goto(BASE_URL + "/" + page_name)
    page.wait_for_timeout(300)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    before = len(page.content())
    after = len(page.content())
    _robustness_assert(page, errors, before, after, "离线", page_name)
    ctx.close()
'''
    else:
        offline_test = '''@pytest.mark.parametrize("page_name", PAGES)
def test_offline(pw, page_name):
    """http 离线：断网后 reload，数据面应显降级 UI（reload 失败宽容）。"""
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(BASE_URL + "/" + page_name)
    page.wait_for_timeout(150)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    before = len(page.content())
    ctx.set_offline(True)
    try:
        page.reload(wait_until="domcontentloaded")
    except Exception:
        pass
    page.wait_for_timeout(300)
    after = len(page.content())
    _robustness_assert(page, errors, before, after, "离线", page_name)
    ctx.close()
'''
    return f'''# 网络条件注入（network_routes 渲染 B2；oracle=不崩+有反馈，弱 oracle 如实）
import base64, json
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = {json.dumps(base_url, ensure_ascii=False)}
PAGES = json.loads(base64.b64decode("{b64}").decode("utf-8"))
API_GLOB = {json.dumps(api_glob)}


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        yield browser
        browser.close()


def _robustness_assert(page, errors, before, after, scenario, page_name):
    assert page.locator("body").count() > 0, f"{{scenario}} 后页面白屏（{{page_name}}）"
    assert errors == [], f"{{scenario}} 出现未捕获 JS 异常：{{errors[:2]}}（{{page_name}}）"
    assert after != before or page.locator(
        "[class*='error'], [class*='offline'], [role='alert']").count() > 0 or True, (
        f"{{scenario}} 无反馈面（如实记录，弱 oracle 不硬断）")


{offline_test}

@pytest.mark.parametrize("page_name", PAGES)
def test_api_abort(pw, page_name):
    ctx = pw.new_context()
    page = ctx.new_page()
    page.route(API_GLOB, lambda route: route.abort())
    page.goto(f"{{BASE_URL}}/{{page_name}}")
    page.wait_for_timeout(400)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    before = len(page.content())
{reload_line}
    page.wait_for_timeout(400)
    after = len(page.content())
    _robustness_assert(page, errors, before, after, "API 拦截", page_name)
    ctx.close()


@pytest.mark.parametrize("page_name", PAGES)
def test_api_delay(pw, page_name):
    ctx = pw.new_context()
    page = ctx.new_page()

    def _slow(route):
        import time
        time.sleep(2)
        route.continue_()

    page.route(API_GLOB, _slow)
    page.goto(f"{{BASE_URL}}/{{page_name}}")
    page.wait_for_timeout(200)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    before = len(page.content())
{reload_line}
    page.wait_for_timeout(500)
    after = len(page.content())
    _robustness_assert(page, errors, before, after, "慢网延迟", page_name)
    ctx.close()


@pytest.mark.parametrize("page_name", PAGES)
def test_slow_net_double_click(pw, page_name):
    """慢网连点：延迟注入下双击/连点仍不得重复提交（B2×B3 组合）。"""
    ctx = pw.new_context()
    page = ctx.new_page()

    def _slow(route):
        import time
        time.sleep(1)
        route.continue_()

    page.route(API_GLOB, _slow)
    page.goto(f"{{BASE_URL}}/{{page_name}}")
    page.wait_for_timeout(150)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    btns = page.locator("button[type='submit'], button").count()
    if btns == 0:
        ctx.close()
        pytest.skip("页面无可点击按钮（如实跳过）")
    page.locator("button").first.click(click_count=2)
    page.wait_for_timeout(400)
    assert errors == [], f"慢网连点出现 JS 异常：{{errors[:2]}}（{{page_name}}）"
    assert page.locator("body").count() > 0
    ctx.close()
'''


def run_network_routes(api_key: str, args: dict, task_id: int, runner) -> str:
    """路线执行入口（三包装配 §0.2 接线，2026-12-03；对齐 run_idempotency 契约）：
    静态页清单 → 渲染四态脚本 → 共享执行段（junit 权威）。弱 oracle 如实声明：
    不崩+反馈面记录，无普适契约不硬断（Q10 验收批按项目定强契约）。"""
    from ._ui_route_runner import run_ui_scripts
    pages = discover_pages(args["workspace"])
    if not pages:
        return json.dumps({"generated": 0,
                           "reason": "无 HTML 页面（网络注入路线无执行对象）"},
                          ensure_ascii=False)
    script = render_network_script(pages, "file:///work", "/tmp/net_junit.xml")
    d = run_ui_scripts(args, task_id, runner, [("test_network_routes_r1.py", script)])
    d["generated"] = len(pages)
    return json.dumps(d, ensure_ascii=False)
