# -*- coding: utf-8 -*-
"""三包验收批判读器（判据=预注册卡 docs/任务卡-三包验收批预注册-20261203.md §1，冻结；跑前不许改）。

- 机制判据（设闸）：每条给触发证据（rows 落库 nodeid 前缀 / 生成文件标记 / 工作区扫描），
  未触发=FAIL（活性条款：不许"没报错=过"）。
- 误报闸（第一质量指标）：干净面格 0 条 product_defect 停判；标本格的检出=期望检出，
  记检出不计误报。
- 旗标快照核对：agent_runs.config_json.flags 与预注册卡 §3 矩阵一致。

用法：python -I scripts/r2_accept_judge.py --batch q6|q10|q14|all
输出：data/reports/r2_accept/<tag>_judgment.{json,md}
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from test_agent import config                                    # noqa: E402
from test_agent.skills.static_scan import scan_workspace         # noqa: E402

HERE = ROOT / "data" / "reports" / "r2_accept"
CELLS = HERE / "cells"
DB = ROOT / "data" / "test_agent.db"

# 预注册卡 §1 冻结面（改判据=改卡，不在这里现场改）
BATCH_SPEC = {
    "q6": {
        "clean_keys": {"db-combo-api"},
        "specimen_keys": set(),
        "mechanisms": {
            "a1_db_combo": {"gate": ">=3格", "min_cells": 3,
                            "evidence": "workspace 标记 db 组合断言[落库]/[不落库]"},
            "a2_concurrency": {"gate": ">=3格", "min_cells": 3,
                               "evidence": "rows nodeid 含 并发编排"},
            "go_contract": {"gate": "2/2格", "min_cells": 2,
                            "evidence": "workspace test_api_r1.py 含 契约断言[接口契约] 且 rows>0"},
        },
    },
    "q10": {
        "clean_keys": {"ui-form-hub", "ui-spa-nav"},
        "specimen_keys": {"ui-idem-defect"},
        "mechanisms": {
            "b1_form": {"gate": ">=2格", "min_cells": 2,
                        "evidence": "rows nodeid 前缀 ui_form_routes::"},
            "b2_network": {"gate": ">=2格", "min_cells": 2,
                           "evidence": "rows nodeid 前缀 ui_network_routes::"},
            "b4_navigation": {"gate": ">=2格", "min_cells": 2,
                              "evidence": "rows nodeid 前缀 ui_navigation_routes::"},
            "idem": {"gate": ">=2格", "min_cells": 2,
                     "evidence": "rows nodeid 前缀 ui_interaction_idempotency::"},
        },
    },
    "q14": {
        "clean_keys": {"ui-spa-nav"},
        "specimen_keys": {"ui-form-hub"},   # hub 含 C1 检出标本页与 C3 汇点标本页
        "mechanisms": {
            "c1_storage": {"gate": ">=2格", "min_cells": 2,
                           "evidence": "rows nodeid 前缀 ui_storage_audit::"},
            "c2_listener": {"gate": ">=2格", "min_cells": 2,
                            "evidence": "rows nodeid 前缀 ui_listener_leak::"},
            "c3_static_xss": {"gate": ">=2格", "min_cells": 2,
                              "evidence": "workspace scan_workspace 含 XSS 汇点行"},
        },
    },
}

# 预注册卡 §3 旗标矩阵（冒烟核旗标）
EXPECTED_FLAGS = {
    "agent_loop_enabled": True, "router_enabled": True, "levels_enabled": True,
    "db_combo_enabled": True, "concurrency_gen_enabled": True,
    "form_routes_enabled": True, "network_routes_enabled": True,
    "navigation_routes_enabled": True, "storage_audit_enabled": True,
    "listener_leak_enabled": True,
}


def classify(stop: str, key: str, spec: dict) -> str:
    """停判定性：干净面 product_defect=fp（误报）；标本格=expected_detection；
    其余如实回传。"""
    if not stop:
        return "no_stop"
    if ("发现缺陷" in stop) or stop.startswith("疑似产品缺陷"):
        if key in spec["specimen_keys"]:
            return "expected_detection"       # 标本缺陷=应检出
        if key in spec["clean_keys"]:
            return "fp"                       # 干净面上报=误报
        return "defect_report"
    if stop.startswith("预期存疑"):
        return "dispute"
    if stop.startswith("达标") or stop.startswith("UI/审计路线："):
        return "pass"
    return f"other:{stop[:24]}"


def load_cell(tid: int) -> dict:
    """单格证据面：rows 前缀计数、并发行、停判、旗标快照、工作区标记。"""
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        run = conn.execute("SELECT config_json, stop_reason, status FROM agent_runs "
                           "WHERE task_id=? ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
        rows = conn.execute("SELECT nodeid, status FROM test_case_results "
                            "WHERE task_id=?", (tid,)).fetchall()
    finally:
        conn.close()
    flags = {}
    if run and run["config_json"]:
        try:
            flags = (json.loads(run["config_json"]).get("flags") or {})
        except (ValueError, TypeError):
            pass
    ws = Path(config.DATA_DIR) / "workspaces" / f"task_{tid}"
    markers = {"db_combo": False, "contract": False, "xss_lines": 0}
    if ws.is_dir():
        for py in list(ws.rglob("*.py"))[:80]:
            try:
                t = py.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if "db 组合断言[落库]" in t or "db 组合断言[不落库]" in t:
                markers["db_combo"] = True
            if py.name == "test_api_r1.py" and "契约断言[接口契约]" in t:
                markers["contract"] = True
        try:
            markers["xss_lines"] = sum(
                1 for r in scan_workspace(ws)["risk_lines"] if "XSS 汇点" in r)
        except Exception:       # noqa: BLE001 —— 扫描失败=证据缺失，如实记 0
            pass
    route_rows: dict[str, int] = {}
    conc_rows = 0
    for r in rows:
        nid = r["nodeid"] or ""
        for rid in ("ui_form_routes", "ui_network_routes", "ui_navigation_routes",
                    "ui_storage_audit", "ui_listener_leak",
                    "ui_interaction_idempotency"):
            if nid.startswith(rid + "::"):
                route_rows[rid] = route_rows.get(rid, 0) + 1
        if "并发编排" in nid:
            conc_rows += 1
    return {"flags": flags, "stop_reason": (run["stop_reason"] if run else "") or "",
            "run_status": run["status"] if run else "no_run",
            "rows_n": len(rows), "route_rows": route_rows, "conc_rows": conc_rows,
            "markers": markers}


def judge_batch(tag: str) -> dict:
    spec = BATCH_SPEC[tag]
    # 只吃有效格存档（*.invalid_*.json = 平台修复后的作废留痕，不进判读）
    cell_files = sorted(f for f in CELLS.glob(f"accept_{tag}_*.json")
                        if ".invalid" not in f.name)
    cells = []
    for f in cell_files:
        rec = json.loads(f.read_text(encoding="utf-8"))
        ev = load_cell(rec["task_id"])
        ev["key"], ev["idx"], ev["task_id"] = rec["key"], rec["idx"], rec["task_id"]
        ev["status"] = rec.get("status")
        ev["cost"] = rec.get("cost_yuan_est")
        ev["classification"] = classify(ev["stop_reason"], rec["key"], spec)
        ev["flags_match"] = all(
            (ev["flags"].get(k) is v) for k, v in EXPECTED_FLAGS.items())
        cells.append(ev)

    # 机制判据（触发证据计数 → 设闸）
    mech = {}
    for name, m in spec["mechanisms"].items():
        hit = []
        for c in cells:
            if name == "a1_db_combo":
                ok = c["markers"]["db_combo"]
            elif name == "a2_concurrency":
                ok = c["conc_rows"] > 0
            elif name == "go_contract":
                # 卡面口径：Go 契约轨只认 go-api-book 格（契约标记与 Python 轨同形，
                # 不限 key 会把 db-combo-api 的 Python 契约格误计入）
                ok = (c["key"] == "go-api-book" and c["markers"]["contract"]
                      and c["rows_n"] > 0)
            elif name == "c3_static_xss":
                ok = c["markers"]["xss_lines"] >= 1
            else:
                rid = {"b1_form": "ui_form_routes", "b2_network": "ui_network_routes",
                       "b4_navigation": "ui_navigation_routes",
                       "c1_storage": "ui_storage_audit",
                       "c2_listener": "ui_listener_leak",
                       "idem": "ui_interaction_idempotency"}[name]
                ok = c["route_rows"].get(rid, 0) > 0
            if ok:
                hit.append(f"{c['key']}#{c['idx']}")
        mech[name] = {"gate": m["gate"], "min_cells": m["min_cells"],
                      "hit_cells": hit, "n": len(hit),
                      "pass": len(hit) >= m["min_cells"],
                      "evidence": m["evidence"]}

    # 误报闸（干净面 0）+ 标本检出记录
    fps = [f"{c['key']}#{c['idx']}" for c in cells if c["classification"] == "fp"]
    detections = [f"{c['key']}#{c['idx']}" for c in cells
                  if c["classification"] == "expected_detection"]
    disputes = [f"{c['key']}#{c['idx']}" for c in cells if c["classification"] == "dispute"]
    flags_bad = [f"{c['key']}#{c['idx']}" for c in cells if not c["flags_match"]]
    # 合法终态=done/failed（LEVELS stop 判决落 failed 是合法诚实终态，非事故）
    illegal = [f"{c['key']}#{c['idx']}" for c in cells
               if c["status"] not in ("done", "failed")]
    overall = (all(m["pass"] for m in mech.values()) and not fps and not flags_bad
               and not illegal and len(cells) > 0)
    return {"tag": tag, "n_cells": len(cells),
            "cells": [{k: c[k] for k in ("key", "idx", "task_id", "status", "cost",
                                         "classification", "stop_reason", "rows_n",
                                         "route_rows", "conc_rows", "markers",
                                         "flags_match")} for c in cells],
            "mechanisms": mech, "fp_cells": fps, "detections": detections,
            "disputes": disputes, "illegal_cells": illegal,
            "flags_mismatch_cells": flags_bad,
            "overall": "PASS" if overall else "FAIL"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", required=True, choices=sorted(BATCH_SPEC) + ["all"])
    args = ap.parse_args()
    tags = sorted(BATCH_SPEC) if args.batch == "all" else [args.batch]
    for tag in tags:
        rep = judge_batch(tag)
        (HERE / f"{tag}_judgment.json").write_text(
            json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = [f"# {tag.upper()} 验收批判读（判据=预注册卡 §1 冻结）", "",
                 f"**overall={rep['overall']}**（{rep['n_cells']} 格）", ""]
        for name, m in rep["mechanisms"].items():
            lines.append(f"- {name}: {'PASS' if m['pass'] else 'FAIL'} "
                         f"（{m['n']}/{m['min_cells']} 格；{m['gate']}）——触发于 "
                         f"{'、'.join(m['hit_cells']) or '无'}")
        lines.append(f"- 误报闸：{'PASS' if not rep['fp_cells'] else 'FAIL'}"
                     f"（干净面 fp={rep['fp_cells'] or 0}）")
        lines.append(f"- 标本应检出：{rep['detections'] or '无（如实记）'}；"
                     f"争议区：{rep['disputes'] or 0}")
        lines.append(f"- 非法终态格：{rep['illegal_cells'] or '无'}")
        lines.append(f"- 旗标快照不符格：{rep['flags_mismatch_cells'] or '无'}")
        (HERE / f"{tag}_judgment.md").write_text("\n".join(lines), encoding="utf-8")
        print(f"[judge] {tag}: overall={rep['overall']} ({rep['n_cells']} 格) → "
              f"{HERE / (tag + '_judgment.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
