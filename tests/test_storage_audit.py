# -*- coding: utf-8 -*-
"""C1 localStorage/token 敏感信息断言（MTA_STORAGE_AUDIT 默认关）单测——必测清单卡 §三包C·C1。"""
import ast

from test_agent import config
from test_agent.skills.storage_audit import (
    render_storage_script, scan_storage_hazards)


def test_旗标默认关():
    assert config.STORAGE_AUDIT_ENABLED is False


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
