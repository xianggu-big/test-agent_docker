# -*- coding: utf-8 -*-
"""阶段 2·D5 难度路由闸（2026-11-30 设计方案-阶段2扩充 §4；MTA_LOOP_ROUTER 默认关）。

两道闸，全零 LLM：
- **闸 1 预判**（strategy 入口）：纯函数，只看需求文本 + analyze 落下的 ``state["index_hit"]``
  （S2=索引命中 kind）。信号 S1（需求子句可溯率）需要索引文档，strategy 节点拿不到
  → 本实现把 S1 记 None，S3（具体度：数字/状态码/模糊词/字数）按需求文本算。
  阈值 ``config.LOOP_ROUTER_GATE1``：``None`` ⇒ 恒判「难」（退化成全程开循环，宁多开不漏检）。
- **闸 2 复判**（evaluate 首轮后）：``gate2(conn, tid, state, coverage_line=...)`` 读 ``test_case_results``
  算首轮执行结果行数（与 A1 回测 ``scripts/agentloop_d0_signals.py::s4_of`` 同一 SQL 口径，阈值 26.5
  在该口径上选出）；覆盖率由 evaluate 节点**显式传入本轮解析值**（局部变量 ``coverage``）——
  evaluate 首轮调闸时 ``state["coverage_line"]`` 尚不存在（该键要等节点返回 out 后才进 state），
  读 state 恒 None ⇒ 死闸（A5 修复轮实锤）。阈值 ``config.LOOP_ROUTER_GATE2``
  候选 ``coverage_line > 0.985 ∧ n_cases > 26.5 → 难``（A1 回测「方向性」，难格全为
  corpus-001、同批选阈）。``None`` ⇒ 恒判「易」（闸 2 关，路由维持原逻辑）。

决策只写 state/out 的 ``agent_route`` 与账本 ``agent_runs.route_json``；**永不改 verdict**。
evaluate 后的路由唯一真源＝``graph/builder._after_evaluate_agent``（本模块不另设路由函数）。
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


def hyp_gate_clean(state: dict) -> dict:
    """阶段 3·件① 假设单闸控（2026-12-01 设计方案-阶段3 §2；MTA_HYP_GATE 默认关，
    关态主链路零引用）→ ``{"decision": "clean"|"ambiguous", "signals", "thresholds", "reason"}``。

    干净判据（零 LLM 纯函数，独立于路由闸阈值 ``LOOP_ROUTER_GATE1``）：
    歧义信号 = (S3.vague_words ≥ vague_gte) ∨ (need_number ∧ 数字密度==0 ∧ 状态码密度==0)
              ∨ (S2.kind 为空 ∧ S2.endpoints_n 为空/0)      # 索引零命中=摸不到靶点
    干净     = 全部歧义信号为假。宁可判歧义不判干净：漏开=回到现状，误判干净=误报。
    S3 复用 ``specificity()``；S2 读 ``state["index_hit"]``（仅 LOOP_ROUTER_ENABLED 时由
    analyze 写入，A5 旗标门）——无该键 → 按歧义处理（安全默认：假设单保留，件①单独开
    时等价"恒歧义"=现状，不会误判干净）。
    阈值 ``config.LOOP_ROUTER_HYP_GATE``（默认 {"vague_gte": 1, "need_number": True}），
    None/空 dict → 退化用默认阈值（闸控语义与路由阈值的 None=恒难 不同）。
    """
    thr = config.LOOP_ROUTER_HYP_GATE or {}
    hit = state.get("index_hit") or {}
    s3 = specificity(state.get("requirement") or "")
    vague_gte = int(thr.get("vague_gte", 1))
    need_number = bool(thr.get("need_number", True))
    sig_vague = s3["vague_words"] >= vague_gte
    sig_nonum = need_number and s3["numbers_per_clause"] == 0 \
        and s3["status_codes_per_clause"] == 0
    kind = hit.get("kind")
    endpoints_n = hit.get("endpoints_n")
    sig_noindex = (not kind) and (not endpoints_n)
    signals = {"S2": {"kind": kind, "endpoints_n": endpoints_n,
                      "index_hit_present": "index_hit" in (state or {})},
               "S3": s3}
    reasons = []
    if sig_vague:
        reasons.append(f"模糊词 {s3['vague_words']}≥{vague_gte}")
    if sig_nonum:
        reasons.append("零数字∧零状态码")
    if sig_noindex:
        reasons.append("索引零命中，摸不到靶点" if "index_hit" in (state or {})
                       else "index_hit 无键→按歧义（安全默认）")
    return {"decision": "ambiguous" if reasons else "clean", "signals": signals,
            "thresholds": {"vague_gte": vague_gte, "need_number": need_number},
            "reason": ("歧义：" + "；".join(reasons)) if reasons else "零歧义信号→判干净，假设单关闭"}


def gate2(conn, tid: int, state: dict, coverage_line: float | None = None) -> dict:
    """闸 2 复判 → ``{"decision": "hard"|"easy", "signals": {需求明示占比, dispute 占比, 端点缺口, 覆盖率, n_cases}}``。

    ``coverage_line``：evaluate 节点本轮从 stdout 解析的覆盖率（**显式传入**）；未传则回落
    ``state["coverage_line"]``（evaluate 首轮时该键尚不存在→None，仅为兼容保留）。
    阈值 ``config.LOOP_ROUTER_GATE2``：``coverage_line > coverage_line_gt ∧ n_cases > n_cases_gt``
    → 难（AND）。``n_cases``＝首轮执行结果行数（``test_case_results``，与 A1 回测 ``s4_of``
    同口径：先取首个有 generated 结果的轮次，没有则取首个有结果的轮次，数该轮全部行）；
    零执行行→None（不可判→易）。
    ``None`` 阈值 ⇒ 恒判「易」。需求明示占比 / dispute 占比只记信号（零 LLM 直算），不参与判定
    ——A1 回测里两者与难度的经验方向不稳（报告 §4 注），预注册 R4 单列后再议。
    """
    thr = config.LOOP_ROUTER_GATE2
    cov = state.get("coverage_line") if coverage_line is None else coverage_line
    n_cases = n_explicit = n_defined = None
    try:
        first = conn.execute(
            "SELECT MIN(round_no) r FROM test_case_results WHERE task_id=? AND origin='generated'",
            (tid,)).fetchone()
        if first is None or first["r"] is None:
            first = conn.execute(
                "SELECT MIN(round_no) r FROM test_case_results WHERE task_id=?", (tid,)).fetchone()
        if first is not None and first["r"] is not None:
            n_cases = int(conn.execute(
                "SELECT COUNT(*) n FROM test_case_results WHERE task_id=? AND round_no=?",
                (tid, first["r"])).fetchone()["n"])
        row = conn.execute(
            """SELECT COUNT(*) AS n,
                      SUM(CASE WHEN c.expected_basis='需求明示' THEN 1 ELSE 0 END) AS n_explicit
               FROM test_cases c JOIN test_scripts sc ON sc.id=c.script_id
               WHERE sc.task_id=? AND c.source='ai' AND c.enabled=1""", (tid,)).fetchone()
        n_defined = int(row["n"] or 0)
        n_explicit = int(row["n_explicit"] or 0)
    except Exception:        # noqa: BLE001 —— 闸是旁路，读库失败不炸主链路
        n_cases, n_explicit, n_defined = None, None, None
    # dispute 占比：需 is_unfounded 逐条回放（defect_handoff.load_defects），首轮 evaluate 时
    # 尚无保留失败清单，零 LLM 直算不可得 → 记 None 不假造；预注册 R4 单列后再议
    signals = {"需求明示占比": round(n_explicit / n_defined, 3) if n_defined else None,
               "dispute 占比": None,
               "端点缺口": len(state.get("index_endpoint_gaps") or []),
               "覆盖率": cov,
               "n_cases": n_cases,                 # A1 同口径：首轮执行结果行数（判定量）
               "n_cases_defined": n_defined}      # 仅记录：test_cases 定义数（不参与判定）
    if thr is None:
        return {"decision": "easy", "signals": signals, "thresholds": None,
                "reason": "gate2 阈值 None → 闸 2 关，维持原路由"}
    hard = (cov is not None and n_cases is not None
            and cov > thr["coverage_line_gt"] and n_cases > thr["n_cases_gt"])
    return {"decision": "hard" if hard else "easy", "signals": signals,
            "thresholds": {k: v for k, v in thr.items() if k != "directional"},
            "directional": bool(thr.get("directional")),
            "reason": f"coverage_line>{thr['coverage_line_gt']} ∧ n_cases>{thr['n_cases_gt']}"
                      + ("" if n_cases is not None else "（n_cases 不可得→易）")}
