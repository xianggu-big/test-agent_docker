"""UI 交互幂等路线（期 A2，2026-11-09）：单击/双击/快速三连击 + 状态不变量 oracle。

oracle 语义（不依赖 LLM 判定）：对目标交互元素，**首次交互后的页面状态计数**是
合法基线，其后的重复触发（双击/三连击）不得再改变该计数——变了=重复提交缺陷
（product_defect 证人，沿用 attribution 三分类，不新造 taxonomy）。

统一结果 schema（期 A 纪律④）：容器内渲染 pytest+playwright 脚本执行，junitxml
为权威判定，结果经 merge 转 pytest 风格文本（evaluate/attribution 直接吃），
逐用例行 origin=generated 落 test_case_results（2026-12-03 修：表 CHECK 只许 generated/repo，旧值 ai 落库即炸 IntegrityError——3042 实锤）——与 ui_assert 同构，不各写一套解析。

案例来源（期 A 最小闭环，确定性优先）：extract_idem_candidates 直接解析 HTML——
button/input[type=submit]/onclick 链接 + 邻近列表容器（table/ul/ol）——零 LLM
即可为 687 这类纯静态页产候选；LLM 精修留任务卡 3。
"""
import base64
import json
import re
from pathlib import Path

from .routes import extract_route_features

_BTN_RE = re.compile(
    r"<button\b[^>]*>(.*?)</button>|<input[^>]+type=[\"'](submit|button)[\"'][^>]*>", re.I | re.S)
_ID_RE = re.compile(r"id=[\"']([\w\-]+)[\"']", re.I)
_LIST_RE = re.compile(r"<(table|ul|ol)\b[^>]*id=[\"']([\w\-]+)[\"']", re.I)
_ROW_RE = re.compile(r"<tr\b|<li\b", re.I)


def extract_idem_candidates(ws: str | Path, max_cases: int = 3) -> list[dict]:
    """确定性提取交互幂等候选：HTML 里可点击元素 + 邻近计数容器。
    优先带 id 的 button 与带 id 的列表/表格容器（selector 三形态的 id 形态最稳）。"""
    ws = Path(ws)
    cases: list[dict] = []
    for p in sorted(ws.rglob("*.htm*")):
        if any(part in (".git", "node_modules", "vendor") for part in p.relative_to(ws).parts):
            continue
        try:
            html = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        lists = [(m.group(1), m.group(2)) for m in _LIST_RE.finditer(html)]
        for m in _BTN_RE.finditer(html):
            tag = m.group(0)
            # 2026-12-03 误报闸防翻（三包装配验收前置）：提交控件不进幂等候选——
            # 点击 submit=表单提交/页面重载，"首击状态必须变化"的 oracle 对其无意义，
            # 干净表单页会整格误报。两个标本靶场（ui-idem-defect/ui-spa-nav）均为
            # 裸 <button>（非 type=submit），不受影响
            if re.search(r"type\s*=\s*[\"']submit[\"']", tag, re.I):
                continue
            idm = _ID_RE.search(tag)
            if not idm:
                continue                      # v1 只取带 id 的按钮（定位稳定性）
            btn_id = idm.group(1)
            # 计数容器：全文最近的带 id 列表/表格（常在按钮之前或之后）；无则文本长度兜底
            lm = _LIST_RE.search(html)
            count_sel = f"{lm.group(2)}" if lm else ""
            label = re.sub(r"<[^>]+>", "", m.group(1) or "").strip()[:20] or btn_id
            cases.append({
                "name": f"test_交互幂等_{p.stem}_{btn_id}",
                "page": p.name,
                "selector": {"spec": ["id", btn_id], "label": label},
                "count_selector": count_sel,
                "count_kind": "rows" if lm else "text_len",
            })
            if len(cases) >= max_cases:
                return cases
    return cases


