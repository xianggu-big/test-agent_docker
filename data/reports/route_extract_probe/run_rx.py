# -*- coding: utf-8 -*-
"""全语言接口测试补测批驱动器（预注册卡 docs/任务卡-全语言接口测试补测批-20261204.md；2026-12-04）。

照 data/reports/r2_accept/run_accept.py 改造（原文件不动）：停车线/高峰闸/断点续跑/
格级超时全保留；需求从 20261203 预注册卡的 go-api-book 基线块逐字抽取。
每格终态后抓 test_levels 的 L2 行、[L2·…] 消息、账本旗标快照一起落档。

用法：
  python run_rx.py --lang js              # 该语言 1 格
  python run_rx.py --all                  # 四语言顺序各 1 格（js → ts → php → java）
  python run_rx.py --lang java --timeout 1500
留档：data/reports/route_extract_probe/cells/rx_<lang>_<idx>.json
"""
from __future__ import annotations

import argparse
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
CELLS = HERE / "cells"
CARD = ROOT / "docs" / "任务卡-三包验收批预注册-20261203.md"
PRICE = {"deepseek-chat": (1, 2), "deepseek-reasoner": (4, 16)}
PEAK_START = ("09:00", "14:00")   # 用户硬规则：高峰=09-12 与 14-18，禁下新格
PEAK_END = ("12:00", "18:00")
PARKING = 1.0                     # 预注册卡：批停车线 ¥1.0

LANGS = {
    "js": "data/demo/js-api-book",
    "ts": "data/demo/ts-api-book",
    "php": "data/demo/php-api-book",
    "java": "data/demo/java-api-book",
}
EXPECT_SOURCE = {"js": "js_route", "ts": "js_route", "php": "php_route", "java": "java_route"}
EXPECT_ENDPOINTS = 4


def api(method: str, path: str, token: str | None = None, body: dict | None = None) -> dict:
    data = json.dumps(body or {}).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        return json.loads(urllib.request.urlopen(req, timeout=30).read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:200]
        raise RuntimeError(f"{method} {path} → HTTP {e.code}: {detail}") from e


def login(user: str, pwd: str) -> str:
    return api("POST", "/api/login", body={"username": user, "password": pwd})["token"]


def baseline_requirement() -> str:
    """从 20261203 预注册卡「**需求·go-api-book**」锚后的代码围栏逐字抽取（不手工复制）。"""
    lines = CARD.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("**需求·go-api-book**"))
    f_from = next(i for i in range(start, len(lines)) if lines[i].startswith("```"))
    f_to = next(i for i in range(f_from + 1, len(lines)) if lines[i].startswith("```"))
    body = "\n".join(lines[f_from + 1:f_to]).strip()
    assert body, "基线需求块为空"
    return body


def balance_yuan() -> float:
    from test_agent.skills.llm_profile import effective_key
    req = urllib.request.Request("https://api.deepseek.com/user/balance",
                                 headers={"Authorization": "Bearer " + effective_key()})
    return float(json.loads(urllib.request.urlopen(req, timeout=15).read())
                 ["balance_infos"][0]["total_balance"])


def in_peak() -> bool:
    if time.strftime("%a") in ("Sat", "Sun"):
        return False            # 周末全天无高峰（2026-11-28 用户令）
    now = time.strftime("%H:%M")
    return any(a <= now < b for a, b in zip(PEAK_START, PEAK_END))


def spent() -> float:
    total = 0.0
    for f in CELLS.glob("rx_*.json"):
        total += json.loads(f.read_text(encoding="utf-8")).get("cost_yuan_est", 0.0)
    return round(total, 4)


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


