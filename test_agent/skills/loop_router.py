# -*- coding: utf-8 -*-
"""阶段 2·D5 难度路由闸（2026-11-30 设计方案-阶段2扩充 §4；MTA_LOOP_ROUTER 默认关）。

两道闸，全零 LLM：
- **闸 1 预判**（strategy 入口）：纯函数，只看需求文本 + analyze 落下的 ``state["index_hit"]``
  （S2=索引命中 kind）。信号 S1（需求子句可溯率）需要索引文档，strategy 节点拿不到
  → 本实现把 S1 记 None，S3（具体度：数字/状态码/模糊词/字数）按需求文本算。
  阈值 ``config.LOOP_ROUTER_GATE1``：``None`` ⇒ 恒判「难」（退化成全程开循环，宁多开不漏检）。
- **闸 2 复判**（evaluate 首轮后）：``gate2(conn, tid, state)`` 读 test_cases 算首轮用例数，
  覆盖率取 evaluate 当轮 ``state["coverage_line"]``。阈值 ``config.LOOP_ROUTER_GATE2``
  候选 ``coverage_line > 0.985 ∧ n_cases > 26.5 → 难``（A1 回测「方向性」，难格全为
  corpus-001、同批选阈）。``None`` ⇒ 恒判「易」（闸 2 关，路由维持原逻辑）。

决策只写 state/out 的 ``agent_route`` 与账本 ``agent_runs.route_json``；**永不改 verdict**。
阈值来源注释见 ``config.LOOP_ROUTER_GATE1/GATE2``。
"""
from __future__ import annotations

import re

from .. import config

# S3 模糊词（设计卡 §3 表 S3；A1 回测脚本 scripts/agentloop_d0_signals.py 同表）
_VAGUE_WORDS = ("正确", "合理", "正常", "应该", "主要", "核心")
_STATUS_CODE_RE = re.compile(r"\b[1-5]\d{2}\b")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_CLAUSE_SPLIT_RE = re.compile(r"[；;。/\n]")


def _clauses(requirement: str) -> list[str]:
    return [c.strip() for c in _CLAUSE_SPLIT_RE.split(requirement or "") if c.strip()]


def specificity(requirement: str) -> dict:
    """S3 需求具体度（纯文本，零 LLM）：字数、子句数、数字/状态码密度、模糊词计数。"""
    req = requirement or ""
    cls = _clauses(req)
    n_cl = max(len(cls), 1)
    n_num = len(_NUM_RE.findall(req))
    n_code = len(_STATUS_CODE_RE.findall(req))
    n_vague = sum(req.count(w) for w in _VAGUE_WORDS)
    return {"chars": len(req), "clauses": len(cls),
            "numbers_per_clause": round(n_num / n_cl, 3),
            "status_codes_per_clause": round(n_code / n_cl, 3),
            "vague_words": n_vague}


def gate1(state: dict) -> dict:
    """闸 1 预判（纯函数）→ ``{"decision": "hard"|"easy", "signals": {S1, S2, S3}}``。

    阈值 ``config.LOOP_ROUTER_GATE1`` 形如 ``{"s1_lt": 0.3, "vague_gte": 2}``：
    S1 < s1_lt **或** (模糊词 ≥ vague_gte ∧ 数字=0) → 难；否则易。
    ``None``（当前默认，A1 未达进闸条件）→ 恒判「难」。
    """
    hit = state.get("index_hit") or {}
    s3 = specificity(state.get("requirement") or "")
    signals = {"S1": None,   # 子句可溯率需索引文档，strategy 节点不可得；A1 实锤只能分项目
               "S2": {"kind": hit.get("kind"), "confidence": hit.get("confidence"),
                      "endpoints_n": hit.get("endpoints_n")},
               "S3": s3}
    thr = config.LOOP_ROUTER_GATE1
    if thr is None:
        return {"decision": "hard", "signals": signals, "thresholds": None,
                "reason": "gate1 阈值 None → 恒判难（宁多开不漏检）"}
    s1 = signals["S1"]
    hard = (s1 is not None and s1 < thr.get("s1_lt", 0.0)) or \
        (s3["vague_words"] >= thr.get("vague_gte", 2) and s3["numbers_per_clause"] == 0
         and s3["status_codes_per_clause"] == 0)
    return {"decision": "hard" if hard else "easy", "signals": signals,
            "thresholds": dict(thr), "reason": "S1<阈值 或 模糊词≥阈值∧零数字"}


def gate2(conn, tid: int, state: dict) -> dict:
    """闸 2 复判 → ``{"decision": "hard"|"easy", "signals": {需求明示占比, dispute 占比, 端点缺口, 覆盖率, n_cases}}``。

    阈值 ``config.LOOP_ROUTER_GATE2``：``coverage_line > coverage_line_gt ∧ n_cases > n_cases_gt``
    → 难（AND）。覆盖率取 evaluate 当轮 ``state["coverage_line"]``（None=不可判→易）。
    ``None`` ⇒ 恒判「易」。需求明示占比 / dispute 占比只记信号（零 LLM 直算），不参与判定
    ——A1 回测里两者与难度的经验方向不稳（报告 §4 注），预注册 R4 单列后再议。
    """
    thr = config.LOOP_ROUTER_GATE2
    cov = state.get("coverage_line")
    try:
        row = conn.execute(
            """SELECT COUNT(*) AS n,
                      SUM(CASE WHEN c.expected_basis='需求明示' THEN 1 ELSE 0 END) AS n_explicit
               FROM test_cases c JOIN test_scripts sc ON sc.id=c.script_id
               WHERE sc.task_id=? AND c.source='ai' AND c.enabled=1""", (tid,)).fetchone()
        n_cases = int(row["n"] or 0)
        n_explicit = int(row["n_explicit"] or 0)
    except Exception:        # noqa: BLE001 —— 闸是旁路，读库失败不炸主链路
        n_cases, n_explicit = None, None
    # dispute 占比：需 is_unfounded 逐条回放（defect_handoff.load_defects），首轮 evaluate 时
    # 尚无保留失败清单，零 LLM 直算不可得 → 记 None 不假造；预注册 R4 单列后再议
    signals = {"需求明示占比": round(n_explicit / n_cases, 3) if n_cases else None,
               "dispute 占比": None,
               "端点缺口": len(state.get("index_endpoint_gaps") or []),
               "覆盖率": cov,
               "n_cases": n_cases}
    if thr is None:
        return {"decision": "easy", "signals": signals, "thresholds": None,
                "reason": "gate2 阈值 None → 闸 2 关，维持原路由"}
    hard = (cov is not None and n_cases is not None
            and cov > thr["coverage_line_gt"] and n_cases > thr["n_cases_gt"])
    return {"decision": "hard" if hard else "easy", "signals": signals,
            "thresholds": {k: v for k, v in thr.items() if k != "directional"},
            "directional": bool(thr.get("directional")),
            "reason": f"coverage_line>{thr['coverage_line_gt']} ∧ n_cases>{thr['n_cases_gt']}"}


def route_after_gate2(state: dict, current: str) -> str:
    """evaluate 后路由：gate2 判难 → ``diagnose``（只读诊断后回 generate），否则维持 ``current``。"""
    route = state.get("agent_route") or {}
    g2 = (route.get("gate2") or {}) if isinstance(route, dict) else {}
    if g2.get("decision") == "hard":
        return "diagnose"
    return current
