"""Agent Loop 图节点（2026-11-20 设计稿 §3.5；MTA_AGENT_LOOP 默认关=图形态不变）。

strategy（主图 analyze→strategy→plan）：规划前观察（R0 能力小循环）→ 产出
agent_strategy（节点产物而非流程控制——plan 只读作上下文，测试条件仍锚真值清单）。
diagnose（repair_gen 分支前，round≤DIAG_MAX_ROUNDS）：只读小循环（菜单收窄 R0）
→ agent_diagnosis——只注入提示词，**永不写 verdict**（归因真值不外包）。
366 教训：跨节点键必须同时进 state 与返回值 out。
"""
from __future__ import annotations

import logging
from pathlib import Path

from .. import config
from ..skills.capabilities import TaskCtx, capability_menu
from ..skills.tool_loop import run_tool_loop

log = logging.getLogger(__name__)


def _msg(conn, session_id: int, content: str) -> None:
    """轨迹写进当前会话日志（前端日志流可见）。失败不炸主链路。"""
    try:
        from ..store.db import append_agent_message
        append_agent_message(conn, session_id, "assistant", content)   # B2：原子 seq 取号
    except Exception as e:      # noqa: BLE001
        log.warning("agent 节点留痕失败: %s", e)


def _make_ctx(deps, state: dict, mode: str) -> TaskCtx:
    tid = state["task_id"]
    ws = Path(state.get("workspace") or (config.DATA_DIR / "workspaces" / f"task_{tid}"))
    return TaskCtx(
        task_id=tid, session_id=state["session_id"], workspace=ws,
        container_name=state.get("container_name") or f"mta-run-{tid}",
        primary_language=state.get("primary_language") or "",
        image=state.get("image") or "",
        state_snapshot=dict(state), conn=deps.conn, runner=deps.runner,
        artifacts_dir=config.DATA_DIR / "artifacts" / f"task-{tid}" / "agent-loop",
        agent_mode=mode,
        run_id=state.get("run_id"))   # 运行账本（T3）：None=账本关/降级，零写入


def build_failure_digest(snap: dict) -> str:
    """AL-2（2026-11-26 设计 F-AL2）：diagnose 一开工就有的失败摘要（确定性、
    零 LLM、零步数成本）。轮次/判定/归因/通过失败跳过数/退出码+失败用例清单
    （≤20 条，复用 repair.failing_nodeids / error_class_of / failure_summary_of）
    +错误输出尾部 800 字+可疑信号（复用 attribution 特征表）。
    0/0 显式写"零执行：没有任何用例被执行，不是覆盖率不足"。"""
    from ..skills.attribution import _CASE_FAIL_HINTS, _ENV_FAIL_HINTS, _scan_hints
    from ..graph.repair import failing_nodeids, error_class_of, failure_summary_of

    snap = snap or {}
    counts = snap.get("case_counts") or {}
    passed = int(counts.get("passed") or 0)
    failed = int(counts.get("failed") or 0)
    skipped = int(counts.get("skipped") or 0)
    total = int(counts.get("total") or (passed + failed + skipped))
    lines = [
        f"轮次={snap.get('round_no')} 判定={snap.get('verdict') or '-'} "
        f"归因={snap.get('failure_kind') or '-'} "
        f"通过={passed} 失败={failed} 跳过={skipped} 总数={total} "
        f"退出码={snap.get('last_exit')}",
    ]
    if passed == 0 and failed == 0:
        lines.append("**零执行**：没有任何用例被执行，不是覆盖率不足")
    # 失败清单：优先用驱动侧已解析的 failure_lines；否则从 stdout 解析
    fails = list(snap.get("failure_lines") or [])
    if not fails and (snap.get("last_stdout") or ""):
        for nid in failing_nodeids(snap["last_stdout"])[:20]:
            fails.append(f"{nid} | {error_class_of(snap['last_stdout'], nid)}"
                         f" | {failure_summary_of(snap['last_stdout'], nid, 160)}")
    if fails:
        lines.append("失败清单（≤20 条，用例 | 错误类 | 消息）：")
        lines.extend(f"  - {f[:200]}" for f in fails[:20])
    err_tail = (snap.get("last_stderr") or "")[-800:]
    if err_tail:
        lines.append("错误输出尾部：")
        lines.append("  " + err_tail.replace("\n", "\n  "))
    blob = f"{snap.get('last_stderr') or ''}\n{snap.get('last_stdout') or ''}"
    env_h = _scan_hints(blob, _ENV_FAIL_HINTS)
    case_h = _scan_hints(blob, _CASE_FAIL_HINTS)
    if env_h or case_h:
        lines.append("可疑信号："
                     + ("；".join(f"环境特征 {h}" for h in env_h[:2])
                        + ("；" if env_h and case_h else "")
                        + "；".join(f"用例特征 {h}" for h in case_h[:2])))
    return "\n".join(lines)[:4000]


