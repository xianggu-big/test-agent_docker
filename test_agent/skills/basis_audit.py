# -*- coding: utf-8 -*-
"""依据审计器（阶段 2·D4，2026-11-30；旗标 MTA_BASIS_BACKFILL 默认关——主链路零引用，只被 scripts/basis_backfill.py 调用）。

目的：对已落库用例的 expected_basis 逐条找"疑点"，定位到条（backlog），再按三档补打
（3a 继承 / 3b 规则 / 3c LLM 单条——3c 不在本模块）。设计真源：
docs/设计方案-阶段2扩充-难度路由与依据标签闭环-20261130.md §8。

规则（零 LLM；依赖 D2 子句可溯 与 D1 靶点匹配——两者都复用现成函数，单一真源）：
  R1 自报 模型推断/源码推导 但 D2 子句级可溯                 → 疑值 需求明示（证据：可溯子句）
  R2 命中假设靶点 且 basis≠所选假设 basis（经重叠门）        → 疑值 h.basis（证据：hyp id + target）
  R3 多子句期望 ∧ basis 单值 ∧ 含惯例词                        → 疑值 惯例（待核）
  R4 basis 空/未登记                                            → 疑值 待补（留给 3c）
  R5 basis=需求明示 但 D2 不可溯（D8 降级方向）                 → 疑值 模型推断
  R6 索引标签：不重造，引用 data/reports/l1l2l3_real/audit_index_labels.py（四维审计，与用例依据无关）

真缺陷保护条款（任务书 §2.A4 要求"审计器须有保护条款不让真缺陷条目被改判入无据集"；规则由本模块读码后定）：
  P1 条目在缺陷清单里属 defect lane ∧ 用例名 ∈ g_scores 检出名单（反事实评分真检出）∧ D2 不可溯
     → 不产出任何"改判为无据集"的疑点（R3/R5 一律不发；R1 可发——方向是升到需求明示，不影响 lane）。
     理由：该类条目留 defect lane 全靠 basis=源码推导∉UNFOUNDED_BASIS（阶段 2 卡 §1④ 有意不收），
     把它改成"惯例"等于把真缺陷埋进争议区（corpus-001 "64→False" 类期望在 39 字泛需求下永远不可溯）。
  P2 独立于 g_scores 的数值锚保护：expected 含 ≥2 位具体数值 ∧ 含比较/返回结论（"64 返回 True"、"长度 65→False"）
     ∧ 条目 basis 不属无据集 → R3 不发。理由同 P1，覆盖没有 g_scores 的项目（js-calc/go/coupon）。
  P3 R5 只对 basis=需求明示 发（D8 降级方向），R1 只对 模型推断/源码推导 发；"惯例/常识" 不升级。
"""
from __future__ import annotations

import json
import re

from . import expectation_audit as ea
from . import gen_tests as gt

RULES = ("R1", "R2", "R3", "R4", "R5")
FIELD = "expected_basis"
REQ_EXPLICIT = "需求明示"
INFERRED = ("模型推断", "源码推导", "推断")
UNREGISTERED = "（未登记）"
PENDING = "待补"

# R3 惯例词：多子句期望里以"惯例"形态出现的断言——需求没写、按行业惯例/契约/默认行为断定的预期
_CONVENTION_RE = re.compile(
    r"按契约|契约|惯例|按(?:行业|REST|HTTP|HTTP/REST|Pydantic|框架)默认|默认忽略|默认为|幂等|不重复|重复使用|重复操作"
    r"|\dxx|应\s*\d{3}|不得返回\s*5|不返回\s*5|不崩溃|不抛(?:出)?\s*(?:未捕获)?(?:异常|TypeError)"
    r"|不存在(?:的)?(?:资源|优惠券|订单|记录)|返回\s*404|自增|唯一"
    # 大纲条目 4/5 教出来的校验惯例（阶段 0 H2 coupon B 臂 t2800 实锤）：长度校验/特殊字符/非 JSON/空体/必填缺失——
    # 结论值（422/201/长度阈值）需求未给，属行业惯例断言
    r"|长度不足|长度校验|刚好超长|最短|最长|特殊字符|非\s*JSON|空请求体|空体|必填字段缺失|多传未定义字段")
