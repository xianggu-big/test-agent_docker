# -*- coding: utf-8 -*-
"""C3 static_scan 安全规则扩展（F-W3 XSS 汇点 / B-B10 SQL 拼接）单测——必测清单卡 §三包C·C3。

静态模式定位="线索"不是"缺陷"（模块头口径）：命中=测试设计聚焦面。正反例锁定：
正例命中、误报面（参数化 SQL/DOMPurify/textContent）不命中。
"""
from pathlib import Path

from test_agent.skills.static_scan import _RISK_PATTERNS, scan_workspace

XSS_POS = [
    "el.innerHTML = userInput;",
    "node.outerHTML = tpl;",
    "<div dangerouslySetInnerHTML={{__html: raw}} />",
    "<p v-html=\"comment\"></p>",
    "document.write(location.hash);",
]
XSS_NEG = [
    "el.textContent = userInput;",            # 安全替代
    "DOMPurify.sanitize(raw);",               # 消毒库
    "el.innerHTML = '';",                     # 清空（仍命中赋值形态——如实记线索，不算误报面）
]
SQL_POS = [
    "q = \"SELECT * FROM users WHERE id='\" + uid + \"'\";",
    "cur.execute(f\"SELECT * FROM t WHERE u={name}\")",
    "db.execute(\"INSERT INTO t VALUES('\" + v + \"')\")",
]
SQL_NEG = [
    "cur.execute(\"SELECT * FROM t WHERE id=?\", (uid,))",   # 参数化=安全
    "cur.execute('SELECT 1')",                               # 无拼接
    "rows = conn.execute(stmt, params)",                     # 变量传递
]


def _pattern_hits(line: str) -> list[str]:
    return [name for name, rx in _RISK_PATTERNS if rx.search(line)]


def test_xss正例全命中():
    for ln in XSS_POS:
        assert _pattern_hits(ln), f"未命中：{ln}"


def test_sql正例全命中():
    for ln in SQL_POS:
        assert _pattern_hits(ln), f"未命中：{ln}"


def test_sql反例不误报():
    for ln in SQL_NEG:
        hits = _pattern_hits(ln)
        assert not any("SQL" in h for h in hits), f"误报：{ln} → {hits}"


def test_workspace级扫描命中(tmp_path):
    (tmp_path / "app.js").write_text(
        "el.innerHTML = location.hash;\n"
        "const q = \"SELECT * FROM t WHERE a='\" + x + \"'\";\n", encoding="utf-8")
    res = scan_workspace(tmp_path)
    blob = str(res)
    assert "XSS 汇点 innerHTML" in blob
    assert "SQL 拼接" in blob


def test_既有规则零变化():
    names = [n for n, _ in _RISK_PATTERNS]
    assert "裸 sleep（时序依赖嫌疑）" in names          # 既有成员不丢
    assert len(names) == 9                             # 1 旧 + 8 新


def test_html家族入扫描白名单_纯HTML项目XSS汇点可命中(tmp_path):
    """2026-12-03 三包装配执行时修正：.html/.htm/.vue 此前不在扫描白名单——C3 XSS
    汇点规则对纯 HTML 项目永不命中（规则空转）。纯 HTML 汇点页必须被扫出。"""
    (tmp_path / "page.html").write_text(
        "<script>document.getElementById('out').innerHTML = location.hash;</script>",
        encoding="utf-8")
    res = scan_workspace(tmp_path)
    assert res["files"] == 1
    assert "XSS 汇点 innerHTML" in str(res["risk_lines"])
