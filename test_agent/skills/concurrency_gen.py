# -*- coding: utf-8 -*-
"""concurrency_gen：L2 并发编排用例生成（总包 v3·A2，2026-12-02；旗标 MTA_CONCURRENCY_GEN 默认关）。

必测清单卡 §三包A·A2：容器内 ThreadPoolExecutor 并发编排，解锁 B-B4/B5/B6（P0 三连）。

oracle 设计（本模块核心取舍，全部零 LLM 可判定）：
- **无 5xx**：并发下 5xx=robustness 缺陷（普适，全部并发用例断言）；
- **一致性 oracle**（普适正确）：N 并发同 payload → 2xx 成功数 == db 新增行数
  （超卖/幻影成功/唯一约束失效全部表现为"响应与落库不一致"——这是能区分
  幂等/非幂等实现又不会把合法无约束端点误报的普适形态；2xx=1 且行=1（有唯一
  约束）与 2xx=N 且行=N（无约束）都算 PASS）；
- **上限 oracle**（B-B5 专用，显式声明）：expected_max_success 由调用方显式给出
  （库存语义契约无法自动识别，猜字段名=误报风险，v1 不猜）——2xx 数 ≤ 上限；
- **重复键语义**（B-B4/B-B6 专用）：expected_unique=True 显式声明 → 2xx 数 ≤1。
db_combo=None（无 db 探测）→ 只断无 5xx + 2xx 数一致面降级为"如实记录成功数"
（诚实边界：响应面一致性无库不可判，不硬断）。
"""
import json

N_CONCURRENT = 8          # 并发数（卡面 N=8； ThreadPoolExecutor 容器内核数无关）


def render_concurrency_module(endpoints: list[dict], base_url: str,
                              db_combo: dict | None = None,
                              specs: list[dict] | None = None) -> tuple[str, list[dict]]:
    """渲染并发编排 pytest 模块。specs=[{route, payload, kind, expected_max_success?,
    expected_unique?, table?}]——kind ∈ unique（B-B4/B6）/ stock（B-B5）。
    返回 (代码全文, 用例记录)。db_combo 提供 db_file/tables 时发一致性断言。"""
    lines = ['"""AI 并发编排用例（A2 · ThreadPoolExecutor）"""',
             "import concurrent.futures", "import jsonschema", "import requests", "",
             f'BASE = "{base_url}"', f"N = {N_CONCURRENT}", ""]
    db_file = (db_combo or {}).get("db_file")
    lines += [f'_DB_FILE = {json.dumps(db_file) if db_file else None}', ""]
    cases: list[dict] = []
    seen_names: set[str] = set()
    for sp in (specs or []):
        ep = next((e for e in endpoints
                   if f"{e['method']} {e['path']}" == sp["route"]), None)
        if not ep or ep["method"] != "POST":
            continue                                  # v1 只编排 POST 写端点
        payload = sp.get("payload") or {}
        table = sp.get("table") or ""
        kind = sp.get("kind", "unique")
        ident = "".join(ch if ch.isalnum() else "_" for ch in
                        f"{sp['route']}_{kind}")        # 非法字符全替 _（函数名合法）
        fname_base = f"test_concurrent_{ident}_并发编排"
        fname = fname_base
        i = 2
        while fname in seen_names:
            fname = f"{fname_base}_{i}"
            i += 1
        seen_names.add(fname)
        db_pre = ""
        if db_file and table:
            db_pre = ["    import sqlite3 as _s",
                      "    _conn = _s.connect(_DB_FILE, timeout=10)",
                      "    # 基线必须在并发请求前取（N0 在后取 = 恒 0 恒假，2026-12-02 自测实锤修正）",
                      "    _n0 = _conn.execute("
                      f"\"SELECT COUNT(*) FROM {table}\").fetchone()[0]",
                      ""]
        body = [f"def {fname}():",
                "    payload = " + json.dumps(payload, ensure_ascii=False, default=str)]
        body += db_pre
        body += ["",
                 "    def _fire(_):",
                 "        return requests.post(BASE + "
                 + json.dumps(ep["path"]) + ", json=payload, timeout=15)",
                 "",
                 "    with concurrent.futures.ThreadPoolExecutor(max_workers=N) as ex:",
                 "        rs = list(ex.map(_fire, range(N)))",
                 "    codes = [r.status_code for r in rs]",
                 "    ok = [c for c in codes if 200 <= c < 300]",
                 "    assert not any(c >= 500 for c in codes), (",
                 "        f'并发下出现 5xx：{codes}'"
                 ")   # 并发编排[无5xx]"]
        if db_file and table:
            body += ["    _n1 = _conn.execute("
                     f"\"SELECT COUNT(*) FROM {table}\").fetchone()[0]",
                     "    _conn.close()",
                     "    # 一致性 oracle：2xx 成功数 == 落库新增行数（超卖/幻影成功/唯一失效全表现为不一致）",
                     "    assert len(ok) == _n1 - _n0, (",
                     "        f'并发响应与落库不一致：2xx={len(ok)} 新增行={_n1 - _n0} 码面={codes}'"
                     ")   # 并发编排[一致性]"]
        else:
            body += ["    # 无 db 探测：一致性降级为成功数如实记录（响应面无库不可判，不硬断）",
                     "    assert ok, f'并发全失败：{codes}'"]
        if sp.get("expected_unique"):
            body += ["    assert len(ok) <= 1, (",
                     "        f'并发重复生效：{len(ok)} 个 2xx（期望唯一/幂等）'"
                     ")   # 并发编排[唯一]"]
        if sp.get("expected_max_success") is not None:
            body += [f"    assert len(ok) <= {int(sp['expected_max_success'])}, (",
                     "        f'并发超上限：{len(ok)} 个 2xx'"
                     ")   # 并发编排[上限]"]
        lines += body
        lines.append("")
        cases.append({"name": fname, "method": "并发编排", "route": sp["route"],
                      "kind": kind, "n": N_CONCURRENT,
                      "expected": sp.get("expected", "并发编排"),
                      "expected_basis": "源码推导",
                      "input": payload})
    return "\n".join(lines) + "\n", cases
