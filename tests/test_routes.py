# -*- coding: utf-8 -*-
"""多测试路线编排 期 A1（2026-11-09）：声明式注册表+确定性路由器+route_plan 落库。

核心纪律锁：preconditions 由确定性代码判定（LLM 不得越过前置条件选路线）；
每条候选路线产出 选/不选+理由（被剔除者可审计）；MTA_ROUTER 默认关。
"""
import sqlite3

import pytest

from test_agent.skills.routes import (ROUTES, evaluate_route,
                                      extract_route_features, route_plan,
                                      save_route_plan)


def test_687特征重放_纯HTML项目路由到UI幂等():
    # task 687 实锤：纯 HTML（index.html/students.html）→ language=unknown →
    # 旧链路 static_only 扫描 0 文件无出口；路由器必须给它 UI 交互幂等路线
    f = {"language": "unknown", "py": 0, "js": 0, "html": 2, "proto": 0, "sql": 0,
         "has_forms": True, "has_interactive": True, "has_http_framework": False,
         "has_package_json": False, "has_go_mod": False}
    plan = route_plan("测试一些基础功能", f)
    ids = plan["selected_ids"]
    assert "ui_interaction_idempotency" in ids          # 687 的执行出口
    assert "static_scan" in ids                          # 兜底永真
    assert "l1_unit_pytest" not in ids                   # 非 python，剔除
    # 被剔除者有理由（可审计）
    l1 = next(r for r in plan["routes"] if r["route_id"] == "l1_unit_pytest")
    assert l1["selected"] is False and "主语言" in l1["reason"]
    grpc = next(r for r in plan["routes"] if r["route_id"] == "grpc_contract")
    assert grpc["selected"] is False and "proto" in grpc["reason"]


def test_python项目多路线并选():
    f = {"language": "python", "py": 5, "js": 0, "html": 0, "proto": 0, "sql": 3,
         "has_forms": False, "has_interactive": False, "has_http_framework": True,
         "has_package_json": False, "has_go_mod": False}
    plan = route_plan("需求", f, flags={"l2": True, "l3": False, "l4": True})
    ids = plan["selected_ids"]
    assert "l1_unit_pytest" in ids and "l2_contract_http" in ids
    assert "db_assert" in ids                             # has_sql
    assert "l3_scenario" not in ids                       # 旗标关闭→剔除且记录
    l3 = next(r for r in plan["routes"] if r["route_id"] == "l3_scenario")
    assert l3["selected"] is False and "旗标" in l3["reason"]
    assert "ui_interaction_idempotency" not in ids        # 无 HTML


def test_全部路线都有判定结果_无遗漏():
    f = extract_route_features("D:/test agent_docker/data/demo/go-ver-gate")
    plan = route_plan("x", {**f, "language": "go"})
    assert {r["route_id"] for r in plan["routes"]} == {r.id for r in ROUTES}
    assert len(plan["routes"]) == 18                      # 2026-11-10 D+：9→11（差分+快照）；2026-12-03 三包装配 §0.3：11→13（Go 契约 L2/L3 镜像路线）；§0.2：13→18（五件 UI/审计路线）
    for r in plan["routes"]:
        assert isinstance(r["selected"], bool) and r["reason"]


# ---------- 任务卡-D+：差分/快照路线（默认旗标关=剔除且理由可审计） ----------

def test_Dplus路线_默认旗标关_剔除可审计():
    f = {"language": "python", "py": 3, "js": 0, "html": 0, "proto": 0, "sql": 0,
         "has_forms": False, "has_interactive": False, "has_http_framework": False,
         "has_package_json": False, "has_go_mod": False, "has_cli_entry": True}
    plan = route_plan("x", f)
    diff = next(r for r in plan["routes"] if r["route_id"] == "cli_reference_diff")
    snap = next(r for r in plan["routes"] if r["route_id"] == "snapshot_golden")
    assert diff["selected"] is False and "MTA_DIFF_ROUTE" in diff["reason"]
    assert snap["selected"] is False and "MTA_SNAPSHOT_ROUTE" in snap["reason"]


def test_Dplus路线_旗标开_前置决定可选():
    # CLI 入口项目：两路线都过前置；纯 HTML 项目：仅快照过（any 组合子）
    cli_f = {"language": "python", "py": 3, "js": 0, "html": 0, "proto": 0, "sql": 0,
             "has_forms": False, "has_interactive": False, "has_http_framework": False,
             "has_package_json": False, "has_go_mod": False, "has_cli_entry": True}
    plan = route_plan("x", cli_f, flags={"diff_route": True, "snapshot_route": True})
    assert "cli_reference_diff" in plan["selected_ids"]
    assert "snapshot_golden" in plan["selected_ids"]      # any: has_cli_entry 满足
    html_f = dict(cli_f, py=0, html=2, has_cli_entry=False, language="unknown")
    plan2 = route_plan("x", html_f, flags={"diff_route": True, "snapshot_route": True})
    assert "cli_reference_diff" not in plan2["selected_ids"]
    snap2 = next(r for r in plan2["routes"] if r["route_id"] == "snapshot_golden")
    assert snap2["selected"] is True and "html" in snap2["reason"]   # any: html≥1 满足


