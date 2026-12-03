# -*- coding: utf-8 -*-
"""B1 表单交互路线（MTA_FORM_ROUTES 默认开 默认关）单测——必测清单卡 §三包B·B1。

等价类模板四形态：必填缺失/长度越界/格式（email|url）/pattern 违背；无约束字段
不生成（fail-open）；断言双通道（原生 validationMessage 或页面提示变化）。
"""
import ast

from test_agent import config
from test_agent.skills.form_routes import extract_form_fields, render_form_script


def _write_fixture(tmp_path):
    (tmp_path / "signup.html").write_text(
        '<form id="signup"><input id="user" required maxlength="8">'
        '<input id="mail" type="email" required>'
        '<input id="free" type="text">'
        '<input id="zip" pattern="\\d{6}">'
        "<button type=\"submit\">ok</button></form>", encoding="utf-8")
    return tmp_path


def test_旗标默认开():
    assert config.FORM_ROUTES_ENABLED is True


def test_提取四形态(tmp_path):
    cases = extract_form_fields(_write_fixture(tmp_path))
    kinds = {c["kind"] for c in cases}
    assert {"required", "maxlength", "format", "pattern"} <= kinds
    fields = {c["field"] for c in cases}
    assert "user" in fields and "mail" in fields
    assert "free" not in fields                      # 无约束字段不生成


def test_长度越界值超maxlength(tmp_path):
    cases = extract_form_fields(_write_fixture(tmp_path))
    ml = next(c for c in cases if c["kind"] == "maxlength" and c["field"] == "user")
    assert len(ml["fill_value"]) == 9                # maxlength 8 + 1


def test_无表单页面_空(tmp_path):
    (tmp_path / "plain.html").write_text("<p>no form</p>", encoding="utf-8")
    assert extract_form_fields(tmp_path) == []


def test_渲染可编译且含双通道断言(tmp_path):
    cases = extract_form_fields(_write_fixture(tmp_path))
    code = render_form_script(cases, "file:///work", "/tmp/f.xml")
    ast.parse(code)
    assert "validationMessage" in code
    assert "pytest.mark.parametrize" in code


def test_封顶max_cases(tmp_path):
    p = _write_fixture(tmp_path)
    (p / "b.html").write_text(
        '<form id="f"><input id="a" required><input id="b" required>'
        '<input id="c" required><input id="d" required>'
        '<input id="e" required><input id="g" required>'
        "<input id=\"h\" required></form>", encoding="utf-8")
    assert len(extract_form_fields(p, max_cases=6)) <= 6


def test_maxlength用例携带max_渲染走截断断言(tmp_path):
    """2026-12-03 误报闸防翻：maxlength 的浏览器正确形态=静默截断（无校验消息），
    照"校验提示"断言会在正确页面报缺陷——oracle 改为"约束生效：value 只留 max 个"。"""
    cases = extract_form_fields(_write_fixture(tmp_path))
    ml = [c for c in cases if c["kind"] == "maxlength"]
    assert ml and all(c["max"] == 8 for c in ml)          # fixture maxlength=8
    code = render_form_script(cases, "file:///work", "/tmp/f.xml")
    assert "input_value" in code                          # 截断断言分支
    assert 'case["kind"] == "maxlength"' in code          # 按 kind 分流
