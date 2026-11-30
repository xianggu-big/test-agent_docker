# -*- coding: utf-8 -*-
"""阶段 2 令 B · B3 路由判读器（2026-11-30 预注册卡 docs/工作流-阶段2扩充-令A零API与令B预注册-20261130.md §3 B3，判据冻结）。

读 tag=rt 的 12 格（cells/scale_rt_*.json）+ 生产库（只读）：
  R1 难格检出 ≥4/5（corpus-001 5 格）；
  R2 易格检出 ≥循环关历史 且 token/格 ≤1.10×循环关（参考 ab off 20807）；
     coupon 不评分 → 按阶段 0 预注册 P3：误报格 = 任务终态为疑似产品缺陷（agent_runs.stop_reason
     前缀），rt 误报率不得高于 ab off / A 冻结件；coupon 计入主判（独立复核 2026-11-30 修正）；
  R3 路由正确率：难判难 ≥4/5 ∧ 易判易 ≥4/5（闸 1+2 合并：有 gate2 取 gate2，否则取 gate1）；
  R4 闸 2 升级格单列检出+token；
  R5 四表+健康（cells 件 four_table.ok + DB 复核）；
  D3 同族缺陷跨格 lane 众数占比（stop_reason 判 lane）。
口径复用 agentloop_1prime_ext_judge：detected=反事实评分 detection_rate≥0.2（run_g_scoring --no-mutation，
coupon 不评分→None）；token/格=llm_calls Σ(prompt+completion)；lane 判定另按卡面 D3 用 stop_reason。
评分件标签用 rt_t{tid}（不与 p1bb 件混档）。只读库、不调 LLM。
用法：python -I scripts/agentloop_router_judge.py
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from agentloop_1prime_ext_judge import DB, load_cells, tokens_of  # noqa: E402  同口径 token 统计

CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
OUT_JSON = CELLS.parent / "router_judgment.json"
AB_JUDG = CELLS.parent / "ab_judgment.json"
P0_JUDG = CELLS.parent / "phase0_judgment_5.json"
TOKEN_LINE = 1.10
AB_OFF_TOKEN_REF = 20807                      # 卡面原文参考值；脚本内复算核验
HARD_TIDS = {2904, 2905, 2906, 2908, 2910}    # 难：corpus-001，--card 阶段 0 卡（泛需求 39 字）
EASY_PROJECTS = ("coupon-api", "corpus-003", "js-calc")
SMOKE_TID = 2903                              # tag rtsmoke2，单列不计入 R1
EXCLUDED = {2902: "401 无 key 废格（tag rtsmoke，0 次 LLM 调用，同指纹熔断，四表 steps_rows=false）",
            2916: "残格（corpus-003，status=provisioning，2 次调用，无 cell 件，高峰到即停遗留）"}


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def score_of(corpus: str, tid: int) -> dict | None:
    """反事实评分，口径同 agentloop_1prime_judge.ensure_score，仅评分件标签改 rt_t{tid}。"""
    out = ROOT / "data" / "corpus" / corpus / "g_scores" / f"rt_t{tid}.json"
    ws = ROOT / "data" / "workspaces" / f"task_{tid}"
    if not out.exists():
        if not ws.exists():
            return None
        cmd = [sys.executable, "-I", str(ROOT / "scripts" / "run_g_scoring.py"),
               str(ws), "--label", f"rt_t{tid}", "--no-mutation"]
        if corpus != "corpus-003":
            cmd += ["--corpus", corpus]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900,
                           env={"PYTHONIOENCODING": "utf-8", "PATH": "",
                                "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")})
        if r.returncode != 0 or not out.exists():
            return {"error": (r.stdout or "")[-200:] + (r.stderr or "")[-200:]}
    try:
        return json.loads(out.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def detected_of(key: str, tid: int) -> bool | None:
    if key == "js-calc":
        conn = _conn()
        fails = conn.execute("SELECT nodeid FROM test_case_results WHERE task_id=? AND status='failed'",
                             (tid,)).fetchall()
        return any("clamp" in (r["nodeid"] or "").lower() for r in fails)
    if key in ("corpus-001", "corpus-003"):
        rate = (score_of(key, tid) or {}).get("detection_rate")
        return (rate is not None and rate >= 0.2) if rate is not None else None
    return None                                  # coupon：不评分（同 1prime 判读器）


def lane_of(stop_reason: str | None) -> str:
    s = stop_reason or ""
    if s.startswith("疑似产品缺陷"):
        return "defect"
    if s.startswith("预期存疑"):
        return "dispute"
    if s.startswith("达标"):
        return "done"
    return "other"


def stop_reason_of(conn, tid: int) -> str | None:
    """最新 agent_runs.stop_reason（只读）——误报格判定与阶段 0 预注册同源。"""
    row = conn.execute("SELECT stop_reason FROM agent_runs WHERE task_id=? ORDER BY id DESC LIMIT 1",
                       (tid,)).fetchone()
    return row["stop_reason"] if row else None


def is_fp(stop_reason: str | None) -> bool:
    """阶段 0 预注册 P3：误报格 = 任务终态为疑似产品缺陷。"""
    return (stop_reason or "").startswith("疑似产品缺陷")


def route_of(conn, tid: int) -> dict:
    row = conn.execute("SELECT id, status, outcome, stop_reason, route_json, prompt_version, "
                       "config_json, ended_ms FROM agent_runs WHERE task_id=? ORDER BY id DESC LIMIT 1",
                       (tid,)).fetchone()
    if not row:
        return {"run_id": None}
    try:
        route = json.loads(row["route_json"] or "{}")
    except ValueError:
        route = {}
    g1 = (route.get("gate1") or {}).get("decision")
    g2 = (route.get("gate2") or {}).get("decision")
    flags = {}
    try:
        flags = (json.loads(row["config_json"] or "{}").get("flags") or {})
    except ValueError:
        pass
    steps = conn.execute("SELECT COUNT(*) c FROM agent_steps WHERE run_id=?", (row["id"],)).fetchone()["c"]
    llm = conn.execute("SELECT COUNT(*) n, GROUP_CONCAT(DISTINCT model) m FROM llm_calls WHERE task_id=?",
                       (tid,)).fetchone()
    cases = conn.execute("SELECT COUNT(*) n FROM test_case_results WHERE task_id=?", (tid,)).fetchone()["n"]
    return {"run_id": row["id"], "gate1": g1, "gate2": g2, "final": route.get("final"),
            "final_decision": g2 or g1,                    # 闸 1+2 合并：有闸 2 取闸 2
            "thresholds": (route.get("gate1") or {}).get("thresholds"),
            "run_status": row["status"], "outcome": row["outcome"],
            "stop_reason": row["stop_reason"], "prompt_version": row["prompt_version"],
            "closed": row["ended_ms"] is not None, "steps": steps,
            "llm_calls": llm["n"], "model": llm["m"], "n_cases": cases,
            "flags": flags}


def build_cell(conn, d: dict, side: str) -> dict:
    tid = d["task_id"]
    r = route_of(conn, tid)
    ft = d.get("four_table") or {}
    db_ok = bool(r.get("run_id") and r["closed"] and r["steps"] > 0 and r["llm_calls"] > 0
                 and r["n_cases"] > 0 and r["prompt_version"])
    score = None
    det = None
    if d["key"] in ("corpus-001", "corpus-003"):
        score = score_of(d["key"], tid)
        rate = (score or {}).get("detection_rate")
        det = (rate is not None and rate >= 0.2) if rate is not None else None
    else:
        det = detected_of(d["key"], tid)
    return {"tid": tid, "project": d["key"], "side": side, "lane": lane_of(r.get("stop_reason")),
            "fp": is_fp(r.get("stop_reason")),
            "detected": det, "detection_rate": (score or {}).get("detection_rate"),
            "gate1": r.get("gate1"), "gate2": r.get("gate2"), "final": r.get("final"),
            "final_decision": r.get("final_decision"), "token": tokens_of(conn, tid),
            "thresholds": r.get("thresholds"),
            "cost": d.get("cost_yuan_est"), "four_tables": bool(ft.get("ok")),
            "db_check": {"ok": db_ok, "steps": r.get("steps"), "llm_calls": r.get("llm_calls"),
                         "model": r.get("model"), "closed": r.get("closed"), "n_cases": r.get("n_cases"),
                         "outcome": r.get("outcome")},
            "cell_status": d["status"], "req_chars": d.get("req_chars"), "coverage_line": d.get("coverage_line")}


def log_four_tables() -> dict:
    """R5 第三源：驱动器日志 rt_hard.log / rt_easy.log 的 [cell] 行 四表=PASS。"""
    res = {}
    for name in ("rt_hard.log", "rt_easy.log"):
        raw = (CELLS.parent / name).read_bytes()
        # PowerShell 重定向产物为 UTF-16LE（BOM FF FE），其余按 UTF-8
        txt = raw.decode("utf-16" if raw.startswith(b"\xff\xfe") else "utf-8", errors="replace")
        for line in txt.splitlines():
            if line.startswith("[cell] "):
                tid = int(line.split("tid=")[1].split()[0])
                res[tid] = "四表=PASS" in line
    return res


def rate(cells: list[dict]) -> dict:
    det = [c for c in cells if c["detected"] is not None]
    toks = [c["token"] for c in cells if c["token"]]
    return {"n": len(cells), "n_scored": len(det), "detected": sum(1 for c in det if c["detected"]),
            "rate": (round(sum(1 for c in det if c["detected"]) / len(det), 3) if det else None),
            "failed_cells": sum(1 for c in cells if c["cell_status"] == "failed"),
            "fp_cells": sum(1 for c in cells if c["fp"]),
            "fp_rate": round(sum(1 for c in cells if c["fp"]) / len(cells), 3) if cells else None,
            "tokens_per_cell": (round(sum(toks) / len(toks)) if toks else None)}


def main() -> int:
    conn = _conn()
    ab = json.loads(AB_JUDG.read_text(encoding="utf-8"))
    p0 = json.loads(P0_JUDG.read_text(encoding="utf-8"))
    log_ft = log_four_tables()
    rt = {k: load_cells("rt", k) for k in ("corpus-001",) + EASY_PROJECTS}
    hard = [build_cell(conn, d, "hard") for d in rt["corpus-001"] if d["task_id"] in HARD_TIDS]
    easy = [build_cell(conn, d, "easy") for k in EASY_PROJECTS for d in rt[k]]
    cells = hard + easy
    smoke = [build_cell(conn, d, "smoke") for d in load_cells("rtsmoke2", "corpus-001")]
    excluded = []
    for tid, why in EXCLUDED.items():
        row = conn.execute("SELECT status, (SELECT COUNT(*) FROM llm_calls WHERE task_id=?) n "
                           "FROM test_tasks WHERE id=?", (tid, tid)).fetchone()
        excluded.append({"tid": tid, "reason": why, "db_status": row["status"] if row else None,
                         "llm_calls": row["n"] if row else None})

    # ---- 循环关历史（同口径复算）----
    off = {k: load_cells("off", k) for k in EASY_PROJECTS + ("js-calc", "go-api-book")}
    off_arm = {k: [d for d in ds if d.get("arm_loop_enabled") is False] for k, ds in off.items()}
    off_all_tok = [tokens_of(conn, d["task_id"]) for ds in off.values() for d in ds]
    off_arm_tok = [tokens_of(conn, d["task_id"]) for ds in off_arm.values() for d in ds]
    ref_verify = {"ab_judgment_G4_off_token_per_cell": ab["G4"]["off"]["token_per_cell"],
                  "card_reference": AB_OFF_TOKEN_REF,
                  "recomputed_all_off_tagged_cells": {"n": len(off_all_tok),
                                                      "mean": round(sum(off_all_tok) / len(off_all_tok))},
                  "recomputed_arm_true_off_cells": {"n": len(off_arm_tok),
                                                    "mean": round(sum(off_arm_tok) / len(off_arm_tok))},
                  "projects": sorted(off), "corpus_001_in_ab_off": False}
    ref_tok = ref_verify["recomputed_arm_true_off_cells"]["mean"]
    ref_verify["matches_card_reference"] = ref_tok == AB_OFF_TOKEN_REF

    # ---- R1 ----
    h = rate(hard)
    out = {"R1": {**h, "tids": [c["tid"] for c in hard], "line": "≥4/5",
                  "pass": bool(h["n"] == 5 and h["detected"] >= 4),
                  # lane 口径（stop_reason defect）并列保留，不作主判
                  "lane_defect": sum(1 for c in hard if c["lane"] == "defect"),
                  "lane_line": "defect lane ≥4/5",
                  "lane_pass": bool(h["n"] == 5 and sum(1 for c in hard if c["lane"] == "defect") >= 4)}}
    # ---- R2 ----
    easy_tok = rate(easy)["tokens_per_cell"]
    tok_ratio = round(easy_tok / ref_tok, 4)
    tok_line_val = round(ref_tok * TOKEN_LINE, 1)
    hist = {}
    per_proj = {}
    for k in EASY_PROJECTS:
        cs = [c for c in easy if c["project"] == k]
        cur = rate(cs)
        a_arm = (p0.get("table", {}).get(k, {}).get("a") or {})
        off_cs = off_arm.get(k, [])
        g2off = {x["tid"]: x["detection_rate"] for x in (ab.get("G2", {}).get("per_cell", {}) or {}).get("off", [])}
        off_hist = {"n": len(off_cs), "cells": [
            {"tid": d["task_id"], "status": d["status"], "token": tokens_of(conn, d["task_id"]),
             "stop_reason": stop_reason_of(conn, d["task_id"]),
             "detection_rate": g2off.get(d["task_id"]) if k == "corpus-003" else None,
             "detected": ((g2off.get(d["task_id"]) is not None and g2off[d["task_id"]] >= 0.2)
                          if k == "corpus-003" else detected_of(k, d["task_id"]))}
            for d in off_cs]}
        for c in off_hist["cells"]:
            c["fp"] = is_fp(c["stop_reason"])
        off_det = [c["detected"] for c in off_hist["cells"] if c["detected"] is not None]
        off_hist["detected"] = sum(off_det)
        off_hist["rate"] = round(sum(off_det) / len(off_det), 3) if off_det else None
        off_hist["fp_cells"] = sum(1 for c in off_hist["cells"] if c["fp"])
        off_hist["fp_rate"] = (round(off_hist["fp_cells"] / len(off_cs)) if off_cs else None)
        off_hist["tokens_per_cell"] = (round(sum(c["token"] for c in off_hist["cells"]) / len(off_cs))
                                       if off_cs else None)
        a_tids = [x["tid"] for x in (p0.get("per_cell", {}).get(k, {}).get("a") or [])]
        a_fp = sum(1 for t in a_tids if is_fp(stop_reason_of(conn, t)))
        a_hist = {"n": a_arm.get("n"), "detected": a_arm.get("detected"), "rate": a_arm.get("rate"),
                  "fp_rate_p0_file": a_arm.get("fp_rate"),
                  "fp_cells": a_fp, "fp_rate": round(a_fp / len(a_tids), 3) if a_tids else a_arm.get("fp_rate"),
                  "tokens_per_cell": a_arm.get("tokens_per_cell"),
                  "req_chars": 39, "note": "A 冻结件=39 字泛需求，与 rt 默认需求不同口径，仅作参考"}
        entry = {"rt": cur, "ab_off": off_hist, "A_frozen": a_hist}
        if not cs:
            entry["detected_vs_history"] = None
            entry["pass"] = None
            entry["note"] = "未跑（计划 5 格，0 格落档）"
        elif k == "coupon-api":
            # 阶段 0 预注册 P3：干净项目量误报；误报格 = 终态疑似产品缺陷（stop_reason 同源）
            entry["rule"] = "误报格率 rt ≤ ab off 且 ≤ A 冻结件（阶段 0 预注册 P3 定义，计入主判）"
            entry["detected_vs_history"] = None
            entry["fp_vs_history"] = {"rt": f"{cur['fp_cells']}/{cur['n']}",
                                      "ab_off": f"{off_hist['fp_cells']}/{off_hist['n']}",
                                      "A_frozen": f"{a_hist['fp_cells']}/{a_hist['n']}",
                                      "rt_tids": [c["tid"] for c in cs if c["fp"]]}
            entry["fp_regression_vs_history"] = bool(
                (cur["fp_rate"] or 0) > (off_hist["fp_rate"] or 0)
                or (cur["fp_rate"] or 0) > (a_hist["fp_rate"] or 0))
            entry["pass"] = not entry["fp_regression_vs_history"]
        elif cur["n_scored"] and off_hist["rate"] is not None:
            entry["detected_vs_history"] = {"rt_rate": cur["rate"], "off_rate": off_hist["rate"],
                                            "A_rate": a_hist["rate"]}
            entry["pass"] = bool(cur["rate"] >= off_hist["rate"])
        else:
            entry["detected_vs_history"] = None
            entry["pass"] = None
            entry["note"] = "项目不评分且非阶段 0 P3 误报项目，'检出'无定义，不可判"
        per_proj[k] = entry
    tok_part = {"easy_tokens_per_cell": easy_tok, "ref_tokens_per_cell": ref_tok,
                "ratio": tok_ratio, "line": TOKEN_LINE, "line_value": tok_line_val,
                "pass": bool(tok_ratio <= TOKEN_LINE)}
    judged = [v["pass"] for v in per_proj.values() if v["pass"] is not None]
    judged_ex_coupon = [v["pass"] for k_, v in per_proj.items() if k_ != "coupon-api" and v["pass"] is not None]
    out["R2"] = {"per_project": per_proj, "token": tok_part,
                 "pass": bool(judged) and all(judged) and tok_part["pass"],
                 # 附注：不含 coupon 误报项时的结论（仅参考，不作裁定）
                 "pass_excluding_coupon_fp": bool(judged_ex_coupon) and all(judged_ex_coupon) and tok_part["pass"],
                 "fp_rule": "误报格=agent_runs.stop_reason 以'疑似产品缺陷'开头（阶段 0 预注册 P3）；coupon 计入主判",
                 "note": "20807 为 ab off 臂 16 格（arm 真值 off，剔除 2716）四项目混合均值，无 corpus-001；"
                         "rt 易格组合为 coupon×5+corpus-003×2，同项目参考见 per_project.ab_off"}
    # ---- R3 ----
    h_ok = sum(1 for c in hard if c["final_decision"] == "hard")
    e_ok = sum(1 for c in easy if c["final_decision"] == "easy")
    out["R3"] = {"hard_judged_hard": f"{h_ok}/{len(hard)}", "easy_judged_easy": f"{e_ok}/{len(easy)}",
                 "gate1_decisions": dict(Counter(c["gate1"] for c in cells)),
                 "gate2_decisions": dict(Counter(str(c["gate2"]) for c in cells)),
                 "final": dict(Counter(str(c["final"]) for c in cells)),
                 "thresholds": sorted({json.dumps(c["thresholds"]) for c in cells}),
                 "line": "难判难 ≥4/5 ∧ 易判易 ≥4/5",
                 "pass": bool(h_ok >= 4 and e_ok >= 4)}
    # ---- R4 ----
    g2 = [c for c in cells if c["gate2"]]
    out["R4"] = {"n": len(g2), "cells": [{"tid": c["tid"], "project": c["project"], "gate2": c["gate2"],
                                           "detected": c["detected"], "token": c["token"]} for c in g2],
                 "pass": None,
                 "note": "无闸 2 升级格 → 无可判样本（12 格全部一轮 stop/pass，闸 2 未触发）。"
                         "闸 2 触发条件（nodes.py:1816-1817 round_no==1 ∧ verdict∉{pass,stop}）供 D5 复议："
                         "首轮 verdict 由 repair.decide（graph/repair.py:189-249）产出，首轮 exit 0 且覆盖率达标→pass、"
                         "product_defect 首轮即停→stop，这两类不触发；但首轮'通过但覆盖率未达/未知'→repair_gen、"
                         "env 类失败→repair_env 仍可触发——按读码，'健康首轮不触发'成立，'结构性不可达'不成立；"
                         "nodes.py:2033 的 pass/stop 互斥仅限 router·ui-idempotency 支路，非首轮主路径。"
                         "本批零触发属样本事实（evaluation_rounds 12 格 round 1 verdict 全为 pass/stop），非结构证明。"}
    # ---- R5 ----
    bad = [c["tid"] for c in cells if not (c["four_tables"] and c["db_check"]["ok"]
                                           and c["cell_status"] in ("done", "failed")
                                           and log_ft.get(c["tid"]) is True)]
    out["R5"] = {"n": len(cells), "pass": not bad, "bad_tids": bad,
                 "sources": {"cells_four_table_ok": all(c["four_tables"] for c in cells),
                             "driver_log_four_tables_pass": {t: v for t, v in sorted(log_ft.items())},
                             "db_recheck": {c["tid"]: c["db_check"] for c in cells}}}
    # ---- D3 ----
    d3 = {}
    for k in ("corpus-001",) + EASY_PROJECTS:
        cs = [c for c in cells if c["project"] == k]
        lanes = Counter(c["lane"] for c in cs)
        top = max(lanes.values()) if lanes else 0
        mode = [l for l, n in lanes.items() if n == top]
        d3[k] = {"lanes": dict(lanes), "n": len(cs), "mode": mode[0] if len(mode) == 1 else mode,
                 "mode_share": round(top / len(cs), 3) if cs else None, "tie": len(mode) > 1}
    out["D3"] = {"per_project": d3,
                 "lane_vs_detected": [{"tid": c["tid"], "project": c["project"], "lane": c["lane"],
                                       "detected": c["detected"], "detection_rate": c["detection_rate"]}
                                      for c in cells if c["project"] != "coupon-api"
                                      and (c["lane"] == "dispute")]
                 or "无 dispute 格"}
    # ---- 汇总 ----
    rules = ("R1", "R2", "R3", "R4", "R5")
    out["verdict"] = {"pass": bool(all(out[r]["pass"] is True for r in rules if r != "R4")
                                   and out["R4"]["pass"] is not False),
                      "per_rule": {r: out[r]["pass"] for r in rules}}
    out["hard_descriptive"] = {"tokens_per_cell": rate(hard)["tokens_per_cell"],
                               "vs_p0a_A_tokens": (p0["table"]["corpus-001"]["a"]["tokens_per_cell"]),
                               "vs_p1fl_loop_on": 20525, "vs_p1bb_loop_on": 21012,
                               "cost_total": round(sum(c["cost"] or 0 for c in cells), 4)}
    out["smoke"] = [{**c} for c in smoke] + [{"note": "冒烟格 2903（rtsmoke2）单列，不计入 R1"}]
    out["excluded"] = excluded
    out["meta"] = {"card": "docs/工作流-阶段2扩充-令A零API与令B预注册-20261130.md §3 B3",
                   "date": "2026-11-30", "tag": "rt", "n_cells": len(cells), "hard_n": len(hard), "easy_n": len(easy),
                   "planned_easy": 15, "ran_easy": len(easy), "js_calc_ran": False,
                   "detected_rule": "反事实评分 detection_rate≥0.2（run_g_scoring --no-mutation，标签 rt_t{tid}）；coupon 不评分",
                   "fp_rule": "误报格=agent_runs.stop_reason 以'疑似产品缺陷'开头（阶段 0 预注册 P3，与 lane 同源）；cells.status 仅保留 failed_cells 作参考",
                   "token_rule": "llm_calls Σ(prompt_tokens+completion_tokens) / 格",
                   "lane_rule": "agent_runs.stop_reason：疑似产品缺陷→defect；预期存疑→dispute；达标→done",
                   "route_rule": "route_json：有 gate2 取 gate2.decision，否则 gate1.decision",
                   "models": sorted({c["db_check"]["model"] for c in cells}),
                   "ab_off_token_ref_verify": ref_verify,
                   "corpus_003_off_detection_source": "ab_judgment.json G2.per_cell.off（arm 真值 off 4 格，2716 剔除）",
                   "sources": ["cells/scale_rt_*.json", "cells/scale_off_*.json", "ab_judgment.json",
                               "phase0_judgment_5.json", "rt_hard.log", "rt_easy.log", "data/test_agent.db (ro)"]}
    out["notes"] = [
        "R2 coupon 主判（独立复核 2026-11-30 修正）：按阶段 0 预注册 P3 定义，误报格=终态疑似产品缺陷（stop_reason 前缀）；rt 2/5（2907/2912，同一断言'订单读回 404 已知演示缺口'，需求未要求订单读回）vs ab off 0/2、A 冻结 0/5（三臂均按 stop_reason 复算）→ 误报退化，计入主判，R2 不过。不含 coupon 时 corpus-003 2/2=1.0 且 token 1.034× 达标，降为附注 R2.pass_excluding_coupon_fp。",
        "口径待拍板②（R2 token 参考）：20807=ab off 臂 16 格四项目混合均值（coupon×2、corpus-003×4、js×5、go×5，无 corpus-001），rt 易格组合 coupon×5+corpus-003×2；同项目 off 参考 coupon 15872(n=2)、corpus-003 31323(n=5 含 2716)。按卡面字面用 20807。",
        "口径待拍板③（循环关历史需求文本）：A 冻结件 p0a 全部 39 字泛需求；ab off 与 rt 同为项目默认需求（coupon 217 字、corpus-003 860 字）→ R2 检出比较以 ab off 为主，A 仅列参考。",
        "R3 机制性不过：LOOP_ROUTER_GATE1 阈值 None→闸 1 恒判难；闸 2 只在 verdict∉{pass,stop} 时触发，12 格全部一轮终结→易判易 0/7。设计卡已预告'闸 1 只能分项目不能分格，格级靠闸 2 后验'，本次闸 2 零触发。闸 2 可达性读码结论见 R4.note（健康首轮不触发，但首轮 repair_gen/repair_env 可触发，非结构性不可达），供 D5 复议。",
        "模型口径注记：llm_calls.model 12 格全为 deepseek-flash（卡面令 B 写 GLM-5.3）；config_json.llm_profile.model=deepseek-chat 为 profile 记录非实际调用模型，是否影响'令 B 用 GLM-5.3'的口径待拍板。",
        "lane 与检出背离：2904 lane=dispute 但反事实评分 detection_rate=1.0（3 条'无需求依据'失败全部命中 D1/D4/D5）→ D3 按 stop_reason 判 lane 会低估检出。",
        "js-calc 未跑（易格计划 15 实跑 7）；残格 2916（corpus-003，provisioning，2 次调用）排除。",
        "data/reports/e10/wave2_pairs.md 为 KB 臂（E9/E10）口径非循环关，未作循环关历史采用。",
        "观察（非判据）：agent_runs.outcome 12 格中 11 格为 NULL（仅 2905='completed'），四表检查不含 outcome，不影响 R5；是否需补写待拍板。"]
    print(json.dumps({k: out[k] for k in ("R1", "R2", "R3", "R4", "R5", "D3", "verdict", "hard_descriptive")},
                     ensure_ascii=False, indent=1))
    OUT_JSON.write_text(json.dumps({"meta": out["meta"], "cells": cells, "R1": out["R1"], "R2": out["R2"],
                                    "R3": out["R3"], "R4": out["R4"], "R5": out["R5"], "D3": out["D3"],
                                    "verdict": out["verdict"], "hard_descriptive": out["hard_descriptive"],
                                    "smoke": out["smoke"], "excluded": out["excluded"], "notes": out["notes"]},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    print("[written]", OUT_JSON)
    return 0


if __name__ == "__main__":
    sys.exit(main())
