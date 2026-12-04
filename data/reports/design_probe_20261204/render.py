# -*- coding: utf-8 -*-
"""设计文档探针渲染器（2026-12-04，零 API）：用平台**真实渲染器**出脚本，容器内跑。
对象=三项行为扩展 + 读码时发现的证据强度问题（C2 活性 / B3 资格与 oracle 强度 / C1 词表精度）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from test_agent.skills.storage_audit import render_storage_script          # noqa: E402
from test_agent.skills.listener_leak import render_leak_script              # noqa: E402
from test_agent.skills.ui_idempotency import (extract_idem_candidates,      # noqa: E402
                                               render_idem_script)

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"


def w(name: str, code: str) -> None:
    (HERE / name).write_text(code, encoding="utf-8")
    print("rendered", name, len(code))


# P1/P2 C1 动态层（当前渲染器）
w("s_c1_spec.py", render_storage_script(["index.html"], "file:///tmp/work/c1_spec", "/tmp/j.xml"))
w("s_c1_fp.py", render_storage_script(["index.html"], "file:///tmp/work/c1_fp", "/tmp/j.xml"))

# P3 C2 当前渲染器（reload 口径）打 SPA 型泄漏页
w("s_c2_leak.py", render_leak_script(["index.html"], "file:///tmp/work/c2", "/tmp/j.xml"))

# P4/P5 B3 v1 当前渲染器
for sub in ("b3_add", "b3_form"):
    cases = extract_idem_candidates(WORK / sub)
    w(f"s_{sub}.py", render_idem_script(cases, f"file:///tmp/work/{sub}", "/tmp/evid", "/tmp/j.xml"))

# P3b C2 活性探针：getEventListeners 是否可达（命令行 API 开关）+ reload 口径 vs 页内口径
w("s_c2_probe.py", '''import json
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
    print("\\nC2_PROBE=" + json.dumps(out, ensure_ascii=False))
''')

# P5b 假通过实证：v1 的单击→双击→三连击序列后，页面里实际提交了几笔
w("s_b3_form_check.py", '''import pytest
from playwright.sync_api import sync_playwright


def test_how_many_orders(pw_fix):
    page = pw_fix
    page.goto("file:///tmp/work/b3_form/index.html")
    page.wait_for_timeout(150)
    el = page.locator("#submitBtn")
    rows = lambda: page.locator("#list li").count()
    r0 = rows()
    el.click(); page.wait_for_timeout(120); r1 = rows()
    el.dblclick(); page.wait_for_timeout(120); r2 = rows()
    el.click(click_count=3); page.wait_for_timeout(120); r3 = rows()
    n = page.evaluate("window.__n()")
    print("\\nB3_FORM_PROBE=" + str({"DOM行数": [r0, r1, r2, r3], "实际提交笔数": n}))
    assert True


@pytest.fixture(scope="module")
def pw_fix():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        page = b.new_page()
        yield page
        b.close()
''')
