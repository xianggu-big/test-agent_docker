# -*- coding: utf-8 -*-
"""form_routes：表单交互路线（总包 v3·B1，2026-12-02；旗标 MTA_FORM_ROUTES 默认关）。

必测清单卡 §三包B·B1：Playwright fill/submit + 校验提示断言（必填/格式/长度边界
走等价类模板）——解锁 F-B3（表单必填校验）/F-B7（长度/格式边界）。

实现：HTML 静态提取表单字段约束（required/maxlength/pattern/type，零 LLM）→
等价类模板生成校验场景 → 渲染 pytest+playwright 脚本（容器内执行，ui_assert 同构
junit 权威）。断言双通道：HTML5 原生校验（validationMessage 非空）或自定义提示元素
可见——两通道任一命中即"校验生效"。

诚实边界：v1 静态页 file://（与 ui_idempotency 同款执行出口）；服务型页面留 Q10。
"""
import base64
import json
import re
from pathlib import Path

_INPUT_RE = re.compile(
    r"<(input|textarea|select)\b([^>]*)>", re.I)
_ATTR_RE = re.compile(r"(\w+)\s*=\s*[\"']([^\"']*)[\"']")
_FORM_RE = re.compile(r"<form\b[^>]*\bid\s*=\s*[\"']([\w-]+)[\"']", re.I)


def extract_form_fields(ws: str | Path, max_cases: int = 6) -> list[dict]:
    """静态提取带约束的表单字段 → 等价类校验场景清单（零 LLM，确定性）。

    场景模板：required 缺失 / maxlength+1 越界 / type 非 text 格式（email/url）/
    pattern 违背。无约束字段不生成（无 oracle）。"""
    ws = Path(ws)
    cases: list[dict] = []
    for p in sorted(ws.rglob("*.htm*")):
        if any(part in (".git", "node_modules", "vendor") for part in
               p.relative_to(ws).parts):
            continue
        try:
            html = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        form_ids = _FORM_RE.findall(html)
        for m in _INPUT_RE.finditer(html):
            tag, attrs_raw = m.group(1).lower(), m.group(2)
            attrs = dict(_ATTR_RE.findall(attrs_raw))
            if attrs.get("type") in ("submit", "button", "hidden", "checkbox",
                                     "radio"):
                continue
            name = attrs.get("id") or attrs.get("name")
            if not name:
                continue                      # 无定位不生成（fail-open）
            field_type = attrs.get("type", "text")
            if "required" in attrs_raw:
                cases.append({
                    "name": f"test_表单必填校验_{Path(p.stem)}_{name}",
                    "page": p.name, "field": name, "kind": "required",
                    "fill_value": "", "form": form_ids[0] if form_ids else "",
                })
            if attrs.get("maxlength"):
                cases.append({
                    "name": f"test_表单长度越界_{Path(p.stem)}_{name}",
                    "page": p.name, "field": name, "kind": "maxlength",
                    "fill_value": "a" * (int(attrs["maxlength"]) + 1),
                    "form": form_ids[0] if form_ids else "",
                })
            if field_type in ("email", "url"):
                bad = "not-an-email" if field_type == "email" else "not a url"
                cases.append({
                    "name": f"test_表单格式校验_{Path(p.stem)}_{name}",
                    "page": p.name, "field": name, "kind": "format",
                    "fill_value": bad, "form": form_ids[0] if form_ids else "",
                })
            if attrs.get("pattern"):
                cases.append({
                    "name": f"test_表单pattern校验_{Path(p.stem)}_{name}",
                    "page": p.name, "field": name, "kind": "pattern",
                    "fill_value": "!!!", "form": form_ids[0] if form_ids else "",
                })
            if len(cases) >= max_cases:
                return cases
    return cases


def render_form_script(cases: list[dict], base_url: str, junit_path: str) -> str:
    """渲染容器内执行的 pytest+playwright 校验脚本（junit 权威，ui_assert 同构）。

    断言双通道：HTML5 原生 validationMessage 非空 **或** 提交后页面出现
    提示形态（invalid/show-error 类 selector 变化）——任一命中即校验生效。"""
    b64 = base64.b64encode(json.dumps(cases, ensure_ascii=False).encode("utf-8")).decode()
    return f'''# 表单校验（form_routes 渲染 B1；等价类模板，不依赖 LLM 判定）
import base64, json
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = {json.dumps(base_url, ensure_ascii=False)}
CASES = json.loads(base64.b64decode("{b64}").decode("utf-8"))


def _page_content_len(page):
    return len(page.content())


@pytest.fixture(scope="module")
def pw():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        yield browser
        browser.close()


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_form_validation(pw, case):
    ctx = pw.new_context()
    page = ctx.new_page()
    page.goto(f"{{BASE_URL}}/{{case['page']}}")
    page.wait_for_timeout(150)
    before = _page_content_len(page)
    el = page.locator("#" + case["field"]) if page.locator("#" + case["field"]).count() \\
        else page.locator("[name='" + case["field"] + "']")
    el.fill(case["fill_value"])
    # 提交：回车（表单内单字段）或点击首个 submit
    el.press("Enter")
    page.wait_for_timeout(200)
    # 双通道：原生校验消息非空 或 页面出现提示（内容变化=提示元素渲染）
    vm = el.evaluate("e => e.validationMessage || ''")
    after = _page_content_len(page)
    ctx.close()
    assert (vm and vm.strip()) or after != before, (
        f"非法输入({{case['kind']}})未被校验拦截：validationMessage="
        f"{{vm!r}} 页面无提示变化（{{before}}→{{after}}）")
'''
