# -*- coding: utf-8 -*-
"""B4 路由导航路线（MTA_NAVIGATION_ROUTES 默认开 默认关）单测——必测清单卡 §三包B·B4。"""
import ast
from pathlib import Path

from test_agent import config
from test_agent.skills.navigation_routes import NAV_VIEWS, render_navigation_script

SPA = Path(__file__).resolve().parent.parent / "data" / "demo" / "ui-spa-nav" / "index.html"


def test_旗标默认开():
    assert config.NAVIGATION_ROUTES_ENABLED is True


def test_SPA靶场存在且四视图齐():
    html = SPA.read_text(encoding="utf-8")
    assert "hashchange" in html
    assert all(v in html for v in NAV_VIEWS)          # vHome/vList/vDetail/v404


def test_渲染四场景():
    code = render_navigation_script("index.html", "file:///work", "/nav.xml")
    ast.parse(code)
    assert "def test_hash_navigation" in code
    assert "def test_history_back" in code
    assert "def test_deep_link" in code
    assert "def test_unknown_route_404" in code
    assert "go_back" in code
    assert "pageerror" in code                        # 404 场景异常监控

