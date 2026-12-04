import pytest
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
    print("\nB3_FORM_PROBE=" + str({"DOM行数": [r0, r1, r2, r3], "实际提交笔数": n}))
    assert True


@pytest.fixture(scope="module")
def pw_fix():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        page = b.new_page()
        yield page
        b.close()
