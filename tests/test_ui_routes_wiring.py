# -*- coding: utf-8 -*-
"""三包装配 §0.2 五件接线（2026-12-03）测试锁——必测清单卡 §三包B/C。

锁四件事：
1) 五条路线注册+旗标门（默认关=剔除且理由可审计；开=前置决定可选）；
2) has_storage_write 特征提取（C1 前置，html 内联 + js 家族文件两形态）；
3) run_* 包装器走共享执行段（fake runner 零容器）：schema 对齐 run_idempotency、
   origin=generated、容器名/镜像/即弃语义；
4) UI_ROUTE_SKILLS 映射一致 + 聚合纯函数（前缀防撞、失败不阻断）。
"""
import importlib
import json
import types

import pytest

from test_agent.skills.routes import (ROUTES, UI_EXEC_ROUTE_IDS,
                                      UI_ROUTE_SKILLS, extract_route_features,
                                      route_plan)

_UI_FLAGS = {"form_routes": True, "network_routes": True, "navigation_routes": True,
             "storage_audit": True, "listener_leak": True}
_UI_HTML = {"language": "unknown", "py": 0, "js": 0, "html": 2, "proto": 0, "sql": 0,
            "has_forms": True, "has_interactive": True, "has_storage_write": True,
            "has_http_framework": False, "has_package_json": False, "has_go_mod": False}


# ---------- 1) 路线注册 + 旗标门 ----------

def test_五件路线_默认旗标关_剔除可审计():
    plan = route_plan("x", _UI_HTML)
    for rid, env in (("ui_form_routes", "MTA_FORM_ROUTES"),
                     ("ui_network_routes", "MTA_NETWORK_ROUTES"),
                     ("ui_navigation_routes", "MTA_NAVIGATION_ROUTES"),
                     ("ui_storage_audit", "MTA_STORAGE_AUDIT"),
                     ("ui_listener_leak", "MTA_LISTENER_LEAK")):
        row = next(r for r in plan["routes"] if r["route_id"] == rid)
        assert row["selected"] is False and env in row["reason"], rid


def test_五件路线_旗标开_前置决定可选():
    ids = route_plan("x", _UI_HTML, flags=_UI_FLAGS)["selected_ids"]
    assert {"ui_form_routes", "ui_network_routes", "ui_navigation_routes",
            "ui_storage_audit", "ui_listener_leak"} <= set(ids)
    # 导航前置=交互信号（2026-12-03 修正：多页前置与单文件 hash-SPA 靶场矛盾，
    # SPA 形态匹配下沉到包装器）——无交互剔除可审计
    plan2 = route_plan("x", dict(_UI_HTML, has_interactive=False), flags=_UI_FLAGS)
    row = next(r for r in plan2["routes"] if r["route_id"] == "ui_navigation_routes")
    assert row["selected"] is False and "has_interactive" in row["reason"]
    # C1 需存储写入面：无写入剔除可审计
    plan3 = route_plan("x", dict(_UI_HTML, has_storage_write=False), flags=_UI_FLAGS)
    row3 = next(r for r in plan3["routes"] if r["route_id"] == "ui_storage_audit")
    assert row3["selected"] is False and "has_storage_write" in row3["reason"]


def test_UI_ROUTE_SKILLS_键与路线表一致():
    ids = {r.id for r in ROUTES}
    assert set(UI_ROUTE_SKILLS) <= ids
    assert set(UI_EXEC_ROUTE_IDS) == set(UI_ROUTE_SKILLS)
    assert "ui_interaction_idempotency" in UI_ROUTE_SKILLS   # 期 A 路线并入同一聚合面


# ---------- 2) has_storage_write 特征提取 ----------

def test_存储写入特征_html内联(tmp_path):
    (tmp_path / "a.html").write_text(
        "<script>localStorage.setItem('token','x')</script>", encoding="utf-8")
    f = extract_route_features(tmp_path)
    assert f["has_storage_write"] is True and f["html"] == 1


