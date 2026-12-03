# -*- coding: utf-8 -*-
"""三包验收批驱动器（预注册卡 docs/任务卡-三包验收批预注册-20261203.md §4；2026-12-03）。

照 data/reports/agentloop_scale/run_scale.py 改造（原文件不动）：按批计划下发格、
停车线/高峰闸/断点续跑/格级 900s 超时全保留；需求从预注册卡代码围栏逐字抽取。

用法：
  python -I run_accept.py --batch q6 --smoke          # 批内先 1 格冒烟
  python -I run_accept.py --batch q6                  # 放量（断点续跑：已留档格跳过）
  python -I run_accept.py --batch q6 --dry            # 只列计划不烧钱
留档：data/reports/r2_accept/cells/accept_<tag>_<key>_<idx>.json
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
CELLS = HERE / "cells"
CARD = ROOT / "docs" / "任务卡-三包验收批预注册-20261203.md"
PRICE = {"deepseek-chat": (1, 2), "deepseek-reasoner": (4, 16)}
PEAK_START = ("09:00", "14:00")   # 用户硬规则：高峰=09-12 与 14-18，禁下新格
PEAK_END = ("12:00", "18:00")

PROJECTS = {
    "db-combo-api": {"repo": "data/demo/db-combo-api"},
    "go-api-book": {"repo": "data/demo/go-api-book"},
    "ui-form-hub": {"repo": "data/demo/ui-form-hub"},
    "ui-spa-nav": {"repo": "data/demo/ui-spa-nav"},
    "ui-idem-defect": {"repo": "data/demo/ui-idem-defect"},
}

# 批计划（预注册卡 §1 冻结）：key → 格数；批停车线（元）
BATCHES = {
    "q6": {"plan": [("db-combo-api", 6), ("go-api-book", 2)], "parking": 1.6},
    "q10": {"plan": [("ui-form-hub", 3), ("ui-spa-nav", 3), ("ui-idem-defect", 2)],
            "parking": 0.8},
    "q14": {"plan": [("ui-form-hub", 4), ("ui-spa-nav", 2)], "parking": 0.8},
}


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


def req_from_card(key: str) -> str:
    """从预注册卡「**需求·<key>**」锚后的代码围栏逐字抽取（不手工复制）。"""
    lines = CARD.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(f"**需求·{key}**"))
    f_from = next(i for i in range(start, len(lines)) if lines[i].startswith("```"))
    f_to = next(i for i in range(f_from + 1, len(lines)) if lines[i].startswith("```"))
    body = "\n".join(lines[f_from + 1:f_to]).strip()
    assert body, f"预注册卡需求块为空：{key}"
    return body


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


def spent_so_far(tag: str) -> float:
    total = 0.0
    for f in CELLS.glob(f"accept_{tag}_*.json"):
        total += json.loads(f.read_text(encoding="utf-8")).get("cost_yuan_est", 0.0)
    return round(total, 4)


def in_peak() -> bool:
    if time.strftime("%a") in ("Sat", "Sun"):
        return False            # 周末全天无高峰（2026-11-28 用户令）
    now = time.strftime("%H:%M")
    return any(a <= now < b for a, b in zip(PEAK_START, PEAK_END))


def run_cell(key: str, idx: int, tag: str, dev_token: str, caller_token: str) -> dict:
    req = req_from_card(key)
    t = api("POST", "/api/tasks", caller_token,
            {"repo_url": str(ROOT / PROJECTS[key]["repo"]), "requirement": req,
             "coverage_target": 0.7, "name": f"accept-{tag}-{key}-{idx}"})
    tid = t["task_id"]
    api("POST", f"/api/tasks/{tid}/confirm", dev_token)
    api("POST", f"/api/tasks/{tid}/run", dev_token)
    t0 = time.time()
    terminal = {"done", "failed", "cancelled"}
    row = {}
    while time.time() - t0 < 900:                     # 格级 15 分钟超时
        row = api("GET", f"/api/tasks/{tid}", dev_token)
        if row.get("status") in terminal:
            break
        time.sleep(6)
    cost = cost_of_task(tid)
    rec = {"key": key, "idx": idx, "tag": tag, "task_id": tid,
           "status": row.get("status"), "error": (row.get("error") or "")[:200],
           "stop_reason": (row.get("stop_reason") or "")[:200],
           "cost_yuan_est": cost, "duration_s": round(time.time() - t0, 1)}
    (CELLS / f"accept_{tag}_{key}_{idx}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[cell] {key}#{idx} tid={tid} status={rec['status']} cost≈¥{cost} "
          f"stop={rec['stop_reason'][:60]}", flush=True)
    return rec


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", required=True, choices=sorted(BATCHES))
    ap.add_argument("--smoke", action="store_true", help="只跑批内第 1 格（冒烟）")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--parking-cap", type=float, default=0.0,
                    help=">0 时用 min(批线, 该值) 覆盖停车线（全局余额硬停传 余额−1）")
    args = ap.parse_args()
    batch = BATCHES[args.batch]
    parking = min(batch["parking"], args.parking_cap) if args.parking_cap > 0 \
        else batch["parking"]
    CELLS.mkdir(parents=True, exist_ok=True)

    plan = []
    for key, n in batch["plan"]:
        plan += [(key, i) for i in range(1, n + 1)]
    if args.smoke:
        plan = plan[:1]
    if args.dry:
        print(f"[accept] 批 {args.batch} 计划 {len(plan)} 格；已花费 ¥{spent_so_far(args.batch)}；"
              f"停车线 ¥{parking}")
        for key, idx in plan:
            mark = ("已留档" if (CELLS / f"accept_{args.batch}_{key}_{idx}.json").exists()
                    else "待跑")
            print(f"  {key}#{idx} {mark} 需求 {len(req_from_card(key))} 字")
        print("[accept] dry 完成——未烧钱")
        return 0

    def _login(user: str, pwd: str) -> str:
        body = json.dumps({"username": user, "password": pwd}).encode()
        req = urllib.request.Request(BASE + "/api/login", data=body,
                                     headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=15).read())["token"]

    dev_token = _login("dev", "dev123")
    ledger = json.loads(urllib.request.urlopen(
        urllib.request.Request(BASE + "/api/runs?limit=1",
                               headers={"Authorization": "Bearer " + dev_token}),
        timeout=10).read())
    if not ledger.get("ledger_enabled"):
        print("[accept] 生产 server 账本未开——先带预注册卡 §3 旗标重启服务")
        return 2
    caller_token = _login("caller", "caller123")

    print(f"[accept] 批 {args.batch} 计划 {len(plan)} 格；已花费 ¥{spent_so_far(args.batch)}；"
          f"停车线 ¥{parking}")
    for key, idx in plan:
        out = CELLS / f"accept_{args.batch}_{key}_{idx}.json"
        if out.exists():
            print(f"[skip] {key}#{idx} 已留档")
            continue
        if in_peak():
            print(f"[gate] 高峰段 {time.strftime('%H:%M')}——停新格，在途跑完即止")
            break
        if spent_so_far(args.batch) + 0.05 > parking:
            print(f"[gate] 触停车线 ¥{spent_so_far(args.batch)}——停止放量")
            break
        rec = run_cell(key, idx, args.batch, dev_token, caller_token)
        # 合法终态=done/failed（LEVELS stop 判决按既有映射落 failed，如 3055 冒烟格：
        # 并发用例真跑+预期审计诚实降争议——是机制证据不是事故；照六语言 18/18 合法终态口径）
        if rec["status"] not in ("done", "failed"):
            print("[accept] 格未正常终态——停火取证（判读器定责后人工决定续否）")
            break
    total = spent_so_far(args.batch)
    print(f"[accept] 批 {args.batch} 累计花费 ¥{total} / 停车线 ¥{parking}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
