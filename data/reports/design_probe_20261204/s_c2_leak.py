# 监听器泄漏（listener_leak 渲染 C2；CDP getEventListeners 计数法，零 LLM）
import base64, json
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = "file:///tmp/work/c2"
PAGES = json.loads(base64.b64decode("WyJpbmRleC5odG1sIl0=").decode("utf-8"))
N_ENTER = 5
TARGETS = ["window", "document"]


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        yield browser
        browser.close()


def _count_listeners(cdp):
    """CDP getEventListeners 计数（window/document；采样 max 防抖动）。"""
    counts = {}
    for tgt in TARGETS:
        best = 0
        for _ in range(3):
            r = cdp.send("Runtime.evaluate", {"expression":
                f"getEventListeners({tgt}) ? "
                f"Object.values(getEventListeners({tgt}))"
                f".reduce((a,l) => a + l.length, 0) : -1",
                "returnByValue": True})
            v = (r.get("result") or {}).get("value", -1)
            if v >= 0:
                best = max(best, v)
        counts[tgt] = best
    return counts


@pytest.mark.parametrize("page_name", PAGES)
def test_no_listener_leak(pw, page_name):
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(f"{BASE_URL}/{page_name}")
    page.wait_for_timeout(200)
    cdp = ctx.new_cdp_session(page)
    base = _count_listeners(cdp)
    for _ in range(N_ENTER):
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(150)
    after = _count_listeners(cdp)
    ctx.close()
    leaks = [f"{t}: {base[t]} → {after[t]}" for t in TARGETS
             if base[t] >= 0 and after[t] > base[t]]
    assert leaks == [], (
        f"监听器泄漏（进出 {N_ENTER} 次净增）：{leaks}"
        "——CDP getEventListeners 计数法（增量口径，内建监听基线不计）")