def test_存储写入特征_js家族三形态(tmp_path):
    (tmp_path / "app.js").write_text("sessionStorage.setItem('k', v)", encoding="utf-8")
    assert extract_route_features(tmp_path)["has_storage_write"] is True
    (tmp_path / "n").mkdir()
    assert extract_route_features(tmp_path / "n")["has_storage_write"] is False  # 空项目
    (tmp_path / "cookie.js").write_text("document.cookie = 'a=1'", encoding="utf-8")
    assert extract_route_features(tmp_path / "n")["has_storage_write"] is False  # 干净目录
    (tmp_path / "n" / "c.ts").write_text("const v = document.cookie =", encoding="utf-8")
    assert extract_route_features(tmp_path / "n")["has_storage_write"] is True


# ---------- 3) run_* 包装器（fake runner 零容器） ----------

class _FakeContainer:
    def __init__(self):
        self.removed = False

    def remove(self, force=True):
        self.removed = True


class _FakeRunner:
    def __init__(self, junit: str):
        self.junit = junit
        self.cmds = []
        self.container = _FakeContainer()

    def ensure_container(self, image, name, fresh=False):
        self.image, self.name, self.fresh = image, name, fresh
        return self.container

    def copy_dir_into(self, container, ws):
        self.copied = str(ws)

    def exec_in(self, container, cmd, timeout_s=0, workdir=""):
        self.cmds.append((cmd, timeout_s, workdir))
        return types.SimpleNamespace(stdout="=== JUNIT ===\n" + self.junit)


def _junit(classname="test_x", name="case_1", fail=False):
    child = ('<failure message="m">assert text</failure>' if fail else "")
    return ('<?xml version="1.0"?><testsuite tests="1" failures="0">'
            f'<testcase classname="{classname}" name="{name}">{child}</testcase>'
            "</testsuite>")


def test_run_form_routes_走共享执行段(tmp_path):
    (tmp_path / "signup.html").write_text(
        '<form id="f"><input id="u" required></form>', encoding="utf-8")
    runner = _FakeRunner(_junit())
    from test_agent.skills.form_routes import run_form_routes
    out = json.loads(run_form_routes("", {"workspace": str(tmp_path)}, 42, runner))
    assert runner.image == "mta-test:playwright" and runner.fresh is True
    assert runner.name.startswith("mta-ui-")
    assert runner.container.removed is True                  # 容器即弃
    write_cmd = " ".join(runner.cmds[0][0])
    pytest_cmd = " ".join(runner.cmds[1][0])
    assert "test_form_routes_r1.py" in write_cmd and "test_form_validation" in write_cmd
    assert "--junitxml" in pytest_cmd
    assert out["generated"] >= 1 and out["executed"] == 1 and out["passed"] == 1
    assert out["rows"][0]["origin"] == "generated"


def test_run_form_routes_失败行进rows与summary(tmp_path):
    (tmp_path / "signup.html").write_text(
        '<form id="f"><input id="u" required></form>', encoding="utf-8")
    runner = _FakeRunner(_junit(fail=True))
    from test_agent.skills.form_routes import run_form_routes
    out = json.loads(run_form_routes("", {"workspace": str(tmp_path)}, 1, runner))
    assert out["failed"] == 1 and "FAILED" in out["summary_text"]
    assert out["rows"][0]["status"] == "failed"


def test_run_form_routes_无约束字段_诚实零产出(tmp_path):
    (tmp_path / "p.html").write_text("<p>x</p>", encoding="utf-8")
    from test_agent.skills.form_routes import run_form_routes
    out = json.loads(run_form_routes("", {"workspace": str(tmp_path)}, 1, _FakeRunner("")))
    assert out["generated"] == 0 and "reason" in out


_SPA_HTML = ('<div id=vHome></div><div id=vList></div><div id=vDetail></div>'
             '<div id=v404></div><button id=navList></button><button id=navHome></button>'
             "<button id=navDetail></button>")


