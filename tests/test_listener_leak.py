# -*- coding: utf-8 -*-
"""C2 监听器泄漏检测（MTA_LISTENER_LEAK 默认开 默认关）单测——必测清单卡 §三包C·C2。"""
import ast

from test_agent import config
from test_agent.skills.listener_leak import render_leak_script
from test_agent.skills.network_routes import discover_pages


def test_旗标默认开():
    assert config.LISTENER_LEAK_ENABLED is True


def test_页面发现复用(tmp_path):
    (tmp_path / "x.html").write_text("<p>x</p>", encoding="utf-8")
    assert discover_pages(tmp_path) == ["x.html"]


def test_渲染可编译含CDP计数():
    code = render_leak_script(["index.html"], "file:///work", "/l.xml")
    ast.parse(code)
    assert "getEventListeners" in code
    assert "new_cdp_session" in code
    assert "N_ENTER = 5" in code                      # 进出 N 次默认 5


def test_增量口径():
    code = render_leak_script(["i.html"], "file:///work", "/l.xml", enter_times=3)
    assert "N_ENTER = 3" in code
    assert "净增" in code                              # 只看增量（内建基线不计）


def test_采样防抖():
    code = render_leak_script(["i.html"], "file:///work", "/l.xml")
    assert "for _ in range(3)" in code                 # 三次采样取 max
