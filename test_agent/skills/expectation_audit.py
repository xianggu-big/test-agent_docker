# -*- coding: utf-8 -*-
"""预期依据审计（总包 C7，2026-11-27；旗标 MTA_EXPECT_BASIS_AUDIT 默认关）。

问题实锤（v3 规模批）：需求 #1159 全文 39 字不提 title 也不提 DELETE，go 3/15 格的
"疑似产品缺陷"只靠"空 title 应 400"这类常识预期——无依据预期被判产品缺陷。
本模块在 product_defect 停判时给每条保留失败标注：
  - expected_basis（登记时的依据标签：需求明示/源码推导/常识/模型推断）；
  - 需求可追溯性（expected 文本与需求原文 2-gram 交叠）。
全部失败无依据 → 判决降为「预期存疑待裁决」（kind=expectation_dispute），缺陷清单
分组时不再冒充 product_defect；部分有依据 → 维持 product_defect 但逐条留痕。
"""
from __future__ import annotations

import json
import re

from .. import config
from .case_results import normalize_case_name

UNFOUNDED_BASIS = ("常识", "模型推断", "推断", "约定", "惯常", "惯例")
# 2026-11-30 阶段 2：补收"惯例"——oracle 三层（提案 §13.2）明写"惯例→只进争议区"，
# 旧表漏收属实现与设计不符（1''-ext J2-ext 实锤：惯例类断言可进缺陷清单）。
# 注意"源码推导"**不**一刀切收进来：库里实测会连带埋掉 corpus-001 真缺陷检出
# （期望"64→False"那类标签写成源码推导但实为需求对齐），正确解法是子句级对齐（另卡）。


def _req_supports(expected: str, req_text: str) -> bool:
    """需求可追溯性（独特 token 匹配，2026-11-27 校准；2026-11-28 阶段 2 收紧）：
    expected 的英文词（≥3 字母）、数字结果码（4xx/2xx 状态码）、中文 4-gram 与需求
    原文的对齐信号数 ≥2 才算可溯——单主题词命中是惯例断言的伪装（阶段 0 H2 实锤：
    coupon 误报 0→3/5 全是惯例断言，单信号"可溯"会放走误报）。不用 2-gram——
    主题词与通用词（"返回""应"）会假阳性。取舍仍是宁漏判不误判。"""
    if config.BASIS_CLAUSE_ENABLED:            # 阶段 2·D2 子句级对齐（默认关：下面原函数体一字不动）
        base = _req_supports_clause(expected, req_text)
    else:
        base = _req_supports_base(expected, req_text)
    if config.BASIS_SCOPE_ENABLED and base and _code_clauses_unanchored(expected, req_text):
        return False    # R6 否决：状态码子句未锚上需求（码不在原文/资源零交集），见下方 R6 段
    # Q0 族锚定补锚（默认关）：R6/QF 放行后词锚/数字锚仍不中的 4xx 族预期——泛需求
    # 明示错误处理类别即族级有据（2998 回放实锤：只接否决层不翻 all_unfounded，
    # is_unfounded 是 AND 链，可溯层必须同补）
    if config.EXPECT_ANCHOR_ENABLED and not base and _family_anchored(expected or "",
                                                                      req_text or ""):
        return True
    return base


def _req_supports_base(expected: str, req_text: str) -> bool:
    """（原 _req_supports 函数体，R6 拆出：scope 否决叠在 base 之上，base 语义原样。）"""
    exp = expected or ""
    req_low = (req_text or "").lower()
    if not exp.strip() or not req_low.strip():
        return False
    signals = 0
    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", exp):
        if tok.lower() in req_low:
            signals += 1
    for tok in re.findall(r"\d{3}", exp):          # 状态码级数字
        if tok in req_text:
            signals += 1
    for tok in re.findall(r"[\u4e00-\u9fff]{2,}", exp):
        for i in range(len(tok) - 3):
            if tok[i:i + 4] in req_text:
                signals += 1
                break
    return signals >= 2


