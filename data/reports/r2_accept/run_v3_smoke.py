# -*- coding: utf-8 -*-
"""总包 v3 补格冒烟驱动器（用户执行令 2026-12-02 深夜：A1/A2/B3 各跑 1 格+QP 补 1 格 PHP 格）。

三批（每批 1 格，断点续跑/停车线/高峰闸/402 熔断/旗标快照核对）：
  a1a2 —— db-combo-api（FastAPI+SQLite）：MTA_DB_COMBO=1 + MTA_CONCURRENCY_GEN=1
          一格同时验 A1（写操作自动查库断言）与 A2（并发编排模块生成执行）
  b3   —— ui-idem-defect（幂等缺陷标本页）：MTA_UI_IDEM_B3=1，v2 脚本 dblclick vs
          两次独立 click 对照（标本页带真缺陷，预期测出重复提交）
  qp   —— php-api-book（39 字泛需求，逐字复用 R1b php 格需求）：QP 修复无旗标
          已在生产，若生成脚本自身 TypeError 应走 case_defect/repair_gen 而非假缺陷上报

Q0 四事故格不在本驱动器（复用 run_q0_retest.py --fill，服务切 MTA_EXPECT_ANCHOR=1）。
留档：data/reports/r2_accept/v3s_cell_<key>.json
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
PEAK = [("09:00", "12:00"), ("14:00", "18:00")]

B3_REQ = ("测试订单提交页面的按钮交互功能，重点验证重复点击场景（双击、快速两次点击、"
          "连点多次）下订单只创建一次，不被重复提交。")

PLAN = {
    "a1a2": {"repo": "data/demo/db-combo-api", "req": ("file", "REQUIREMENT.md"),
             "cov": 0.7, "expect_flags": ["db_combo_enabled", "concurrency_gen_enabled"]},
    "b3": {"repo": "data/demo/ui-idem-defect", "req": ("inline", B3_REQ),
           "cov": 0.7, "expect_flags": ["ui_idem_b3_enabled"]},
    "qp": {"repo": "data/demo/php-api-book", "req": ("matrix", "php"),
           "cov": 0.7, "expect_flags": []},
    # a1a2r：路由模式重跑（a1a2 格实锤 loop 管线不经过 l2 契约轨——L2 级须 MTA_LEVELS=1）
    "a1a2r": {"repo": "data/demo/db-combo-api", "req": ("file", "REQUIREMENT.md"),
              "cov": 0.7, "expect_flags": ["db_combo_enabled", "concurrency_gen_enabled"]},
}
PARKING = {"a1a2": 0.12, "b3": 0.12, "qp": 0.10, "a1a2r": 0.12}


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
    return r["token"]


def load_req(spec: tuple) -> str:
    kind, val = spec
    if kind == "file":
        return (ROOT / spec_repo_dir / val).read_text(encoding="utf-8")
    if kind == "inline":
        return val
    if kind == "matrix":
        cells = json.loads((ROOT / "data/reports/l1l2l3_real/matrix_cells.json")
                           .read_text(encoding="utf-8"))
        return next(c for c in cells if c["lang"] == val)["requirement"]
    raise ValueError(kind)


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


def in_peak() -> bool:
    if time.strftime("%a") in ("Sat", "Sun"):
        return False
    now = time.strftime("%H:%M")
    return any(a <= now < b for a, b in PEAK)


def balance_yuan() -> float:
    import os
    req = urllib.request.Request("https://api.deepseek.com/user/balance",
                                 headers={"Authorization": "Bearer "
                                          + os.environ.get("DEEPSEEK_API_KEY", "")})
    return float(json.loads(urllib.request.urlopen(req, timeout=15).read())
                 ["balance_infos"][0]["total_balance"])


def flags_of(tid: int) -> tuple[dict, str | None]:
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


def run_cell(key: str, dev: str, caller: str) -> dict:
    spec = PLAN[key]
    global spec_repo_dir
    spec_repo_dir = str(ROOT / spec["repo"])
    req = load_req(spec["req"])
    t = api("POST", "/api/tasks", caller,
            {"repo_url": spec_repo_dir, "requirement": req,
             "coverage_target": spec["cov"], "name": f"v3s-{key}-1"})
    tid = t["task_id"]
    api("POST", f"/api/tasks/{tid}/confirm", dev)
    api("POST", f"/api/tasks/{tid}/run", dev)
    t0 = time.time()
    terminal = {"done", "failed", "cancelled"}
    row = {}
    while time.time() - t0 < 900:
        row = api("GET", f"/api/tasks/{tid}", dev)
        if row.get("status") in terminal:
            break
        time.sleep(6)
    cost = cost_of_task(tid)
    rec = {"key": key, "task_id": tid, "status": row.get("status"),
           "error": (row.get("error") or "")[:200], "req_chars": len(req),
           "cost_yuan_est": cost, "duration_s": round(time.time() - t0, 1)}
    fl, head = flags_of(tid)
    bad = [k for k in spec["expect_flags"] if not fl.get(k)]
    rec["flags_ok"] = not bad
    rec["flags_missing"] = bad
    rec["git_head"] = head
    (HERE / f"v3s_cell_{key}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[cell] {key} tid={tid} status={rec['status']} cost={cost} "
          f"{rec['duration_s']}s flags_ok={rec['flags_ok']}", flush=True)
    return rec


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] not in PLAN:
        print("usage: python -I run_v3_smoke.py <a1a2|b3|qp>", flush=True)
        return 2
    key = args[0]
    marker = HERE / f"v3s_cell_{key}.json"
    if marker.exists():
        print(f"[skip] {key} 已留档（断点续跑）", flush=True)
        return 0
    if in_peak():
        print("[ABORT] 高峰段禁新格", flush=True)
        return 2
    bal = balance_yuan()
    print(f"[money] 余额 {bal} 本批停车线 {PARKING[key]}", flush=True)
    if bal < 2.0:
        print("[ABORT] 余额<¥2", flush=True)
        return 2
    dev = login("dev", "dev123")
    caller = login("caller", "caller123")
    try:
        rec = run_cell(key, dev, caller)
    except RuntimeError as e:
        msg = str(e)
        if "402" in msg or "401" in msg:
            print(f"[FUSE] {msg} —— 402 熔断", flush=True)
            return 1
        print(f"[ERR] {msg}", flush=True)
        return 1
    if not rec["flags_ok"]:
        print(f"[FUSE] 旗标闸不过（缺 {rec['flags_missing']}）——服务未带本批旗标", flush=True)
        return 2
    if rec["cost_yuan_est"] > PARKING[key]:
        print(f"[STOP] 单格 {rec['cost_yuan_est']} 超本批停车线 {PARKING[key]}（如实记）", flush=True)
        return 1
    print("[done]", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
