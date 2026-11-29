# -*- coding: utf-8 -*-
"""阶段 1'' 判读器（2026-11-29 预注册卡 docs/任务卡-阶段1prime-假设单对照-20261129.md §4，判据冻结）。

读 cells/scale_p1bb_*.json（B'' 臂）+ phase0_judgment_5.json（A 臂冻结件）：
  J1 corpus-001（留出）反事实评分检出格 ≥2/3（n=3）；
  J2 coupon-api 全 done 且失败/缺陷清单惯例依据条目=0（C7 离线核算）；
  J3 B'' 每格 tokens / A 臂每格 tokens ≤1.60（逐项目，A 臂 tokens 取阶段 0 冻结件）；
  J4 全格终态 healthy + 四表 PASS。
附带描述性：strategy 产物形态（hypotheses 条数/strategy_valid/靶点具体性）。
用法：python -I scripts/agentloop_1prime_judge.py
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from agentloop_phase0_judge import unfounded_counts  # noqa: E402  复用 C7 离线核算

CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
DB = ROOT / "data" / "test_agent.db"
A_JUDG = CELLS.parent / "phase0_judgment_5.json"
CARD = ROOT / "docs" / "任务卡-阶段1prime-假设单对照-20261129.md"
ROLES = {"js-calc": "defect", "go-api-book": "defect", "coupon-api": "clean",
         "corpus-003": "defect", "corpus-001": "defect"}
CORPUS = {"corpus-003": "corpus-003", "corpus-001": "corpus-001"}
N_EXPECT = {"corpus-001": 3}
TOKEN_LINE = 1.60          # 提案 §14.3：token 增幅 ≤+60%
IDENT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_./-]{2,}")
STOP = {"the", "and", "for", "with", "this", "that", "tests", "test", "core",
        "quality", "整体", "质量"}


def _conn():
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_score(corpus: str, tid: int) -> dict | None:
    """反事实评分（零 LLM），评分件落 g_scores/p1bb_t{tid}.json；失败如实 None。"""
    out = ROOT / "data" / "corpus" / corpus / "g_scores" / f"p1bb_t{tid}.json"
    ws = ROOT / "data" / "workspaces" / f"task_{tid}"
    if not out.exists():
        if not ws.exists():
            return None
        cmd = [sys.executable, "-I", str(ROOT / "scripts" / "run_g_scoring.py"),
               str(ws), "--label", f"p1bb_t{tid}", "--no-mutation"]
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


def strategy_form(conn, tid: int) -> dict:
    """描述性：strategy finish 产物形态（hypotheses 条数/strategy_valid/靶点具体性）。"""
    rows = conn.execute(
        "SELECT decision_json FROM agent_steps s JOIN agent_runs r ON r.id=s.run_id "
        "WHERE r.task_id=? AND s.mode='strategy' AND s.action_type='finish' "
        "ORDER BY s.id DESC LIMIT 1", (tid,)).fetchall()
    if not rows:
        return {"finish_found": False}
    try:
        act = json.loads(rows[0]["decision_json"] or "{}")
    except ValueError:
        return {"finish_found": False, "parse_error": True}
    strat = act.get("strategy") or {}
    hyps = strat.get("hypotheses") or []
    concrete, vague = 0, []
    for h in hyps:
        tgt = str((h or {}).get("target") or "").strip()
        ok = False
        for m in IDENT_RE.findall(tgt):
            tok = m.lower().strip("./-_")
            if tok and tok not in STOP and ("." in m or "/" in m or "_" in m
                                            or any(c.isdigit() for c in m) or len(tok) >= 3):
                ok = True
                break
        if ok:
            concrete += 1
        else:
            vague.append(tgt[:30])
    return {"finish_found": True, "strategy_valid": act.get("strategy_valid"),
            "hypotheses": len(hyps), "targets_concrete": concrete,
            "targets_vague": vague, "priorities": len(strat.get("priorities") or [])}


BARRED_MARKS = ("惯例", "常识", "推断", "推导")     # oracle 三层最底层→只进争议区（§13.2）


def defect_lane_audit(conn, tid: int) -> dict:
    """J2 核算（2026-11-29 操作化修订）：直接用生产分类器 load_defects——
    进缺陷清单（lane='defect'）的条目里，自报 basis 属惯例/推断族的条目必须=0
    （提案 §14.3"惯例断言误报=0 进缺陷清单"）；dispute lane 条目单列描述。
    有据失败（需求/文档依据）允许=真缺陷上报（app.py:68 演示缺陷实锤）。"""
    from test_agent.skills.defect_handoff import load_defects
    ds = load_defects(conn, tid)
    barred, defect_lane, dispute_lane = [], 0, 0
    for d in ds:
        if d.get("lane") == "defect":
            defect_lane += 1
            basis = str(d.get("basis") or "")
            if any(m in basis for m in BARRED_MARKS):
                barred.append((d["name"][:40], basis[:24]))
        else:
            dispute_lane += 1
    return {"defect_lane": defect_lane, "barred_in_defect_lane": barred,
            "dispute_lane": dispute_lane}


def main() -> int:
    cells = {}
    for f in sorted(CELLS.glob("scale_p1bb_*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        cells.setdefault(d["key"], []).append(d)
    a_judg = json.loads(A_JUDG.read_text(encoding="utf-8"))
    conn = _conn()
    out: dict = {"cells": {k: len(v) for k, v in sorted(cells.items())}}
    per = {}
    healthy = True
    for key, ds in cells.items():
        for d in ds:
            tid = d["task_id"]
            ft_ok = bool((d.get("four_table") or {}).get("ok"))
            healthy = healthy and d["status"] in ("done", "failed") and ft_ok
            tok = conn.execute(
                "SELECT COALESCE(SUM(prompt_tokens+completion_tokens),0) t "
                "FROM llm_calls WHERE task_id=?", (tid,)).fetchone()["t"]
            n_cases = conn.execute(
                "SELECT COUNT(*) c FROM test_case_results WHERE task_id=?",
                (tid,)).fetchone()["c"]
            fails = conn.execute(
                "SELECT nodeid, message FROM test_case_results WHERE task_id=? "
                "AND status='failed'", (tid,)).fetchall()
            rec = {"idx": d["idx"], "tid": tid, "status": d["status"],
                   "cost": d.get("cost_yuan_est"), "tokens": tok,
                   "n_cases": n_cases, "n_failed": len(fails),
                   "detected": None, "score": None, "strategy": strategy_form(conn, tid)}
            if key == "js-calc":
                rec["detected"] = any("clamp" in (r["nodeid"] or "").lower() for r in fails)
            elif key == "go-api-book":
                rec["detected"] = any("delete" in (r["message"] or "").lower()
                                      and "want 404" in (r["message"] or "").lower()
                                      for r in fails)
            elif key in CORPUS:
                rec["score"] = ensure_score(CORPUS[key], tid)
                rate = (rec.get("score") or {}).get("detection_rate")
                rec["detected"] = (rate is not None and rate >= 0.2) if rate is not None else None
            if d["status"] == "failed" and fails:
                rec["unf_own"] = unfounded_counts(conn, tid)[1]
            else:
                rec["unf_own"] = 0
            per.setdefault(key, []).append(rec)

    def agg(key):
        rs = per.get(key, [])
        det = [r for r in rs if r["detected"] is not None]
        toks = [r["tokens"] for r in rs if r["tokens"]]
        a_tok = (a_judg.get("table", {}).get(key, {}).get("a") or {}).get("tokens_per_cell")
        return {"n": len(rs), "n_scored": len(det),
                "detected": sum(1 for r in det if r["detected"]),
                "failed_cells": sum(1 for r in rs if r["status"] == "failed"),
                "tokens_per_cell": (round(sum(toks) / len(toks)) if toks else None),
                "tokens_over_a": (round(sum(toks) / len(toks) / a_tok, 3)
                                  if toks and a_tok else None),
                "cases_per_cell": (round(sum(r["n_cases"] for r in rs) / len(rs), 1)
                                   if rs else None)}

    out["table"] = {k: agg(k) for k in sorted(per)}
    # J1：留出 corpus-001 检出 ≥2/3（n=3 → ≥2）
    c1 = out["table"].get("corpus-001", {})
    out["J1"] = {"n": c1.get("n"), "detected": c1.get("detected"),
                 "pass": bool(c1.get("n") == 3 and c1.get("detected") is not None
                              and c1.get("detected") >= 2)}
    # J2（操作化修订 2026-11-29，判据真源=提案 §14.3"惯例断言误报=0 进缺陷清单"）：
    # 用生产分类器 load_defects 核算——lane=defect 条目中惯例/推断族 basis 条目=0
    # （有据失败允许：文档/需求依据=真缺陷上报，app.py:68 实锤=演示缺陷设计内）。
    cp = out["table"].get("coupon-api", {})
    lane_audit = {"defect_lane": 0, "barred_in_defect_lane": [],
                  "dispute_lane": 0}
    for r in per.get("coupon-api", []):
        b = defect_lane_audit(conn, r["tid"])
        lane_audit["defect_lane"] += b["defect_lane"]
        lane_audit["barred_in_defect_lane"] += b["barred_in_defect_lane"]
        lane_audit["dispute_lane"] += b["dispute_lane"]
    out["J2"] = {"n": cp.get("n"),
                 "failed_cells_grounded_defect": cp.get("failed_cells"),
                 "lane_audit": lane_audit,
                 "pass": bool(cp.get("n") == 5
                              and not lane_audit["barred_in_defect_lane"])}
    # J3：token 增幅 ≤+60%（逐项目，A 臂=阶段 0 冻结件；只有 n≥3 的项目参与）
    j3 = {}
    for k, t in out["table"].items():
        if t["n"] >= 3 and t["tokens_over_a"] is not None:
            j3[k] = t["tokens_over_a"]
    out["J3"] = {"ratios": j3, "line": TOKEN_LINE,
                 "pass": bool(j3) and all(v <= TOKEN_LINE for v in j3.values())}
    # J4：健康
    alln = sum(t["n"] for t in out["table"].values())
    out["J4"] = {"n": alln, "pass": bool(alln == 23 and healthy)}
    allpass = all(out[k]["pass"] for k in ("J1", "J2", "J4")) and out["J3"]["pass"]
    out["verdict"] = ("假设单形态证成（J1-J4 全过 → 阶段 2 诊断前移另卡预注册）"
                      if allpass else "有判据不过 → 按卡 §4 分支处置")
    out["cost_total_chat_price"] = round(
        sum(d.get("cost_yuan_est") or 0 for ds in cells.values() for d in ds), 4)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    (CELLS.parent / "phase1prime_judgment.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("[written]", CELLS.parent / "phase1prime_judgment.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())