# ---- 阶段 2·D2 子句级对齐（MTA_BASIS_CLAUSE，默认关；docs/设计方案-阶段2扩充-…-20261130.md §6） ----
# 整段核验的失灵形态（1''-ext J2-ext）：多子句期望里一条争议子句蹭到其它子句的对齐信号，被集体"洗白"。
# 这里按子句切分，每条含结论的子句单独核验；整条可溯 = 全部含结论子句可溯。
_CLAUSE_SEPS = frozenset("；;。，,、\n")
_CLAUSE_OPEN = frozenset("([{（［【")
_CLAUSE_CLOSE = {")": "(", "]": "[", "}": "{", "）": "（", "］": "［", "】": "【"}
# 含结论 = 应（排除 响应/对应/相应/适应/反应/供应/感应 里的"应"，"响应体"不是结论）/返回/=/比较词/具体数值（≥2 位数字，三位状态码是其子集）
_CLAUSE_CONCLUSION_RE = re.compile(
    r"(?<![响对相适应反供感])应|返回|→|=|≥|≤|≠|>|<|大于|小于|等于|超过|不足|不超过|至少|最多|介于|闭区间|\d{2,}")
_CLAUSE_NUM_RE = re.compile(r"\d{2,}")          # 数字锚定只认 ≥2 位的具体数值（单个数字太泛，如 1/0/5）
# 自述假设/推断的子句（2026-11-30 第 2 轮修复，回放 t2759 实锤）：大纲"写明上下限是否包含端点"是对测试者的
# 指令而非规格，用例自述"假设需求未声明时按包含端点处理"却凭 4-gram"包含端点"蹭上词锚 → 模型推断类条目被升入
# defect lane，方向与 D2 收紧意图相反。规则：子句自述假设 → 词锚不计（数字锚仍算：需求给出的状态码是硬证据）。
_CLAUSE_ASSUMED_RE = re.compile(r"假设|假定|推测|推断|未声明|未明确|未说明|未给出|未提及")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_CN_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _clauses(expected: str) -> list[str]:
    """按 ；;。，,、换行 切子句；括号内不切（clamp(5,5,5)、（实现 404，记录缺口）保持完整——
    影响面回放实锤：按逗号硬切会把代码式期望切碎致误伤，tid 2709）。"""
    out: list[str] = []
    buf: list[str] = []
    stack: list[str] = []
    for ch in expected or "":
        if ch in _CLAUSE_OPEN:
            stack.append(ch)
        elif ch in _CLAUSE_CLOSE and stack and _CLAUSE_CLOSE[ch] == stack[-1]:
            stack.pop()
        if ch in _CLAUSE_SEPS and not stack:
            if buf:
                out.append("".join(buf).strip())
                buf = []
            continue
        buf.append(ch)
    if buf:
        out.append("".join(buf).strip())
    return [c for c in out if c]


def _clause_has_conclusion(cl: str) -> bool:
    """含结论的子句才核验（"见各点预期"这类无结论片段不单独判）。"""
    return bool(_CLAUSE_CONCLUSION_RE.search(cl or ""))


def _word_signals(text: str, req_text: str, req_low: str) -> int:
    """词锚：英文标识符（≥3 字母）或中文 4-gram 命中需求原文的信号数（与原函数同两族）。"""
    n = 0
    for tok in _WORD_RE.findall(text):
        if tok.lower() in req_low:
            n += 1
    for tok in _CN_RUN_RE.findall(text):
        for i in range(len(tok) - 3):
            if tok[i:i + 4] in req_text:
                n += 1
                break
    return n


def _req_supports_clause(expected: str, req_text: str) -> bool:
    """子句级需求可追溯性（D2）：
    - 子句可溯 = 词锚命中 ≥1（英文标识符或中文 4-gram）**或**数字锚命中（子句里至少一个
      具体数值（≥2 位）在需求原文中以独立数字出现；排除紧跟"."的大纲编号/小数片段——
      p0b 大纲需求含"10."，不排除会把"返回上限 10"锚上）；
    - 数字锚只在子句没有词锚时起决定作用（"或"而非"且"）：2026-11-30 复核实锤，子句里的
      数字常是测试输入/算术过程数而非契约值（"clamp(-7,-10,-5) 返回 -7"、"148（55*3*0.9…）"），
      按数字一票否决会把词锚命中的真缺陷检出用例从 defect lane 推到 dispute；
    - 自述假设/推断的子句（含 假设/假定/推测/推断/未声明/未明确…）词锚不计，只能靠数字锚：大纲指令词
      （"写明上下限是否包含端点"）不是规格，用例自己写明"假设需求未声明"就不能凭蹭词可溯；
    - 整条可溯 = 全部含结论子句可溯；没有任何含结论子句 → 沿用整段 ≥2 信号的原口径。
    取舍：状态码是需求明示的契约值，纯状态码子句（"返回 200"）凭数字即可溯；既无词锚、
    数字也不在需求里的子句不可溯。"""
    exp = expected or ""
    req_text = req_text or ""
    req_low = req_text.lower()
    if not exp.strip() or not req_low.strip():
        return False
    concl = [c for c in _clauses(exp) if _clause_has_conclusion(c)]
    if not concl:
        return _word_signals(exp, req_text, req_low) >= 2
    for cl in concl:
        if not _CLAUSE_ASSUMED_RE.search(cl) and _word_signals(cl, req_text, req_low) >= 1:
            continue                      # 词锚命中（且非自述假设）→ 该子句可溯，数字不否决
        nums = _CLAUSE_NUM_RE.findall(cl)
        if not any(re.search(rf"(?<![\d.]){n}(?![\d.])", req_text) for n in nums):
            return False                 # 无词锚：只能靠数字锚（纯状态码子句"返回 400"）
    return True