def test_空项目仅兜底路线():
    plan = route_plan("x", {"language": "unknown", "py": 0, "js": 0, "html": 0,
                            "proto": 0, "sql": 0, "has_interactive": False,
                            "has_http_framework": False})
    assert plan["selected_ids"] == ["static_scan"]


def test_优先级排序_幂等路线先于静态():
    f = {"language": "unknown", "py": 0, "js": 0, "html": 1, "proto": 0, "sql": 0,
         "has_interactive": True, "has_http_framework": False}
    plan = route_plan("x", f)
    assert plan["selected_ids"].index("ui_interaction_idempotency") \
        < plan["selected_ids"].index("static_scan")


def test_route_plan落库_幂等重写(tmp_path):
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE route_plan (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL,
        route_id TEXT NOT NULL, selected INTEGER NOT NULL DEFAULT 0,
        reason TEXT NOT NULL DEFAULT '', priority INTEGER NOT NULL DEFAULT 50,
        created_at TEXT NOT NULL DEFAULT (datetime('now')))""")
    routes = [{"route_id": "static_scan", "selected": True, "reason": "兜底", "priority": 90},
              {"route_id": "db_assert", "selected": False, "reason": "无 SQL", "priority": 30}]
    save_route_plan(conn, 1, routes)
    save_route_plan(conn, 1, routes)                      # 幂等：同任务重写不叠加
    n = conn.execute("SELECT COUNT(*) FROM route_plan WHERE task_id=1").fetchone()[0]
    assert n == 2
    conn.close()


def test_687真实工作区特征提取():
    f = extract_route_features(r"D:\c学习数据结构\test_1_学生管理系统")
    assert f["html"] >= 1 and f["has_interactive"] is True   # 真实项目有交互元素
    plan = route_plan("测试一些基础功能", f)
    assert "ui_interaction_idempotency" in plan["selected_ids"]


# ---------- 2026-12-03 三包装配 §0.3：Go 契约轨消费点 ----------
# 读码实锤：Go 的 L2/L3 执行链早已存在（l2.py _start_service_go/go build/同容器 pytest，
# 镜像 mta-test:go127 已烤进 python3+requests+pytest），但 routes.py 三条 L2/L3/L4 路线硬写
# lang_eq=python，94ba6e1 加的 Go 信号（_GO_HTTP_RE→has_http_framework）无人消费。
# 修法=镜像两条 Go 专用 Route（不改 evaluate_route 语义，Python 路线零风险）。

def test_Go项目_L2L3契约路线可选():
    """Go+HTTP 框架特征 + L2/L3 旗标开 → 两条 Go 契约路线可选；L1 pytest 路线因语言不符剔除。"""
    from test_agent.skills.routes import route_plan
    feats = {"has_http_framework": True, "py": 0, "go": 6, "html": 0}
    plan = route_plan("测试核心功能", feats, language="go",
                      flags={"l2": True, "l3": True, "l4": False})
    sel = plan["selected_ids"]
    assert "l2_contract_http_go" in sel, "Go 项目 L2 契约路线必须可选（执行链早已在 l2.py）"
    assert "l3_scenario_go" in sel
    assert "l2_contract_http" not in sel and "l3_scenario" not in sel, \
        "Python 专用路线不得被 Go 项目选中"
    assert "l1_unit_pytest" not in sel


def test_Go契约路线_随执行链路开关关闭_理由可审计():
    """L2/L3 旗标关 → Go 路线剔除且理由可审计（与 Python 路线同一开关语义）。"""
    from test_agent.skills.routes import route_plan
    feats = {"has_http_framework": True, "py": 0, "go": 6, "html": 0}
    plan = route_plan("x", feats, language="go", flags={"l2": False, "l3": False, "l4": False})
    by = {r["route_id"]: r for r in plan["routes"]}
    assert "l2_contract_http_go" in by and "l3_scenario_go" in by
    assert by["l2_contract_http_go"]["selected"] is False
    assert "l2" in by["l2_contract_http_go"]["reason"] and "关" in by["l2_contract_http_go"]["reason"]


def test_Python项目_不被Go路线污染():
    """回归锁：Python 项目路由结果与加 Go 路线前逐条一致——Go 路线对 Python 恒剔除。"""
    from test_agent.skills.routes import route_plan
    feats = {"has_http_framework": True, "py": 8, "go": 0, "html": 0}
    plan = route_plan("x", feats, language="python", flags={"l2": True, "l3": True, "l4": True})
    sel = plan["selected_ids"]
    assert "l2_contract_http" in sel and "l3_scenario" in sel and "l4_acceptance" in sel
    assert not any(r.endswith("_go") for r in sel), "Python 项目不得选任何 Go 路线"


def test_Go路线_观测方式与成本镜像Python():
    """Go 路线是 Python L2/L3 的镜像：oracle/observation/cost/优先级一致，仅语言门槛不同。"""
    by = {r.id: r for r in ROUTES}
    for go_id, py_id in (("l2_contract_http_go", "l2_contract_http"), ("l3_scenario_go", "l3_scenario")):
        assert go_id in by, f"{go_id} 未注册"
        g, p = by[go_id], by[py_id]
        assert g.oracle_type == p.oracle_type and g.observation == p.observation
        assert g.cost == p.cost and g.priority == p.priority
        assert ("lang_eq", "go") in g.preconditions and ("lang_eq", "python") in p.preconditions
        assert g.toolchain.get("image") == "config:IMAGE_GO"