@pytest.mark.parametrize("mod,fn,html,marker,pages", [
    ("network_routes", "run_network_routes",
     '<button id=b onclick="f()">go</button>', "test_offline", 1),
    ("navigation_routes", "run_navigation_routes", _SPA_HTML, "test_hash_navigation", 2),
    ("storage_audit", "run_storage_audit",
     "<script>document.cookie = 'a=1'</script>", "test_no_sensitive_storage", 1),
    ("listener_leak", "run_listener_leak",
     "<button id=b>go</button>", "test_no_listener_leak", 1),
])
def test_包装器共享段(tmp_path, mod, fn, html, marker, pages):
    for i in range(pages):
        name = "index.html" if i == 0 else f"page{i}.html"
        (tmp_path / name).write_text(html, encoding="utf-8")
    runner = _FakeRunner(_junit())
    run = getattr(importlib.import_module(f"test_agent.skills.{mod}"), fn)
    out = json.loads(run("", {"workspace": str(tmp_path)}, 9, runner))
    write_cmd = " ".join(runner.cmds[0][0])
    assert marker in write_cmd, f"{fn} 渲染脚本缺场景函数 {marker}"
    assert out["executed"] >= 1 and out["rows"][0]["origin"] == "generated"
    assert runner.container.removed is True


def test_run_navigation_routes_非SPA形态_诚实零产出(tmp_path):
    (tmp_path / "index.html").write_text("<button id=x>普通页</button>", encoding="utf-8")
    from test_agent.skills.navigation_routes import run_navigation_routes
    out = json.loads(run_navigation_routes("", {"workspace": str(tmp_path)}, 7,
                                           _FakeRunner(_junit())))
    assert out["generated"] == 0 and "navList" in out["reason"] or "hash-SPA" in out["reason"]


def test_run_navigation_routes_每页一脚本(tmp_path):
    for n in ("a", "b"):
        (tmp_path / f"{n}.html").write_text(_SPA_HTML, encoding="utf-8")
    runner = _FakeRunner(_junit())
    from test_agent.skills.navigation_routes import run_navigation_routes
    out = json.loads(run_navigation_routes("", {"workspace": str(tmp_path)}, 7, runner))
    pytest_cmds = [" ".join(c[0]) for c in runner.cmds[1::2]]   # write,pytest 交替
    assert len(pytest_cmds) == 2                                # 每页一次 pytest
    assert out["generated"] == 2 and out["executed"] == 2


# ---------- 4) 聚合纯函数 ----------

def test_聚合纯函数_前缀防撞与失败不阻断():
    from test_agent.graph.nodes import _aggregate_ui_results
    agg = _aggregate_ui_results([
        ("ui_form_routes", {"executed": 2, "passed": 1, "failed": 1,
                            "rows": [{"nodeid": "a::t1", "name": "t1",
                                      "status": "passed", "origin": "generated"},
                                     {"nodeid": "a::t2", "name": "t2",
                                      "status": "failed", "origin": "generated"}]}),
        ("ui_listener_leak", {"reason": "junit 不可解析"}),
    ])
    assert agg["executed"] == 2 and agg["passed"] == 1 and agg["failed"] == 1
    assert agg["rows"][0]["nodeid"] == "ui_form_routes::a::t1"
    assert any("未产出" in p for p in agg["parts"])


# ---------- 5) 模块级聚合分发（3063 冒烟 UnboundLocalError 回归锁） ----------