def _case_index(conn, task_id: int) -> dict[str, tuple[str, str]]:
    """任务登记用例索引：规范化名 → (expected_basis, expected)。
    2026-11-27 阶段 0 实锤：go/js 渲染层会改名（去 test_ 前缀、加 TestR{轮次}_ 前缀），
    精确名匹配在 go 上一律落空 → 全记"未登记"→ 误判无依据。改用与 origin 判定
    同一套规范化名（case_results.normalize_case_name）。"""
    from .case_results import normalize_case_name
    idx: dict[str, tuple[str, str]] = {}
    for r in conn.execute(
            "SELECT c.name, c.expected_basis, c.expected FROM test_cases c "
            "JOIN test_scripts s ON s.id=c.script_id WHERE s.task_id=?", (task_id,)):
        idx[normalize_case_name(r["name"])] = ((r["expected_basis"] or ""),
                                               (r["expected"] or ""))
    return idx


def is_unfounded(basis: str, expected: str, req_text: str) -> bool:
    """无依据 = 预期在需求里找不到线索，且依据标签属常识/推断一类（或未登记）。
    R6（MTA_BASIS_SCOPE 开）：引用状态码的结论子句未锚上需求 → **不看依据标签**
    直接判无据——两型误报实锤（I1-B 3/5、R1 面板 coupon 3/10）都被标"需求明示"，
    标签面治不了，根治在 oracle（立项卡 2026-12-02 §1）。"""
    basis = basis or "（未登记）"
    if config.BASIS_SCOPE_ENABLED and _code_clauses_unanchored(expected or "",
                                                              req_text or ""):
        return True
    return (not _req_supports(expected or "", req_text)) and (
        any(k in basis for k in UNFOUNDED_BASIS) or basis == "（未登记）")


# ---- R6 数字锚加端点限定（MTA_BASIS_SCOPE，验收 PASS 后 2026-12-02 拍板翻默认开；
# docs/任务卡-R6-…-立项-20261202.md §1）----
# 只否决"引用状态码的结论子句"：①码不在需求原文任何位置 → 未锚上（含糊需求实锤形态）；
# ②码在需求但子句路径资源与码所在需求行互斥 → 跨资源蹭码（R1-coupon 猜想形态）。
# 裸状态码子句（"返回 400"无路径）不判跨资源——需求给出了该码即为锚（D2 判例保护）。
# 无状态码的子句不碰（保护 corpus-001"→False"类真检出）。状态语境守卫：子句须含
# status/状态/HTTP/返回/码 之一才认作"引用状态码"——纯输入值数字（code='ABC123'、
# 时长 100）不算，防止把输入值当契约码误降级。
_SCOPE_CODE_CTX_RE = re.compile(r"status|状态|[Hh]ttp|HTTP|返回|码")
_SCOPE_LINE_SPLIT_RE = re.compile(r"[。；;！!？?\n\r]")
_SCOPE_PATH_RE = re.compile(r"/([A-Za-z_]\w*)")
# QF 中文资源词维度（2026-12-02，tid 3007 实锤：断言"订单读回应 200"蹭"查询优惠券
# 返回 200"行的锚——子句用中文资源词无路径，落裸子句保护白蹭）。口径：
# ①子句与码行都有中文语块、且所有 ≥2 字公共子串都是通用判定语 → 资源互斥（跨资源）；
# ②子句纯状态词/序数词（过滤后无语块）→ 裸子句保护不变（D2 判例不回退）。
# fail-safe 方向：通用表漏词 → 少拦（维持现状），不会把同资源真锚误判成跨资源。
_SCOPE_CN_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
# 整块纯通用判定语/序数词（等于才丢）：这类块不是资源指代
_SCOPE_CN_GENERIC_RUNS = frozenset({
    "状态码", "返回", "存在", "不存在", "成功", "失败", "校验", "校验失败", "字段",
    "完整", "实现", "实际", "契约", "违背", "暴露", "抛出", "异常", "错误", "合法",
    "非法", "输入", "输出", "请求", "响应", "响应体", "接口", "功能", "行为", "场景",
    "结果", "数据", "信息", "内容", "参数", "对应", "相同", "不同", "一致", "保持",
    "第一次", "第二次", "第三次", "再次", "然后", "最后", "首先", "其次", "重复",
    "同一"})
