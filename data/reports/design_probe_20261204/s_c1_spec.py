# localStorage/token 敏感信息审计（storage_audit 渲染 C1；词表法，零 LLM）
import base64, json, re
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = "file:///tmp/work/c1_spec"
PAGES = json.loads(base64.b64decode("WyJpbmRleC5odG1sIl0=").decode("utf-8"))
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
    page.goto(f"{BASE_URL}/{page_name}")
    page.wait_for_timeout(200)
    # cookie→dict（与 ls/ss 同形）：裸 document.cookie 是 str，循环里 (kv or {}).items()
    # 会 AttributeError——页面只要种了 cookie 整条路线就炸成 case_defect（2026-12-03 修）
    store = page.evaluate(
        "() => ({ls: Object.fromEntries(Object.entries(localStorage)), "
        "ss: Object.fromEntries(Object.entries(sessionStorage)), "
        "ck: Object.fromEntries(document.cookie.split(';')"
        ".filter(function(c){return c.indexOf('=')>=0})"
        ".map(function(c){var i=c.indexOf('=');"
        "return [c.slice(0,i).trim(), c.slice(i+1)]}))})")
    ctx.close()
    hits = []
    for bucket, kv in store.items():
        for k, v in (kv or {}).items():
            if SENSITIVE.search(str(k)) or SENSITIVE.search(str(v)):
                # 值脱敏：只记词命中形态不记原值
                hits.append(f"{bucket}.{k} 命中敏感词（值形态脱敏）")
    assert hits == [], (
        f"敏感信息明文落存储：{hits[:4]}（{page_name}）"
        "——存储层敏感词词表法（C1 线索口径，人工复核定性）")
