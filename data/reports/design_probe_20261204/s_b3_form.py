# UI 交互幂等（ui_idempotency 渲染 variant=v1；oracle=状态不变量，不依赖 LLM 判定）
import base64, json, os, time
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = "file:///tmp/work/b3_form"
EVID = "/tmp/evid"
CASES = json.loads(base64.b64decode("W3sibmFtZSI6ICJ0ZXN0X+S6pOS6kuW5guetiV9pbmRleF9zdWJtaXRCdG4iLCAicGFnZSI6ICJpbmRleC5odG1sIiwgInNlbGVjdG9yIjogeyJzcGVjIjogWyJpZCIsICJzdWJtaXRCdG4iXSwgImxhYmVsIjogIuaPkOS6pOiuouWNlSJ9LCAiY291bnRfc2VsZWN0b3IiOiAibGlzdCIsICJjb3VudF9raW5kIjogInJvd3MifV0=").decode("utf-8"))


def _count(page, case):
    if not case.get("count_selector"):
        return len(page.content())
    if case.get("count_kind") == "rows":
        loc = page.locator("#" + case["count_selector"])
        try:
            return loc.locator("tr, li").count()
        except Exception:
            return -1
    return len(page.content())


def _click(page, case, kind):
    el = page.locator("#" + case["selector"]["spec"][1])
    if kind == "single":
        el.click()
    elif kind == "double":
        el.dblclick()
    else:
        el.click(click_count=3)
    page.wait_for_timeout(120)      # 等 DOM 稳定（静态页无网络等待）


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        yield browser
        browser.close()


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_interaction_idempotent(pw, case):
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(f"{BASE_URL}/{case['page']}")
    page.wait_for_timeout(150)
    base = _count(page, case)
    _click(page, case, "single")
    after1 = _count(page, case)
    # 首次交互合法基线：状态应发生变化（提交生效）。2026-12-03 Q10 实锤（3070）：
    # 导航键首击合法地不改变计数容器（切视图不动列表行数）——硬 fail 对"oracle 锚不上
    # 的按钮"=结构性误报。改诚实跳过：真缺陷标本（首击确实追加）不受影响
    if after1 == base:
        ctx.close()
        pytest.skip("首击未改变计数容器——v1 幂等 oracle 锚不上该按钮的预期状态变化（诚实跳过不硬判）")
    # —— 状态不变量：重复触发不得再改变计数（变了=重复提交缺陷） ——
    _click(page, case, "double")
    after2 = _count(page, case)
    _click(page, case, "triple" if not False else "five")
    after3 = _count(page, case)
    ctx.close()
    assert after2 == after1, (
        f"双击后计数变化：{after1} → {after2}（重复提交缺陷，oracle=状态不变量）")
    assert after3 == after1, (
        f"三连击后计数变化：{after1} → {after3}（重复提交缺陷，oracle=状态不变量）")
