# -*- coding: utf-8 -*-
"""B2 网络条件注入路线（MTA_NETWORK_ROUTES 默认开 默认关）单测——必测清单卡 §三包B·B2。

四态场景：离线/API 拦截/延迟/慢网连点；oracle=不崩（body 在+零 pageerror）+反馈面
如实记录（弱 oracle 不硬断，模板内 or True 保不误报）。
"""
import ast

from test_agent import config
from test_agent.skills.network_routes import discover_pages, render_network_script


def test_旗标默认开():
    assert config.NETWORK_ROUTES_ENABLED is True


def test_页面发现(tmp_path):
    (tmp_path / "a.html").write_text("<p>1</p>", encoding="utf-8")
    (tmp_path / "b.htm").write_text("<p>2</p>", encoding="utf-8")
    (tmp_path / "c.txt").write_text("x", encoding="utf-8")
    pages = discover_pages(tmp_path)
    assert pages == ["a.html", "b.htm"]


def test_渲染四态场景():
    code = render_network_script(["index.html"], "file:///work", "/tmp/n.xml")
    ast.parse(code)
    assert "set_offline" in code                       # 离线
    assert "route.abort()" in code                     # 拦截
    assert "time.sleep(2)" in code                     # 延迟
    assert "click_count=2" in code                     # 慢网连点
    assert code.count("pageerror") >= 3                # 未捕获异常三态监控
    assert "弱 oracle 不硬断" in code                   # 弱面如实声明


def test_api_glob参数化():
    code = render_network_script(["i.html"], "file:///work", "/j.xml",
                                 api_glob="http://127.0.0.1:9000/api/**")
    assert '"http://127.0.0.1:9000/api/**"' in code


def test_file页不reload_http页保留reload语义(tmp_path):
    """3064 冒烟实锤回归锁：file:// 静态页断网 reload 必得浏览器错误页（无 body）=
    结构性误报——文件页渲染不 reload（已加载页稳定即过），http 页保留 reload 语义。"""
    import ast
    cf = render_network_script(["a.html"], "file:///work", "/tmp/x.xml")
    ch = render_network_script(["a.html"], "http://127.0.0.1:9000", "/tmp/x.xml")
    ast.parse(cf)                       # 文件版（空 reload 行）语法合法
    ast.parse(ch)
    assert "page.reload" not in cf
    assert "page.reload" in ch