# 公共子串命中即无效的通用判定语（只收中性判定语；动作词如 查询/创建/下单 是资源域
# 指代不收——"下单返回 400"锚"重复下单→400"行是合法同域锚，3007 批判例实锤）
_SCOPE_CN_GENERIC_SUBS = frozenset({
    "返回", "存在", "不存在", "成功", "失败", "校验", "状态", "字段", "完整",
    "实现", "实际", "契约", "违背", "暴露", "异常", "错误", "请求", "响应",
    "结果", "对应", "相同", "一致", "保持", "行为"})


def _cn_resource_runs(text: str) -> list[str]:
    """中文语块提取（≥2 字），整块为纯通用判定语/序数词的丢弃（非资源指代）。"""
    return [r for r in _SCOPE_CN_RUN_RE.findall(text or "")
            if r not in _SCOPE_CN_GENERIC_RUNS]


def _cn_cross(cl_runs: list[str], line_runs: list[str]) -> bool:
    """中文资源互斥：两方语块均非空，且所有 ≥2 字公共子串都是通用判定语 → 互斥。
    任一有效公共子串（如"优惠券""下单"）= 同资源词汇交集 → 不互斥。"""
    if not cl_runs or not line_runs:
        return False
    for a in cl_runs:
        for b in line_runs:
            for i in range(len(a) - 1):
                for j in range(len(b) - 1):
                    k = 0
                    while (i + k < len(a) and j + k < len(b)
                           and a[i + k] == b[j + k]):
                        k += 1
                    if k >= 2 and a[i:i + k] not in _SCOPE_CN_GENERIC_SUBS:
                        return False
    return True


def _cross_resource(cl: str, req_text: str, codes: list) -> bool:
    """跨资源蹭码：①子句带路径资源（/orders），码所在需求行带不同路径资源（/coupons）
    → 互斥即真；②子句带中文资源词（"订单"），码所在行资源词与之互斥（所有 ≥2 字
    公共子串均为通用判定语）→ 互斥即真（QF 2026-12-02）。子句无路径且无中文资源块
    （裸状态码子句"返回 400"）→ 不判跨资源（False，D2 判例保护不回退）。"""
    cl_paths = set(_SCOPE_PATH_RE.findall(cl))
    cl_runs = _cn_resource_runs(cl)
    if not cl_paths and not cl_runs:
        return False
    for line in _SCOPE_LINE_SPLIT_RE.split(req_text or ""):
        if not any(re.search(rf"(?<![\d.]){n}(?![\d.])", line) for n in codes):
            continue
        line_paths = set(_SCOPE_PATH_RE.findall(line))
        if line_paths and cl_paths:
            if not (cl_paths & line_paths):
                return True
            continue    # 路径同资源=强同资源证据 → 该行不再判中文维度（保守优先）
        # 行级状态语境守卫（stage2 回归类实锤 2026-12-02）：行内数字是算术过程数
        # （"amount*percent/100 向下取整"）而非契约码时，不构成"码所在锚行"——
        # 中文互斥不判该行（3007 主判例锚行"存在返回 200"有"返回"语境不受影响）
        if _SCOPE_CODE_CTX_RE.search(line) and _cn_cross(cl_runs, _cn_resource_runs(line)):
            return True
    return False