# 注意：「闭区间/包含端点/区间端点/上下限」**不**在惯例词表里（2026-11-30 演练实锤）：三个有缺陷项目的植入根因全是
# 区间端点（corpus-001 长度 64 / corpus-003 时长端点 / js-calc clamp 上界），这些是需求给的区间语义而非行业惯例；
# 初版把「闭区间」放进词表把 js-calc 13 条 clamp 真缺陷检出从 defect 推到 dispute。
# 边界语义（P2 数值锚的扩展形态）：期望里出现 具体数值 + 边界/比较结论
_BOUNDARY_RE = re.compile(r"闭区间|包含端点|含端点|区间端点|端点|上下限|上界|下界|上限|下限|==\s*(?:hi|lo|max|min)|刚好")
_NUM_CONCLUSION_RE = re.compile(
    r"(?:返回|→|=|为|是|得|期望|断言|hi|lo|max|min)\s*-?[1-9]\d?\b(?!\d)|→\s*-?[1-9]\d?\b(?!\d)"
    r"|(?<!\d)[1-9]\d?(?!\s*\d)\s*(?:返回|→)(?!\s*\d{3}(?!\d))|=\s*-?[1-9]\d?\b(?!\d)|hi-1|lo\+1|max-1|min\+1")
# 注意：数值锚只认 1–2 位的具体值（64/10/5/65），**排除三位状态码**（201/422/400）——状态码是惯例断言最常见的
# 形态（阶段 0 H2 coupon 误报全是 4xx/201），当成数值锚会把所有惯例断言都保护起来。


def _truthy(v) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def clause_traceable(expected: str, req_text: str) -> bool:
    """D2 子句级可溯（不看旗标，直接走 _req_supports_clause——审计器口径固定为子句级）。"""
    return bool(ea._req_supports_clause(expected or "", req_text or ""))


def _traceable_clauses(expected: str, req_text: str) -> list[str]:
    out = []
    req_low = (req_text or "").lower()
    for cl in ea._clauses(expected or ""):
        if ea._word_signals(cl, req_text, req_low) >= 1:
            out.append(cl)
    return out


def _has_numeric_conclusion(expected: str) -> bool:
    """P2 数值锚：期望里出现"具体数值（1–2 位，非状态码）→结论"形态（64 返回 True / 65→False / 得 5 / 断言期望 10 / 返回 hi-1）。"""
    return bool(_NUM_CONCLUSION_RE.search(expected or ""))


def _is_boundary_assertion(expected: str) -> bool:
    """P2 扩展：边界语义断言（边界词 ∧（具体数值 ∨ 比较符号））——三个有缺陷项目的植入根因都是区间端点，不是惯例。"""
    return bool(_BOUNDARY_RE.search(expected or "")) and bool(
        re.search(r"(?<!\d)[1-9]\d?(?!\d)", expected or "")
        or re.search(r"<=|>=|==|(?<![<>!=])<|(?<![<>!=])>", expected or ""))


def _is_unfounded_after(basis_after: str, expected: str, req_text: str) -> bool:
    return ea.is_unfounded(basis_after, expected, req_text)


def _convention_words(expected: str) -> list[str]:
    return sorted({m.group(0) for m in _CONVENTION_RE.finditer(expected or "")})


