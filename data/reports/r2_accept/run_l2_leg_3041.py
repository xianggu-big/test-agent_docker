# -*- coding: utf-8 -*-
"""A1/A2 冒烟第 3 轮（最后一轮）：直接调 run_l2_task(3041) 跑 L2 契约级。

背景：3040（loop 格）与 3041（MTA_LEVELS 格）都证明队列 worker 直调 run_task，
L2 级在现有生产路径不可达（LEVELS 接力是死代码）。本脚本绕过队列，在独立进程
直接驱动 L2 子图（provision→generate→run→judge），验证 A1 组合断言与 A2 并发
编排的接线在真实容器里能跑通。

前置：tid 3041 已有完成且通过的 L1（11 用例全过）；服务不必在跑（L2 leg 自起容器）。
用法：MTA_DB_COMBO=1 MTA_CONCURRENCY_GEN=1 python -I run_l2_leg_3041.py
"""
import json
import sys
import time

sys.path.insert(0, r"D:\test agent_docker")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from test_agent import config  # noqa: E402
print(f"[flags] DB_COMBO={config.DB_COMBO_ENABLED} "
      f"CONCURRENCY_GEN={config.CONCURRENCY_GEN_ENABLED} "
      f"LEVELS={config.LEVELS_ENABLED}", flush=True)
assert config.DB_COMBO_ENABLED and config.CONCURRENCY_GEN_ENABLED, "服务外进程需带 env 旗标"

from test_agent.graph.l2 import run_l2_task  # noqa: E402

t0 = time.time()
out = run_l2_task(3041)
print(f"[l2] wall={time.time() - t0:.0f}s out={json.dumps(out, ensure_ascii=False)[:300]}",
      flush=True)

# 机制取证：L2 契约脚本是否含 A1/A2 标记
import sqlite3  # noqa: E402
conn = sqlite3.connect(r"D:\test agent_docker\data\test_agent.db")
conn.row_factory = sqlite3.Row
rows = conn.execute(
    "SELECT id, framework, content FROM test_scripts WHERE task_id=3041 "
    "ORDER BY id DESC LIMIT 1").fetchall()
ok = True
for s in rows:
    t = s["content"] or ""
    print(f"[script {s['id']}] len={len(t)}")
    for marker in ("db 组合断言[落库]", "db 组合断言[不落库]", "_db_count_orders",
                   "ThreadPoolExecutor", "test_concurrent_", "并发编排[无5xx]"):
        hit = marker in t
        ok = ok and hit
        print(f"   [{'OK' if hit else 'MISS'}] {marker}")
l2cases = conn.execute(
    "SELECT status, COUNT(*) n FROM test_case_results WHERE task_id=3041 "
    "AND level='L2' GROUP BY status").fetchall()
print("[cases L2]", {r["status"]: r["n"] for r in l2cases}, flush=True)
sys.exit(0 if ok else 1)