def make_agent_nodes(deps):
    """返回 {"strategy": fn, "diagnose": fn}——builder 仅在 MTA_AGENT_LOOP 开时注册。"""
    conn = deps.conn

    def strategy_node(state: dict) -> dict:
        tid = state["task_id"]
        # —— 阶段 2·D5 闸 1 预判（MTA_LOOP_ROUTER 默认关；零 LLM 纯函数）——
        #    判易 → 直通固定流程：不调 run_tool_loop（零 token），agent_strategy={} → plan
        #    提示词与循环关逐字节相同；判难 → 正常跑循环。route 同时进 out（366 教训）+账本。
        if getattr(config, "LOOP_ROUTER_ENABLED", False):
            from ..skills.loop_router import gate1
            from ..skills.run_ledger import guarded, set_route
            r1 = gate1(state)
            final = "loop" if r1["decision"] == "hard" else "fixed"
            route = {"gate1": r1, "final": final}
            if r1["decision"] == "easy":
                _msg(conn, state["session_id"],
                     f"[router·gate1] 判易（{r1.get('reason')}）→ 固定流程直通，不开决策循环")
                if state.get("run_id") is not None:
                    guarded(set_route, conn, state["run_id"], route)
                return {"agent_loop_enabled": False, "agent_strategy": {},
                        "agent_route": route}   # 366 教训：跨节点键进返回值
            _msg(conn, state["session_id"],
                 f"[router·gate1] 判难（{r1.get('reason')}）→ 开决策循环")
            if state.get("run_id") is not None:
                guarded(set_route, conn, state["run_id"], route)
        # —— 阶段 3·件① 假设单闸控（MTA_HYP_GATE 默认关；设计方案-阶段3 §2）——
        #    干净需求（零歧义信号）不开假设单形态：循环照常但降级 v3 优先项形态
        #    （消融 A 臂行为，0/5 误报）。独立于 LOOP_ROUTER：路由关、本旗标单开也可用
        #    （index_hit 无键 → hyp_gate_clean 按歧义处理=安全默认）。route 进账本
        #    （366 教训：同时进 out）；判干净留痕；永不改 verdict。
        hyp_route = None
        hyp_sheet_arg: dict = {}
        if getattr(config, "HYP_GATE_ENABLED", False):
            from ..skills.loop_router import hyp_gate_clean
            from ..skills.run_ledger import guarded as _guarded, set_route as _set_route
            hg = hyp_gate_clean(state)
            hyp_route = hg
            route = ({"gate1": r1, "final": "loop", "hyp_gate": hg}
                     if getattr(config, "LOOP_ROUTER_ENABLED", False)
                     else {"final": "loop", "hyp_gate": hg})
            if state.get("run_id") is not None:
                _guarded(_set_route, conn, state["run_id"], route)
            if hg["decision"] == "clean":
                hyp_sheet_arg = {"hyp_sheet": False}
                _msg(conn, state["session_id"],
                     f"[hyp-gate] 判干净→假设单关闭，v3 优先项形态（{hg.get('reason')}）")
        ctx = _make_ctx(deps, state, "strategy")
        if hyp_route is not None:
            # 366 教训同款：读数进 ctx 快照（节点内可观测；不进图 state，不改图拓扑）
            ctx.state_snapshot["hyp_gate"] = hyp_route
        # —— 阶段 3·件④ 体量画像与预算（MTA_BUDGET 默认关；设计方案-阶段3 §5.2#3）——
        #    零 LLM 画像（os.walk+行数，size_profile.profile）→ tier → budget_for(tier)；
        #    画像进 ctx 快照（观察段渲染体量行/勘察笔记）+ out（366 教训跨节点传输，
        #    generate 侧分层阅读用；state.py 已声明 agent_size_profile，未声明=被过滤）。
        #    关态走原 config 常量分支逐字节保留；诊断预算不在本卡（§5.3）。
        size_profile: dict | None = None
        if getattr(config, "AGENT_LOOP_BUDGET_ENABLED", False):
            from ..skills.size_profile import budget_for, profile as size_profile_of
            size_profile = size_profile_of(ctx.workspace,
                                           state.get("index_scope_paths") or None)
            ctx.state_snapshot["agent_size_profile"] = size_profile
            budget = budget_for(size_profile.get("tier"))
        else:
            budget = {"max_steps": config.AGENT_LOOP_MAX_STEPS,
                      "max_tokens": config.AGENT_LOOP_MAX_TOKENS,
                      "max_seconds": config.AGENT_LOOP_MAX_SECONDS,
                      "observe_cap": config.AGENT_LOOP_OBSERVE_CAP}   # v1.1：观察子预算
        result = run_tool_loop(deps, ctx, goal=state.get("requirement") or "",
                               mode="strategy", budget=budget, phase="agent_strategy",
                               loop_no=1, **hyp_sheet_arg)
        if ctx.run_id is not None and result.get("prompt_version"):
            # §7 采集点：版本戳写进 agent_runs.prompt_version（2×2 可比性防线；
            # builder start_run 已带同常量——此处用循环实际返回值再确认一次）
            from ..skills.run_ledger import guarded, set_prompt_version
            guarded(set_prompt_version, conn, ctx.run_id, result["prompt_version"])
        strategy = (result.get("payload") or {}).get("strategy") or {}
        grants = [m["id"] for m in capability_menu(ctx)]
        n_pri = len(strategy.get("priorities") or [])
        n_hyp = len(strategy.get("hypotheses") or [])   # §14 假设单形态（1'' 卡 §6 留痕）
        _msg(conn, state["session_id"],
             f"[strategy] 决策循环 {result.get('stop')}（{result.get('steps')} 步）"
             + (f"——假设单 {n_hyp} 条" if n_hyp else f"——策略 {n_pri} 项优先级")
             + ("，plan 将参考（测试条件仍锚真值清单）" if (n_pri or n_hyp)
                else "（无有效策略，按默认路线走）"))
        out = {"agent_loop_enabled": True,
               "agent_strategy": strategy,
               **({"agent_route": {"gate1": r1, "final": "loop"}}
                  if getattr(config, "LOOP_ROUTER_ENABLED", False) else {}),   # D5
               "agent_steps": result.get("steps", 0),
               "agent_budget": {**budget, "used_tokens": (result.get("used") or {}).get("tokens", 0),
                                "used_seconds": (result.get("used") or {}).get("seconds", 0)},
               "agent_evidence": result.get("evidence", []),
               "agent_capability_grants": grants,
               "agent_loop_stop": result.get("stop"),
               "agent_prompt_version": result.get("prompt_version") or "?"}
        if hyp_route is not None:
            # 阶段 3·件①：hyp_gate 读数进 out（366 教训；LOOP_ROUTER 开时并入既有
            # agent_route，关时新建。两旗标全关时本块不执行，out 逐字节不变）
            if "agent_route" in out:
                out["agent_route"]["hyp_gate"] = hyp_route
            else:
                out["agent_route"] = {"final": "loop", "hyp_gate": hyp_route}
        if size_profile is not None:
            # 阶段 3·件④：体量画像随 out 跨节点（分层阅读 gen 侧从 state 读；
            # state.py 已声明 agent_size_profile，未声明=LangGraph 过滤=366 教训）
            out["agent_size_profile"] = size_profile
        return out   # 366 教训：跨节点键必须进返回值（strategy 只读 state 的写入方就是这里）

    def diagnose_node(state: dict) -> dict:
        tid = state["task_id"]
        ctx = _make_ctx(deps, state, "diagnose")
        budget = {"max_steps": config.AGENT_LOOP_DIAG_STEPS,
                  "max_tokens": max(config.AGENT_LOOP_MAX_TOKENS // 3, 10000),
                  "max_seconds": config.AGENT_LOOP_MAX_SECONDS}
        # AL-2（设计 F-AL2）：开工即有失败摘要（第 0 号证据）——模型直接引用，
        # 不必再花步数取证；0/0 显式"零执行"。
        digest = build_failure_digest(state)
        result = run_tool_loop(deps, ctx,
                               goal="诊断上一轮失败：归类并给出下一步建议（只读证据）",
                               mode="diagnose", budget=budget, phase="agent_diagnose",
                               loop_no=100 + int(state.get("round_no") or 1),
                               pre_evidence=[digest] if digest else None)
        # loop_no=100+N：strategy 用 1，diagnose 与其错开（UNIQUE(run_id,loop_no,step_no)）
        diagnosis = (result.get("payload") or {}).get("diagnosis") or {}
        _msg(conn, state["session_id"],
             f"[diagnose] 只读诊断 {result.get('stop')}（{result.get('steps')} 步）"
             f"——kind={diagnosis.get('kind')} 置信={diagnosis.get('confidence')}"
             + ("；结论注入生成提示词（不改 verdict）" if diagnosis else "（无结论，按原路线补测）"))
        out = {"agent_diagnosis": diagnosis,
               "agent_steps": (state.get("agent_steps") or 0) + result.get("steps", 0),
               "agent_evidence": (state.get("agent_evidence") or []) + result.get("evidence", []),
               "agent_loop_stop": result.get("stop")}
        return out   # 铁律：永不写 verdict——诊断只注入提示词

    return {"strategy": strategy_node, "diagnose": diagnose_node}
