# -*- coding: utf-8 -*-
"""阶段 1''-ext 判读器（2026-11-29 预注册卡 docs/任务卡-阶段1prime-ext-扩样与归因-20261129.md §2，读数冻结）。

R1  corpus-001 三臂检出率阶梯：A（阶段 0 冻结件，循环关）→ 固定 loop（p1fl，v3）→ 假设单（p1bb），
    附 bootstrap 差值 95% CI（固定 loop vs 假设单；假设单 vs A）——描述性，不做通过/不过。
J1-ext corpus-001 假设单 n=10：检出 ≥5/10 且 对 A 差值 bootstrap 95% CI 下界 >0（双条件）。
J2-ext coupon 假设单 n=10：lane=defect 中惯例族 basis 条目=0（load_defects 生产分类器）。
J3-ext token 比值 ≤1.60（n≥5 项目，全部 p1bb 格含扩样）。
J4-ext 本卡新格（p1fl 5 + p1bb 扩样 12）全部终态健康+四表 PASS。
用法：python -I scripts/agentloop_1prime_ext_judge.py
"""
from __future__ import annotations

import json
import random
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from agentloop_1prime_judge import ensure_score, defect_lane_audit  # noqa: E402

CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
DB = ROOT / "data" / "test_agent.db"
A_JUDG = CELLS.parent / "phase0_judgment_5.json"
TOKEN_LINE = 1.60


def _conn():
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_cells(tag: str, key: str) -> list[dict]:
    fs = sorted(CELLS.glob(f"scale_{tag}_{key}_*.json"))
    return [json.loads(f.read_text(encoding="utf-8")) for f in fs]


def detected_of(key: str, tid: int, tag: str, conn) -> bool | None:
    """检出判定（口径同 1'' 判读器）：评分项目=反事实评分 detection_rate≥0.2；
    js/go=签名匹配。corpus-001 A 臂评分件=阶段 0 的 p0a_t{tid}.json。"""
    fails = conn.execute(
        "SELECT nodeid, message FROM test_case_results WHERE task_id=? "
        "AND status='failed'", (tid,)).fetchall()
    if key == "js-calc":
        return any("clamp" in (r["nodeid"] or "").lower() for r in fails)
    if key == "go-api-book":
        return any("delete" in (r["message"] or "").lower()
                   and "want 404" in (r["message"] or "").lower() for r in fails)
    if key in ("corpus-003", "corpus-001"):
        score = ensure_score(key, tid)
        if tag == "p0a":                       # A 臂：阶段 0 评分件（不重算）
            f = ROOT / "data" / "corpus" / key / "g_scores" / f"p0a_t{tid}.json"
            if f.exists():
                try:
                    score = json.loads(f.read_text(encoding="utf-8"))
                except ValueError:
                    score = None
        rate = (score or {}).get("detection_rate")
        return (rate is not None and rate >= 0.2) if rate is not None else None
    return None                                 # coupon：不评分


def boot_ci(hits_a: list[int], hits_b: list[int], n_boot: int = 10000) -> list[float]:
    rng = random.Random(0)
    diffs = []
    for _ in range(n_boot):
        sa = sum(hits_a[rng.randrange(len(hits_a))] for _ in hits_a) / len(hits_a)
        sb = sum(hits_b[rng.randrange(len(hits_b))] for _ in hits_b) / len(hits_b)
        diffs.append(sb - sa)
    diffs.sort()
    return [round(diffs[int(0.025 * n_boot)], 3), round(diffs[int(0.975 * n_boot)] - 1e-9, 3)]


def tokens_of(conn, tid: int) -> int:
    return conn.execute(
        "SELECT COALESCE(SUM(prompt_tokens+completion_tokens),0) t "
        "FROM llm_calls WHERE task_id=?", (tid,)).fetchone()["t"]


