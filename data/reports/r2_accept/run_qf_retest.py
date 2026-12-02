# -*- coding: utf-8 -*-
"""QF 复测批驱动器（预注册卡=docs/闲时总包v3-待办清单-20261202.md §QF，跑前冻结）。

coupon×L2 明示需求 5 格（需求=tid 3007 requirement_text 逐字）+ corpus-001 对照 5 格
（需求=tid 2936 requirement_text 逐字）。判据见 scripts/qf_judge.py（误报 0/5；
corpus-001 评分 ≥4/5）。样式照 run_scale.py/run_sixlang.py：停车线/高峰闸/402 熔断/
断点续跑/四表检查。

用法：
  python -I run_qf_retest.py --smoke    # 1 格冒烟（coupon#1，核四表+旗标）
  python -I run_qf_retest.py --fill     # 放量余格（断点续跑）
留档：data/reports/r2_accept/qf_cell_<key>_<idx>.json
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = "http://127.0.0.1:8000"
PROD_DB = ROOT / "data" / "test_agent.db"
HERE = Path(__file__).parent
PRICE = {"deepseek-chat": (1, 2), "deepseek-reasoner": (4, 16)}
PARKING_YUAN = 0.30
PEAK = [("09:00", "12:00"), ("14:00", "18:00")]

# baseline=需求逐字来源（3007=coupon L2 明示；2936=corpus-001 泛需求 39 字）
PLAN = [
    ("coupon-api", "data/demo/L2场景-coupon-api", 3007, 1),
    ("coupon-api", "data/demo/L2场景-coupon-api", 3007, 2),
    ("coupon-api", "data/demo/L2场景-coupon-api", 3007, 3),
    ("coupon-api", "data/demo/L2场景-coupon-api", 3007, 4),
    ("coupon-api", "data/demo/L2场景-coupon-api", 3007, 5),
    ("corpus-001", "data/corpus/corpus-001/project", 2936, 1),
    ("corpus-001", "data/corpus/corpus-001/project", 2936, 2),
    ("corpus-001", "data/corpus/corpus-001/project", 2936, 3),
    ("corpus-001", "data/corpus/corpus-001/project", 2936, 4),
    ("corpus-001", "data/corpus/corpus-001/project", 2936, 5),
]
FLAGS_ON = ["agent_loop_enabled", "run_ledger_enabled", "loop_router_enabled",
            "hyp_gate_enabled", "convention_exempt_enabled", "hypothesis_sheet_enabled",
            "basis_inherit_enabled", "expect_basis_audit_enabled", "basis_scope_enabled"]


def api(method: str, path: str, token: str, body: dict | None = None) -> dict:
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + token})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=30).read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:200]
        raise RuntimeError(f"{method} {path} → HTTP {e.code}: {detail}") from e


def login(user: str, pwd: str) -> str:
    r = api("POST", "/api/login", "", {"username": user, "password": pwd})
    return r["access_token"]


def req_of(baseline: int) -> str:
    conn = sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT requirement_text FROM test_tasks WHERE id=?",
                            (baseline,)).fetchone()[0]
    finally:
        conn.close()


def cost_of_task(tid: int) -> float:
    conn = sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT model, prompt_tokens, completion_tokens FROM llm_calls "
                            "WHERE task_id=?", (tid,)).fetchall()
    finally:
        conn.close()
    yuan = 0.0
    for model, p, cm in rows:
        price = PRICE.get(model, PRICE["deepseek-chat"])
        yuan += (p or 0) / 1e6 * price[0] + (cm or 0) / 1e6 * price[1]
    return round(yuan, 4)


def spent_so_far() -> float:
    total = 0.0
    for f in HERE.glob("qf_cell_*.json"):
        total += json.loads(f.read_text(encoding="utf-8")).get("cost_yuan_est", 0.0)
    return round(total, 4)


def in_peak() -> bool:
    if time.strftime("%a") in ("Sat", "Sun"):
        return False
    now = time.strftime("%H:%M")
    return any(a <= now < b for a, b in PEAK)


def balance_yuan() -> float:
    req = urllib.request.Request("https://api.deepseek.com/user/balance",
                                 headers={"Authorization": "Bearer "
                                          + __import__("os").environ.get("DEEPSEEK_API_KEY", "")})
    return float(json.loads(urllib.request.urlopen(req, timeout=15).read())
                 ["balance_infos"][0]["total_balance"])


def flags_of(tid: int) -> tuple[dict, str | None]:
    """旗标快照真源=库内 agent_runs.config_json（sixlang 先例同款）。"""
    conn = sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT config_json FROM agent_runs WHERE task_id=? "
                           "ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        return {}, None
    cfg = json.loads(row[0])
    return cfg.get("flags") or {}, cfg.get("git_head")


def run_cell(key: str, repo: str, baseline: int, idx: int,
             dev_token: str, caller_token: str) -> dict:
    req = req_of(baseline)
    t = api("POST", "/api/tasks", caller_token,
            {"repo_url": str(ROOT / repo), "requirement": req,
             "coverage_target": 0.7, "name": f"qf-{key}-{idx}"})
    tid = t["task_id"]
    api("POST", f"/api/tasks/{tid}/confirm", dev_token)
    r = api("POST", f"/api/tasks/{tid}/run", dev_token)
    t0 = time.time()
    terminal = {"done", "failed", "cancelled"}
    row = {}
    while time.time() - t0 < 900:
        row = api("GET", f"/api/tasks/{tid}", dev_token)
        if row.get("status") in terminal:
            break
        time.sleep(6)
    rec = {"key": key, "idx": idx, "baseline_req": baseline, "req_chars": len(req),
           "task_id": tid, "status": row.get("status"),
           "error": (row.get("error") or "")[:200],
           "cost_yuan_est": cost_of_task(tid),
           "duration_s": round(time.time() - t0, 1)}
    (HERE / f"qf_cell_{key}_{idx}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[cell] {key}#{idx} tid={tid} status={rec['status']} "
          f"cost={rec['cost_yuan_est']} {rec['duration_s']}s", flush=True)
    return rec


def main() -> int:
    args = sys.argv[1:]
    smoke = "--smoke" in args
    dev = login("dev", "dev123")
    caller = login("caller", "caller123")
    if in_peak():
        print("[ABORT] 高峰段禁新格", flush=True)
        return 2
    bal = balance_yuan()
    spent = spent_so_far()
    print(f"[money] 余额 {bal} 已花 {spent} 停车线 {PARKING_YUAN}", flush=True)
    if bal < 2.0 or spent >= PARKING_YUAN:
        print("[ABORT] 余额<¥2 或触停车线", flush=True)
        return 2
    plan = PLAN[:1] if smoke else PLAN
    for key, repo, baseline, idx in plan:
        marker = HERE / f"qf_cell_{key}_{idx}.json"
        if marker.exists():
            print(f"[skip] {key}#{idx} 已留档（断点续跑）", flush=True)
            continue
        if spent_so_far() >= PARKING_YUAN:
            print("[STOP] 触停车线，停批", flush=True)
            return 1
        try:
            rec = run_cell(key, repo, baseline, idx, dev, caller)
        except RuntimeError as e:
            msg = str(e)
            if "402" in msg or "401" in msg:
                print(f"[FUSE] {msg} —— 402 熔断停批", flush=True)
                return 1
            print(f"[ERR] {msg} 继续", flush=True)
            continue
        # 旗标闸：首格跑完核 9 开旗标+git_head（服务未带新默认态立即熔断）
        fl, head = flags_of(rec["task_id"])
        bad = [k for k in FLAGS_ON if not fl.get(k)]
        if bad:
            print(f"[FUSE] 旗标闸不过（缺 {bad}，git_head={head}）——服务未带新默认态", flush=True)
            return 2
        if smoke:
            print(f"[smoke] flags OK git_head={head}，可放量 --fill", flush=True)
    print(f"[done] 总花 {spent_so_far()} / 停车线 {PARKING_YUAN}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