# ---- Q0 预期族锚定（MTA_EXPECT_ANCHOR，默认关；docs/任务卡-Q0-go场景预期锚定-20261202.md）----
# 证据：R1b go 格 3/3 全争议（tid 2998/3004/3010）——泛需求明示"非法输入与错误处理"，
# "空 title 应 400"类错误处理族预期因码不在泛需求原文被 R6 判无据 → 真检出降争议区。
# 族锚定=需求短语族→预期族的确定性映射（零 LLM）：泛需求含错误处理类别短语 + 子句
# 引用 4xx 码 → 族级有据。2xx 正路族不启用（惯例正路断言误报回潮通道，任务卡 §3）。
_ANCHOR_ERROR_FAMILY_RE = re.compile(
    r"非法输入|错误处理|异常输入|无效输入|异常情况|错误场景|非法取值|异常与错误"
    r"|异常输入与错误|错误与异常|异常路径")
_ANCHOR_4XX_RE = re.compile(r"(?<![\d.])4\d{2}(?![\d.])")


def _family_anchored(cl: str, req_text: str) -> bool:
    """族锚定：需求明示错误处理类别（短语族）且子句引用 4xx 码 → True。"""
    if not _ANCHOR_ERROR_FAMILY_RE.search(req_text or ""):
        return False
    return bool(_ANCHOR_4XX_RE.search(cl or ""))


def _code_clauses_unanchored(expected: str, req_text: str) -> bool:
    """True = 存在引用状态码的结论子句且未锚上需求（码不在原文，或跨资源蹭码）。
    没有引用状态码的结论子句 → False（本判定不生效，其余口径不变）。
    Q0 族锚定（MTA_EXPECT_ANCHOR 默认关）：泛需求明示错误处理短语族 → 4xx 族码的
    子句视为族级已锚上，跳过"码不在原文"未锚判定（跨资源判定不豁免）。"""
    exp = expected or ""
    req_text = req_text or ""
    code_clauses = [c for c in _clauses(exp)
                    if _clause_has_conclusion(c) and _SCOPE_CODE_CTX_RE.search(c)
                    and re.search(r"\d{3}", c)]
    if not code_clauses:
        return False
    for cl in code_clauses:
        if config.EXPECT_ANCHOR_ENABLED and _family_anchored(cl, req_text):
            continue
        codes = re.findall(r"\d{3}", cl)
        if not any(re.search(rf"(?<![\d.]){n}(?![\d.])", req_text) for n in codes):
            return True                    # 码完全不在需求原文（含糊需求实锤形态）
        if _cross_resource(cl, req_text, codes):
            return True                    # 码在需求但子句路径与码所在行互斥（跨资源蹭码形态）
    return False


def audit_retained_failures(conn, task_id: int, stdout: str,
                            failing_nodeids=None) -> dict:
    """逐条保留失败标注依据与可追溯性。返回：
    {"n_failed", "all_unfounded", "basis_summary", "per_case",
     "rows": [{nodeid, name, basis, req_traceable, unfounded}]}"""
    from ..graph.repair import failing_nodeids as _fn
    picker = failing_nodeids or _fn
    nodeids = picker(stdout)
    req_row = conn.execute("SELECT requirement_text FROM test_tasks WHERE id=?",
                           (task_id,)).fetchone()
    req_text = (req_row["requirement_text"] if req_row else "") or ""
    idx = _case_index(conn, task_id)
    rows: list[dict] = []
    for nid in nodeids:
        name = (nid or "").split("::")[-1].split("/")[0]
        basis, expected = idx.get(normalize_case_name(name), ("", ""))
        basis = basis or "（未登记）"
        traceable = _req_supports(expected, req_text)
        unfounded = is_unfounded(basis, expected, req_text)
        rows.append({"nodeid": nid, "name": name, "basis": basis,
                     "req_traceable": traceable, "unfounded": unfounded})
    n = len(rows)
    n_unf = sum(1 for r in rows if r["unfounded"])
    basis_summary = "、".join(f"{r['name'][:24]}={r['basis']}"
                              f"{'/需求可溯' if r['req_traceable'] else '/需求不可溯'}"
                              for r in rows[:6])
    return {"n_failed": n, "n_unfounded": n_unf,
            "all_unfounded": bool(n) and n_unf == n,
            "basis_summary": basis_summary,
            "per_case": json.dumps(rows, ensure_ascii=False)[:400],
            "rows": rows}
