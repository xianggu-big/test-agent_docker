import json
import pytest
from playwright.sync_api import sync_playwright

EXPR = "typeof getEventListeners"
COUNT = "Object.values(getEventListeners(document)).reduce((a,l)=>a+l.length,0)"
DATA = "getEventListeners(document).data ? getEventListeners(document).data.length : 0"


def _ev(cdp, expression, cli):
    r = cdp.send("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                      "includeCommandLineAPI": cli})
    return {"value": (r.get("result") or {}).get("value", "<missing>"),
            "exc": bool(r.get("exceptionDetails"))}


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        yield b
        b.close()


def test_c2_liveness(pw):
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto("file:///tmp/work/c2/index.html")
    page.wait_for_timeout(200)
    cdp = ctx.new_cdp_session(page)
    out = {"typeof_无命令行API": _ev(cdp, EXPR, False),
           "typeof_有命令行API": _ev(cdp, EXPR, True)}
    # ① 当前口径：reload N 次（进出=整页重载）
    base_reload = _ev(cdp, COUNT, True)["value"]
    for _ in range(5):
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(120)
    out["reload口径"] = {"base": base_reload, "after": _ev(cdp, COUNT, True)["value"]}
    # ② 页内口径：SPA 视图切换 N 次（本页每次点击泄漏 1 个 document 监听器）
    page.reload(wait_until="domcontentloaded")
    page.wait_for_timeout(120)
    base_in = _ev(cdp, DATA, True)["value"]
    for _ in range(5):
        page.click("#navList")
        page.wait_for_timeout(60)
        page.click("#navHome")
        page.wait_for_timeout(60)
    out["页内口径_data监听"] = {"base": base_in, "after": _ev(cdp, DATA, True)["value"]}
    ctx.close()
    print("\nC2_PROBE=" + json.dumps(out, ensure_ascii=False))