def render_idem_script(cases: list[dict], base_url: str, evid_dir: str,
                       junit_path: str, variant: str = "v1",
                       db_info: dict | None = None) -> str:
    """渲染容器内执行的 pytest+playwright 幂等脚本（与 ui_assert 同构；junit 权威）。

    v1（默认）：单击/双击/三连击 + 状态不变量，逐字节保留。
    v2（B3，旗标 MTA_UI_IDEM_B3）：①dblclick vs 两次独立 click 对照（有的实现只防
    一形态）②连点 N 次（click_count=5）③db_info（服务型+sqlite 家族）时串后端
    核对——点击后端记录应只 +1 条（A1 db_combo 探测复用）；静态页 file:// 如实不注入。"""
    b64 = base64.b64encode(json.dumps(cases, ensure_ascii=False).encode("utf-8")).decode()
    v2 = variant == "v2"
    serve_db = bool(v2 and db_info and db_info.get("db_file") and db_info.get("table")
                    and not base_url.startswith("file://"))
    db_helper = ""
    if serve_db:
        db_helper = f'''

import sqlite3 as _sqlite3
_DB_CONN = _sqlite3.connect({json.dumps(db_info["db_file"])}, timeout=5)


def _db_count():
    return _DB_CONN.execute("SELECT COUNT(*) FROM {db_info['table']}").fetchone()[0]
'''
    two_sep_block = ""
    if v2:
        two_sep_block = '''    elif kind == "two_separate":
        el.click()
        page.wait_for_timeout(80)
        el.click()
    else:
        el.click(click_count=5)
'''
    else:
        two_sep_block = '''    else:
        el.click(click_count=3)
'''
    extra_assert = ""
    if v2:
        extra_assert = '''    _click(page, case, "two_separate")
    after3b = _count(page, case)
    ctx.close()
    assert after2 == after1, (
        f"双击后计数变化：{after1} → {after2}（重复提交缺陷，oracle=状态不变量）")
    assert after3 == after1, (
        f"五连击后计数变化：{after1} → {after3}（重复提交缺陷，oracle=状态不变量）")
    assert after3b == after1, (
        f"两次独立单击后计数变化：{after1} → {after3b}"
        "（重复提交缺陷：只防 dblclick 不防快速两次 click，oracle=状态不变量）")
'''
    else:
        extra_assert = '''    ctx.close()
    assert after2 == after1, (
        f"双击后计数变化：{after1} → {after2}（重复提交缺陷，oracle=状态不变量）")
    assert after3 == after1, (
        f"三连击后计数变化：{after1} → {after3}（重复提交缺陷，oracle=状态不变量）")
'''
    db_pre = ""
    if serve_db:
        db_pre = '''    _c0 = _db_count()      # B3×A1 组合：点击前基线（前端计数可骗，落库行数是真幂等证据）
'''
        extra_assert = extra_assert.replace("    ctx.close()", 
            "    assert _db_count() == _c0 + 1   # db 组合断言[后端只 +1 条]\n    ctx.close()")
    return f'''# UI 交互幂等（ui_idempotency 渲染 variant={variant}；oracle=状态不变量，不依赖 LLM 判定）
import base64, json, os, time
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = {json.dumps(base_url, ensure_ascii=False)}
EVID = {json.dumps(evid_dir, ensure_ascii=False)}
CASES = json.loads(base64.b64decode("{b64}").decode("utf-8"))
{db_helper}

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
{two_sep_block}    page.wait_for_timeout(120)      # 等 DOM 稳定（静态页无网络等待）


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
    page.goto(f"{{BASE_URL}}/{{case['page']}}")
    page.wait_for_timeout(150)
    base = _count(page, case)
{db_pre}    _click(page, case, "single")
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
    _click(page, case, "triple" if not {repr(v2)} else "five")
    after3 = _count(page, case)
{extra_assert}'''