def test_UI聚合分发模块级_全链(tmp_path, monkeypatch):
    """3063 冒烟实锤：分发原在 static_draft closure 里且 UI_ROUTE_SKILLS 先用后
    import=UnboundLocalError（五件接线第一次真机就炸）——抽模块级后锁行为：
    前缀 rows 落库 / 失败→stop / 全未产出→None 回退。"""
    from test_agent import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    from test_agent.store import db
    db.init_db()
    conn = db.get_conn()
    # store_case_results 有 task 外键——补最小 user/project/task 行
    uid = conn.execute("INSERT INTO users(username,password_hash,role) "
                       "VALUES('t','x','developer')").lastrowid
    pid = conn.execute("INSERT INTO projects(user_id,repo_url,name) "
                       "VALUES(?,'r','n')", (uid,)).lastrowid
    conn.execute("INSERT INTO test_tasks(project_id,user_id,requirement_text,"
                 "coverage_target,status,confirmed) VALUES(?,?,?,0.7,'done',1)",
                 (pid, uid, "x"))
    conn.commit()
    from test_agent.graph.nodes import _ui_routes_static_draft
    from test_agent.skills.registry import SkillResult

    payload = json.dumps({"executed": 2, "passed": 1, "failed": 1,
                          "rows": [{"nodeid": "a::t1", "name": "t1",
                                    "status": "passed", "origin": "generated"},
                                   {"nodeid": "a::t2", "name": "t2",
                                    "status": "failed", "origin": "generated"}],
                          "summary_text": "x"})

    class _Reg:
        def invoke(self, tid, skill, args):
            return SkillResult(status="ok", output=payload)

    skills = {k: object() for k in UI_ROUTE_SKILLS.values()}
    msgs = []

    def _msg(sid, role, content):
        msgs.append(content)

    res = _ui_routes_static_draft(1, list(UI_ROUTE_SKILLS), tmp_path, conn,
                                  _Reg(), skills, _msg, 77)
    assert res is not None and res["verdict"] == "stop"       # 1 败→stop 如实上报
    assert "发现缺陷" in res["stop_reason"]
    stored = [r[0] for r in conn.execute(
        "SELECT nodeid FROM test_case_results WHERE task_id=1 ORDER BY id").fetchall()]
    assert stored and all(s.split("::")[0] in UI_ROUTE_SKILLS for s in stored)  # 前缀防撞
    assert any("真跑聚合" in m for m in msgs)


def test_UI聚合分发_全未产出_回退None():
    from test_agent.graph.nodes import _ui_routes_static_draft
    from test_agent.skills.registry import SkillResult

    class _Reg:
        def invoke(self, tid, skill, args):
            return SkillResult(status="ok", output=json.dumps({"reason": "无候选"}))

    msgs = []

    def _msg(sid, role, content):
        msgs.append(content)

    res = _ui_routes_static_draft(1, ["ui_form_routes"], ".", None, _Reg(),
                                  {k: object() for k in UI_ROUTE_SKILLS},
                                  _msg, 77)
    assert res is None and any("未产出" in m for m in msgs)   # 回退静态草稿


def test_junit解析_skip分支_不计executed_防假通过(tmp_path):
    """Q10 实锤回归锁：skip 此前落 else 记 PASSED=假通过（漏报方向同样不许）；
    skipped 行如实落库且不计入 executed。"""
    from test_agent.skills._ui_route_runner import run_ui_scripts
    junit = ('<?xml version="1.0"?><testsuite tests="2" failures="0" skipped="1">'
             '<testcase classname="t" name="a"><skipped message="首击未改变计数容器"/>'
             '</testcase><testcase classname="t" name="b"></testcase></testsuite>')
    out = run_ui_scripts({"workspace": str(tmp_path)}, 1, _FakeRunner(junit),
                         [("t.py", "x")])
    assert out["executed"] == 1 and out["passed"] == 1 and out["failed"] == 0
    assert out["skipped"] == 1
    skipped_rows = [r for r in out["rows"] if r["status"] == "skipped"]
    assert skipped_rows and "首击" in skipped_rows[0]["message"]


def test_幂等首击skip不fail_防导航键误报():
    """Q10 实锤（3070）：spa-nav 导航键首击合法地不改变计数容器——硬 fail=结构性
    误报；改诚实 skip（真缺陷标本首击确实追加，不受影响）。"""
    from test_agent.skills.ui_idempotency import render_idem_script
    cases = [{"name": "t", "page": "index.html",
              "selector": {"spec": ["id", "navHome"], "label": ""},
              "count_selector": "vList", "count_kind": "rows"}]
    code = render_idem_script(cases, "file:///work", "/tmp/evid", "/tmp/j.xml")
    assert "首击未改变计数容器" in code and "pytest.fail(" not in code
