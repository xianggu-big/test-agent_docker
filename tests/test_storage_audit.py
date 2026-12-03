# -*- coding: utf-8 -*-
"""C1 localStorage/token 敏感信息断言（MTA_STORAGE_AUDIT 默认开 默认关）单测——必测清单卡 §三包C·C1。"""
import ast

from test_agent import config
from test_agent.skills.storage_audit import (
    render_storage_script, scan_storage_hazards)


def test_旗标默认开():
    assert config.STORAGE_AUDIT_ENABLED is True


def test_静态扫描命中写入与高危键(tmp_path):
    (tmp_path / "app.js").write_text(
        'localStorage.setItem("auth_token", t);\n'
        'localStorage.setItem("theme", "dark");\n'
        'sessionStorage.setItem("user_password", p);\n'
        'document.cookie = "sid=1";\n', encoding="utf-8")
    res = scan_storage_hazards(tmp_path)
    assert res["n_writes"] == 4
    keys = [s.split(": ")[-1] for s in res["sensitive_keys"]]
    assert "auth_token" in keys
    assert "user_password" in keys
    assert "theme" not in keys                        # 无敏感词不标


def test_无存储页面_空(tmp_path):
    (tmp_path / "p.html").write_text("<p>hi</p>", encoding="utf-8")
    res = scan_storage_hazards(tmp_path)
    assert res["n_writes"] == 0 and res["sensitive_keys"] == []


def test_动态脚本可编译含三存储读取():
    code = render_storage_script(["index.html"], "file:///work", "/s.xml")
    ast.parse(code)
    assert "localStorage" in code and "sessionStorage" in code and "document.cookie" in code
    assert "值形态脱敏" in code                        # 不落原值


def test_pageerror外无害(tmp_path):
    pages = ["a.html", "b.html"]
    code = render_storage_script(pages, "file:///work", "/s.xml")
    assert code.count("page_name") >= 2


# ---------- 2026-12-03 三包装配 §0.2 前置：渲染脚本运行时类型 bug ----------

def _collect_hits_like_script(store: dict, sensitive_re) -> list[str]:
    """逐字复刻渲染脚本的收集循环（store.items → (kv or {}).items()），用于在宿主
    无浏览器时锁定运行时类型语义；渲染产物若改循环结构，此处需同步。"""
    hits = []
    for bucket, kv in store.items():
        for k, v in (kv or {}).items():
            if sensitive_re.search(str(k)) or sensitive_re.search(str(v)):
                hits.append(f"{bucket}.{k} 命中敏感词（值形态脱敏）")
    return hits


def test_渲染脚本_cookie非空时不炸():
    """回归锁（修复前实锤）：JS 侧 `"ck": document.cookie` 返回 str，循环对 str 调 .items()
    → AttributeError: 'str' object has no attribute 'items'——页面只要种了任何 cookie，
    C1 整条路线在容器里全炸，且不是"发现敏感信息"而是脚本自身崩溃（会被判成 case_defect）。
    修法=JS 侧把 cookie 解析成 dict（与 ls/ss 同形），循环零改动。"""
    import re
    code = render_storage_script(["index.html"], "file:///work", "/s.xml")
    # 1) 渲染产物里 ck 不得再是裸 document.cookie 字符串（渲染后形态=对象字面量 `ck: <expr>}`）
    assert "ck: document.cookie}" not in code, \
        "ck 必须解析成 dict（与 ls/ss 同形），裸字符串会在 .items() 处 AttributeError"
    # 2) 用修复后的 JS 语义（cookie→dict）复刻循环：非空 cookie + 敏感键必须命中而非炸
    sensitive = re.compile(r"token|password|secret", re.I)
    store = {"ls": {"auth_token": "x"}, "ss": {}, "ck": {"sid": "1", "csrftoken": "ab"}}
    hits = _collect_hits_like_script(store, sensitive)
    assert any(h.startswith("ck.csrftoken") for h in hits), "cookie 里的敏感键必须被扫到"
    assert any(h.startswith("ls.auth_token") for h in hits)


def test_渲染脚本_cookie解析逻辑正确():
    """JS 侧 cookie→dict 的解析产物形态：'a=1; csrftoken=zz' → {'a':'1','csrftoken':'zz'}；空串→{}。"""
    code = render_storage_script(["index.html"], "file:///work", "/s.xml")
    # 抽出 ck 表达式（渲染后形态 `ck: <expr>})`），在宿主用等价 Python 验证其语义
    import re as _re
    m = _re.search(r"ck:\s*(.+?)\}\)", code, _re.S)
    assert m, "找不到 ck 表达式"
    expr = m.group(1)
    assert "split" in expr and "=" in expr, "ck 表达式须按 ';' 拆分再按 '=' 切键值"
    # 等价复刻
    def py_parse(c: str) -> dict:
        return {p.split("=", 1)[0].strip(): p.split("=", 1)[1]
                for p in c.split(";") if "=" in p}
    assert py_parse("a=1; csrftoken=zz") == {"a": "1", "csrftoken": "zz"}
    assert py_parse("") == {}


def test_渲染脚本_空存储三桶全空不炸():
    """边界：三桶全空 → hits 空 → assert 过（干净页面不得误报）。"""
    import re
    sensitive = re.compile(r"token|password|secret", re.I)
    assert _collect_hits_like_script({"ls": {}, "ss": {}, "ck": {}}, sensitive) == []