def l2_evidence(tid: int) -> dict:
    """L2 腿结论 + [L2·…] 消息 + 账本旗标快照（L2 结论不进任务级，只能从这里读）。

    注意：L2 腿在**自己的会话**里写消息（run_l2_task 新开会话）——只查 L1 的 session_id
    会拿到 0 条（本驱动器首跑实锤）。故按任务的全部会话聚合。
    """
    conn = sqlite3.connect(f"file:{PROD_DB.as_posix()}?mode=ro", uri=True)
    try:
        leg = conn.execute(
            "SELECT strategy,status,verdict,stop_reason,summary,started_at,finished_at "
            "FROM test_levels WHERE task_id=? AND level='L2'", (tid,)).fetchone()
        runs = conn.execute("SELECT session_id,config_json FROM agent_runs WHERE task_id=? "
                            "ORDER BY id", (tid,)).fetchall()
        msgs: list[str] = []
        if leg and leg[5]:
            # L2 腿在自己的会话里写消息（agent_runs 不记那条会话，trace_from 又存的是别处
            # 的旧 id）——改按腿级时间窗取 [L2·…] 前缀消息；本驱动器单格串行，不串任务。
            if leg[6]:
                msgs = [r[0] for r in conn.execute(
                    "SELECT content FROM agent_messages WHERE content LIKE '[L2·%' "
                    "AND created_at >= ? AND created_at <= ? ORDER BY id", (leg[5], leg[6]))]
            else:
                msgs = [r[0] for r in conn.execute(
                    "SELECT content FROM agent_messages WHERE content LIKE '[L2·%' "
                    "AND created_at >= ? ORDER BY id", (leg[5],))]
    finally:
        conn.close()
    flags = json.loads(runs[-1][1]).get("flags") if runs and runs[-1][1] else None
    out = {"l2_messages": msgs, "ledger_flags": flags,
           "l2_leg": dict(zip(("strategy", "status", "verdict", "stop_reason", "summary",
                               "started_at", "finished_at"), leg)) if leg else None}
    if leg:
        try:
            out["l2_summary"] = json.loads(leg[4] or "{}")
        except json.JSONDecodeError:
            out["l2_summary"] = {"raw": leg[4]}
    return out


def judge(lang: str, ev: dict) -> dict:
    """预注册判据 J1~J4（纯函数；J4 的定性只能人工读失败断言，这里只给计数）。"""
    leg, summary = ev.get("l2_leg") or {}, ev.get("l2_summary") or {}
    text = "\n".join(ev.get("l2_messages") or [])
    n_eps = int(summary.get("endpoints_total") or 0)
    ran = int(summary.get("passed") or 0) + int(summary.get("failed") or 0)
    j1 = (leg.get("status") != "skipped" and "no_spec" not in (leg.get("stop_reason") or "")
          and n_eps == EXPECT_ENDPOINTS and EXPECT_SOURCE[lang] in text)
    j2 = "[L2·provision]" in text and "服务就绪" in text
    j3 = ran >= 1 and leg.get("status") != "skipped" and "无可执行用例" not in (leg.get("stop_reason") or "")
    return {"J1_found_endpoints": j1, "J2_service_ready": j2, "J3_tests_ran": j3,
            "failed": int(summary.get("failed") or 0), "passed": int(summary.get("passed") or 0),
            "endpoints_total": n_eps, "exec_pass": j1 and j2 and j3}