def true_defect_protected(*, name: str, basis: str, expected: str, req_text: str,
                          in_g_hits: bool | None = None) -> dict:
    """真缺陷保护判定（P1/P2）→ {"protected": bool, "by": P1|P2|None, "reason": str}。
    in_g_hits=None 表示无 g_scores（不可核）；True=名在检出名单。"""
    basis = basis or ""
    if ea.is_unfounded(basis, expected or "", req_text or ""):
        return {"protected": False, "by": None, "reason": "已在无据集"}
    if not clause_traceable(expected, req_text):
        if in_g_hits is True:
            return {"protected": True, "by": "P1", "reason": "defect lane ∧ g_scores 检出 ∧ 不可溯"}
        if _has_numeric_conclusion(expected) or _is_boundary_assertion(expected):
            return {"protected": True, "by": "P2", "reason": "defect lane ∧ 数值/边界结论锚 ∧ 不可溯"}
    return {"protected": False, "by": None, "reason": "可溯或非真缺陷形态"}


def audit_case(case: dict, *, req_text: str, hypotheses: list[dict] | None = None,
               in_g_hits: bool | None = None) -> list[dict]:
    """单条用例审计 → 疑点清单（每条 {task_id, case_id, field, current, suspected, rule, evidence, confidence}）。
    case 需含 name/expected/expected_basis/code|content/steps；task_id/case_id 由 audit_task 填。"""
    expected = str(case.get("expected") or "")
    basis = str(case.get("expected_basis") or "").strip()
    cur = basis or UNREGISTERED
    name = case.get("name") or "?"
    out: list[dict] = []
    prot = true_defect_protected(name=name, basis=basis, expected=expected, req_text=req_text,
                                 in_g_hits=in_g_hits)

    def hit(rule: str, suspected: str, evidence: dict, conf: float) -> None:
        rec = {"task_id": case.get("task_id"), "case_id": case.get("case_id"), "field": FIELD,
               "current": cur, "suspected": suspected, "rule": rule,
               "evidence": json.dumps(evidence, ensure_ascii=False), "confidence": conf}
        if case.get("name"):
            rec["name"] = name
        out.append(rec)

    # R4 basis 空/未登记 → 待补（3c）
    if not basis:
        hit("R4", PENDING, {"reason": "basis 未登记"}, 1.0)
        return out
    clauses = ea._clauses(expected)
    concl = [c for c in clauses if ea._clause_has_conclusion(c)]
    if not concl:
        return out      # 期望无含结论子句（"见各点预期"模板占位/空）→ 审计器无依据，不发任何改判（真缺陷检出常是这种形态，t2892 实锤）
    multi = len(concl) >= 2
    # R3 惯例断言（保护：P1/P2 不发；可溯的不发——惯例断言的定义就是需求里找不到依据）
    trace = clause_traceable(expected, req_text)
    if multi and not trace and _convention_words(expected):
        if not prot["protected"]:
            hit("R3", "惯例", {"words": _convention_words(expected)[:6], "traceable": False}, 0.8)
    # R1 自报推断/推导 但子句可溯 → 需求明示（可溯子句为证据）
    if basis in INFERRED:
        tcs = _traceable_clauses(expected, req_text)
        if tcs and trace:
            hit("R1", REQ_EXPLICIT, {"clauses": tcs[:4]}, 0.9)
    # R2 命中假设靶点且 basis≠所选假设 basis（复用 D1 同一函数：case_hits_hypothesis + resolve_inherit_basis + overlap_gate）
    if hypotheses:
        hyps = [h for h in hypotheses
                if isinstance(h, dict) and str(h.get("target") or "").strip()
                and str(h.get("basis") or "").strip() in gt._INHERIT_RANK]
        matched = [h for h in hyps if gt.case_hits_hypothesis(case, h)]
        if matched:
            new, how = gt.resolve_inherit_basis(case, matched)
            if new and new != basis:
                eg = gt._bigrams(expected)
                ov = {str(h.get("id") or ""): len(eg & gt._bigrams(str(h.get("expected") or "")))
                      for h in matched if not how.get("hyp") or h.get("id") == how["hyp"]}
                if any(v > 0 for v in ov.values()):
                    hit("R2", new, {"hyp": how.get("hyp") or "|".join(how["hyps"]), "target": str(matched[0].get("target") or ""),
                                    "resolved_by": how.get("resolved_by"), "overlap": ov}, 0.9)
    # R5 需求明示 但不可溯 → 模型推断（D8 降级方向；P1/P2 不发）
    if basis == REQ_EXPLICIT and not trace:
        if not prot["protected"]:
            hit("R5", "模型推断", {"reason": "需求明示但 D2 不可溯", "clauses": clauses[:4]}, 0.9)
    return out