def run_idempotency(api_key: str, args: dict, task_id: int, runner) -> str:
    """路线执行入口（对齐 skill 契约）：确定性提取候选 → 渲染脚本 → playwright 容器
    真跑 → junitxml 权威判定 → pytest 风格文本（evaluate/attribution 直接吃）。

    结果 schema 对齐（期 A 纪律④）：与 ui_assert 同构（容器内 pytest+junit 权威），
    产出 pytest 计数文本，evaluate/attribution 零新增解析。静态页 file:// 打开，
    无需起服务——687 这类纯 HTML 项目因此有了执行出口。"""
    ws = Path(args["workspace"])
    cases = extract_idem_candidates(ws)
    if not cases:
        return json.dumps({"generated": 0,
                           "reason": "未发现可提取的交互幂等候选（无带 id 的可点击元素）"},
                          ensure_ascii=False)
    # 静态页 file:// 直接打开（容器内 /work 挂载）；有服务型页面留任务卡 3
    # B3（旗标默认关）：v2=dblclick vs 两次独立 click 对照+连点 5 次；db_info 只吃
    # args 显式传入（页面按钮→后端表无确定性映射，猜表名=误报，fail-open 不猜）
    from .. import config
    variant = "v2" if config.UI_IDEM_B3_ENABLED else "v1"
    script = render_idem_script(cases, "file:///work", "/tmp/idem_evid",
                                "/tmp/idem_junit.xml", variant=variant,
                                db_info=args.get("db_info"))
    container = runner.ensure_container("mta-test:playwright", f"mta-ui-{task_id}", fresh=True)
    runner.copy_dir_into(container, ws)
    script_name = "test_idem_r1.py"
    runner.exec_in(container, ["sh", "-c",
                               f"cat > /work/{script_name} << 'MTA_IDEM_EOF'\n"
                               f"{script}\nMTA_IDEM_EOF"],
                   timeout_s=20, workdir="/")
    r = runner.exec_in(container,
                       ["sh", "-c",
                        f"cd /work && python3 -m pytest {script_name} -q --tb=short "
                        f"--junitxml=/tmp/idem_junit.xml 2>&1 | tail -30; "
                        f"echo '=== JUNIT ==='; cat /tmp/idem_junit.xml 2>/dev/null"],
                       timeout_s=420, workdir="/work")
    junit = ""
    if "=== JUNIT ===" in (r.stdout or ""):
        junit = r.stdout.split("=== JUNIT ===", 1)[1]
    # 容器即弃（2026-11-15 闲时找bug）：证据已在 stdout（文本+junit），不回收则每轮
    # 遗留一个含 chromium 的常驻容器；中途崩溃残留由服务重启清扫兜底（已覆盖 mta-ui-）
    try:
        container.remove(force=True)
    except Exception:  # noqa: BLE001 —— 回收失败不影响结果产出（留待重启清扫）
        pass
    # 输出统一为 pytest 风格文本：evaluate/attribution 契约（期 A 纪律④，junit 权威）
    ok_lines, fail_lines, skip_lines, rows = [], [], [], []
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(junit.strip())
        for tc in root.iter("testcase"):
            name = tc.get("name") or ""
            nodeid = tc.get("classname", "") + "::" + name
            if tc.find("failure") is not None:
                msg = (tc.find("failure").text or "")[:200]
                fail_lines.append(f"FAILED {nodeid} - {msg}")
                rows.append({"nodeid": nodeid, "name": name, "status": "failed",
                             "duration_ms": None, "message": msg, "origin": "generated"})
            elif tc.find("error") is not None:
                msg = (tc.find("error").text or "")[:200]
                fail_lines.append(f"ERROR {nodeid} - {msg}")
                rows.append({"nodeid": nodeid, "name": name, "status": "error",
                             "duration_ms": None, "message": msg, "origin": "generated"})
            elif tc.find("skipped") is not None:
                # 2026-12-03 Q10（偏离任务卡"B3 保持不动"：不重构容器段，只修假通过——
                # skip 落 else 记 PASSED=漏报方向，两向不许口径优先）：如实记 skipped，
                # 不计入 executed/pass/failed（挂 fail_lines 会让 failed 虚高→反向误报）
                msg = (tc.find("skipped").get("message") or "")[:200]
                skip_lines.append(f"SKIPPED {nodeid} - {msg}")
                rows.append({"nodeid": nodeid, "name": name, "status": "skipped",
                             "duration_ms": None, "message": msg, "origin": "generated"})
            else:
                ok_lines.append(f"PASSED {nodeid}")
                rows.append({"nodeid": nodeid, "name": name, "status": "passed",
                             "duration_ms": None, "message": "", "origin": "generated"})
    except ET.ParseError:
        return json.dumps({"generated": len(cases), "executed": 0,
                           "reason": "junit 不可解析（执行环境异常，诚实留痕）",
                           "raw_tail": (r.stdout or "")[-300:]}, ensure_ascii=False)
    lines = ["=========================== short test summary info ==========================="]
    lines.extend(fail_lines + skip_lines + ok_lines)
    passed, failed = len(ok_lines), len(fail_lines)
    lines.append(f"=========================== {passed} passed, {failed} failed, "
                 f"{len(skip_lines)} skipped ===========================")
    return json.dumps({"generated": len(cases), "executed": passed + failed,
                       "passed": passed, "failed": failed, "rows": rows,
                       "summary_text": "\n".join(lines)}, ensure_ascii=False)