def main() -> int:
    conn = _conn()
    a_judg = json.loads(A_JUDG.read_text(encoding="utf-8"))
    out: dict = {}

    # ---- R1：corpus-001 三臂阶梯 ----
    arms = {}
    healthy = True
    for tag in ("p0a", "p1fl", "p1bb"):
        ds = load_cells(tag, "corpus-001")
        hits, toks, ok_all = [], [], True
        for d in ds:
            tid = d["task_id"]
            ft_ok = bool((d.get("four_table") or {}).get("ok"))
            ok_all = ok_all and d["status"] in ("done", "failed") and ft_ok
            det = detected_of("corpus-001", tid, tag, conn)
            hits.append(1 if det else 0)
            toks.append(tokens_of(conn, tid))
        healthy = healthy and ok_all if tag != "p0a" else healthy
        a_rate = ((a_judg.get("table", {}).get("corpus-001", {}).get("a") or {}).get("rate")
                  if tag == "p0a" else None)
        arms[tag] = {"n": len(ds), "detected": sum(hits), "hits": hits,
                     "rate": (round(sum(hits) / len(hits), 3) if hits else None),
                     "a_rate_frozen": a_rate,
                     "tokens_per_cell": (round(sum(toks) / len(toks)) if toks else None)}
    if len(arms["p1fl"]["hits"]) >= 2 and len(arms["p1bb"]["hits"]) >= 2:
        out["R1_boot_fl_vs_bb"] = boot_ci(arms["p1fl"]["hits"], arms["p1bb"]["hits"])
    if len(arms["p0a"]["hits"]) >= 2 and len(arms["p1bb"]["hits"]) >= 2:
        out["R1_boot_bb_vs_A"] = boot_ci(arms["p0a"]["hits"], arms["p1bb"]["hits"])
    out["R1"] = arms

    # ---- J1-ext：corpus-001 假设单 n=10 ----
    bb = arms["p1bb"]
    ci = out.get("R1_boot_bb_vs_A")
    out["J1_ext"] = {"n": bb["n"], "detected": bb["detected"], "rate": bb["rate"],
                     "ci_bb_minus_A": ci,
                     "pass": bool(bb["n"] == 10 and bb["detected"] >= 5
                                  and ci is not None and ci[0] > 0)}

    # ---- J2-ext：coupon 假设单 n=10 ----
    cp_cells = load_cells("p1bb", "coupon-api")
    lane = {"defect_lane": 0, "barred_in_defect_lane": [], "dispute_lane": 0}
    ok_cp = True
    for d in cp_cells:
        ft_ok = bool((d.get("four_table") or {}).get("ok"))
        ok_cp = ok_cp and d["status"] in ("done", "failed") and ft_ok
        b = defect_lane_audit(conn, d["task_id"])
        lane["defect_lane"] += b["defect_lane"]
        lane["barred_in_defect_lane"] += b["barred_in_defect_lane"]
        lane["dispute_lane"] += b["dispute_lane"]
    healthy = healthy and ok_cp
    out["J2_ext"] = {"n": len(cp_cells), "lane_audit": lane,
                     "pass": bool(len(cp_cells) == 10
                                  and not lane["barred_in_defect_lane"])}

    # ---- J3-ext：token 比值（p1bb 全格，n≥5 项目）----
    j3 = {}
    for key in ("js-calc", "go-api-book", "coupon-api", "corpus-003", "corpus-001"):
        ds = load_cells("p1bb", key)
        if len(ds) < 5:
            continue
        toks = [tokens_of(conn, d["task_id"]) for d in ds]
        a_tok = (a_judg.get("table", {}).get(key, {}).get("a") or {}).get("tokens_per_cell")
        if a_tok and toks:
            j3[key] = round(sum(toks) / len(toks) / a_tok, 3)
    out["J3_ext"] = {"ratios": j3, "line": TOKEN_LINE,
                     "pass": bool(j3) and all(v <= TOKEN_LINE for v in j3.values())}

    # ---- J4-ext：本卡新格健康（p1fl 全部 + p1bb 扩样新增格）----
    new_cells = load_cells("p1fl", "corpus-001") + [
        d for d in load_cells("p1bb", "corpus-001") if d["idx"] > 3
    ] + [d for d in load_cells("p1bb", "coupon-api") if d["idx"] > 5]
    ok_new = all(d["status"] in ("done", "failed")
                 and (d.get("four_table") or {}).get("ok") for d in new_cells)
    out["J4_ext"] = {"n_new": len(new_cells), "pass": bool(ok_new and healthy)}
    out["cost_new_chat_price"] = round(sum(
        d.get("cost_yuan_est") or 0 for d in new_cells), 4)
    allpass = out["J1_ext"]["pass"] and out["J2_ext"]["pass"] \
        and out["J3_ext"]["pass"] and out["J4_ext"]["pass"]
    out["verdict"] = ("主读数升'可信'（J1-ext 双条件过）" if allpass
                      else "ext 读数未全过——按卡 §2 如实分级表述（原方向性读数不变）")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    (CELLS.parent / "phase1prime_ext_judgment.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("[written]", CELLS.parent / "phase1prime_ext_judgment.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