def audit_task(conn, task_id: int, *, hypotheses: list[dict] | None = None,
               g_hits: set[str] | None = None, g_available: bool | None = None) -> list[dict]:
    """任务级审计 → backlog（每条定位到 case_id）。g_hits=g_scores 检出用例名集合（P1 保护用；
    g_available=None 表示该项目无 g_scores → in_g_hits=None）。"""
    trow = conn.execute("SELECT requirement_text FROM test_tasks WHERE id=?", (task_id,)).fetchone()
    if trow is None:
        return []
    req = trow["requirement_text"] or ""
    rows = conn.execute(
        """SELECT c.id AS case_id, c.name, c.expected, c.expected_basis, c.content, c.steps
           FROM test_cases c JOIN test_scripts s ON s.id=c.script_id
           WHERE s.task_id=? ORDER BY s.version ASC, c.id ASC""", (task_id,)).fetchall()
    idx: dict[str, dict] = {}
    for r in rows:   # 最新版本胜出（同 defect_handoff._load_case_index 口径）
        idx[r["name"]] = {"task_id": task_id, "case_id": r["case_id"], "name": r["name"],
                          "expected": r["expected"] or "", "expected_basis": r["expected_basis"] or "",
                          "code": r["content"] or "", "content": r["content"] or "",
                          "steps": r["steps"] or ""}
    out: list[dict] = []
    for c in idx.values():
        if g_hits is None:
            ing = None if g_available is None else False
        else:
            ing = c["name"] in g_hits
        for rec in audit_case(c, req_text=req, hypotheses=hypotheses, in_g_hits=ing):
            out.append(rec)
    return out


def load_hypotheses(conn, task_id: int) -> list[dict]:
    """最后一行 finish 步的 strategy.hypotheses（与 scripts/basis_inherit_replay.hypotheses_of 同口径）。"""
    r = conn.execute(
        """SELECT s.decision_json FROM agent_steps s JOIN agent_runs r ON r.id=s.run_id
           WHERE r.task_id=? AND s.mode='strategy' AND s.action_type='finish'
           ORDER BY s.id DESC LIMIT 1""", (task_id,)).fetchone()
    if not r or not r["decision_json"]:
        return []
    try:
        a = json.loads(r["decision_json"])
    except ValueError:
        return []
    return [h for h in ((a.get("strategy") or {}).get("hypotheses") or []) if isinstance(h, dict)]


# R6：索引标签审计不重造——直接引用既有脚本（data/reports/l1l2l3_real/audit_index_labels.py::audit_task）
R6_REF = "data/reports/l1l2l3_real/audit_index_labels.py::audit_task"


def audit_index_labels_r6(task_id: int) -> dict:
    """R6 入口：转发到既有索引标签审计（四维：文件标注覆盖/符号正确率/端点对账/脏标注）。
    该脚本在 data/reports 下（非包），按路径加载；缺文件或无工作区时返回 {"r6": "unavailable"}。"""
    import importlib.util
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    f = root / R6_REF.split("::")[0]
    if not f.exists():
        return {"task_id": task_id, "r6": "unavailable", "ref": R6_REF}
    spec = importlib.util.spec_from_file_location("audit_index_labels", f)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("audit_index_labels", mod)
    try:
        spec.loader.exec_module(mod)
        res = mod.audit_task(task_id)
    except Exception as e:  # noqa: BLE001 —— R6 是旁路读数，不挡审计主流程
        return {"task_id": task_id, "r6": f"error: {type(e).__name__}: {e}", "ref": R6_REF}
    return {"task_id": task_id, "r6": "ok", "ref": R6_REF, **(res if isinstance(res, dict) else {})}