def run_cell(lang: str, idx: int, timeout: int, dev: str, caller: str) -> dict:
    req = baseline_requirement()
    t = api("POST", "/api/tasks", caller,
            {"repo_url": str(ROOT / LANGS[lang]), "requirement": req,
             "coverage_target": 0.7, "name": f"rx-{lang}-{idx}"})
    tid = t["task_id"]
    api("POST", f"/api/tasks/{tid}/confirm", dev)
    api("POST", f"/api/tasks/{tid}/run", dev)
    t0 = time.time()
    terminal = {"done", "failed", "cancelled"}
    row: dict = {}
    while time.time() - t0 < timeout:
        row = api("GET", f"/api/tasks/{tid}", dev)
        if row.get("status") in terminal:
            break
        time.sleep(6)
    ev = wait_l2(tid, budget=240)     # L2 在 L1 终态后才接力：等腿级终态再取证
    rec = build_record(lang, idx, tid, row, t0, ev)
    CELLS.mkdir(parents=True, exist_ok=True)
    (CELLS / f"rx_{lang}_{idx}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    report(rec)
    return rec


def wait_l2(tid: int, budget: int = 240) -> dict:
    """等 L2 腿到终态（非 running/None）再取证；超时如实返回当前态（不伪造终态）。"""
    deadline = time.time() + budget
    while time.time() < deadline:
        ev = l2_evidence(tid)
        leg = ev.get("l2_leg") or {}
        if leg.get("status") not in (None, "running"):
            return ev
        time.sleep(5)
    return l2_evidence(tid)


def build_record(lang: str, idx: int, tid: int, row: dict, t0: float, ev: dict) -> dict:
    return {"lang": lang, "idx": idx, "task_id": tid,
            "status": (row or {}).get("status"),
            "error": ((row or {}).get("error") or "")[:200],
            "cost_yuan_est": cost_of_task(tid), "duration_s": round(time.time() - t0, 1),
            **ev, "judge": judge(lang, ev)}


def report(rec: dict) -> None:
    j = rec["judge"]
    leg = rec.get("l2_leg") or {}
    print(f"[cell] {rec['lang']}#{rec['idx']} tid={rec['task_id']} status={rec['status']} "
          f"cost≈¥{rec['cost_yuan_est']} {rec['duration_s']}s | J1={j['J1_found_endpoints']} "
          f"J2={j['J2_service_ready']} J3={j['J3_tests_ran']} | eps={j['endpoints_total']} "
          f"passed={j['passed']} failed={j['failed']} | "
          f"leg={leg.get('status')}/{leg.get('verdict')}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", choices=sorted(LANGS))
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--idx", type=int, default=1)
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--tid", type=int, help="事后补录：不点火，只从库内读该任务取证并写格记录")
    args = ap.parse_args()
    if args.tid:
        lang = args.lang
        ev = wait_l2(args.tid, budget=300)
        row = api("GET", f"/api/tasks/{args.tid}", login("dev", "dev123"))
        rec = build_record(lang, args.idx, args.tid, row, time.time(), ev)
        CELLS.mkdir(parents=True, exist_ok=True)
        (CELLS / f"rx_{lang}_{args.idx}.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        report(rec)
        return 0
    plan = list(LANGS) if args.all else [args.lang]
    if in_peak():
        print(f"[gate] 高峰段 {time.strftime('%H:%M')}——禁下新格")
        return 2
    bal = balance_yuan()
    parking = min(PARKING, round(bal - 1.0, 2))
    print(f"[rx] 余额 ¥{bal}；批停车线 ¥{parking}（已花 ¥{spent()}）", flush=True)
    if parking <= 0.05:
        print("[gate] 余额不足——不点火")
        return 2
    ledger = api("GET", "/api/runs?limit=1", login("dev", "dev123"))
    if not ledger.get("ledger_enabled"):
        print("[rx] 生产 server 账本未开——先带旗标重启服务")
        return 2
    dev, caller = login("dev", "dev123"), login("caller", "caller123")
    for lang in plan:
        if (CELLS / f"rx_{lang}_{args.idx}.json").exists():
            print(f"[skip] {lang}#{args.idx} 已留档")
            continue
        if in_peak():
            print(f"[gate] 高峰段 {time.strftime('%H:%M')}——停新格")
            break
        if spent() + 0.05 > parking:
            print(f"[gate] 触停车线 ¥{spent()}——停止放量")
            break
        timeout = max(args.timeout, 1500) if lang == "java" else args.timeout
        try:
            rec = run_cell(lang, args.idx, timeout, dev, caller)
        except RuntimeError as e:
            if "402" in str(e) or "401" in str(e):
                print(f"[FUSE] {e} —— 402 熔断")
                return 1
            raise
        if rec["status"] not in ("done", "failed"):
            print("[rx] 格未正常终态——停火取证")
            break
    print(f"[rx] 批累计花费 ¥{spent()} / 停车线 ¥{parking}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
