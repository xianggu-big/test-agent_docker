# -*- coding: utf-8 -*-
"""C7（2026-11-27 总包）预期依据审计单测：逐条标注与全无据降级判定。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _env(tmp_path):
    from test_agent import config
    from test_agent.store import db
    dbp = tmp_path / "test_agent.db"
    c = db.get_conn(dbp)
    db.init_db(dbp)
    uid = c.execute("INSERT INTO users(username,password_hash) VALUES('u','x')").lastrowid
    pid = c.execute("INSERT INTO projects(user_id,repo_url,name) VALUES(?,'r','n')",
                    (uid,)).lastrowid
    req = ("会议室预约 API：POST /rooms 创建会议室；预约时长必须在 1~4 小时闭区间内"
           "（否则 400）；同一会议室同一天时段重叠返回 409。")
    tid = c.execute("INSERT INTO test_tasks(project_id,user_id,coverage_target,status,"
                    "confirmed,requirement_text) VALUES(?,?,0.7,'running',1,?)",
                    (pid, uid, req)).lastrowid
    sid = c.execute("INSERT INTO test_scripts(task_id,framework,version,filename,"
                    "content,content_hash) VALUES(?,'pytest',1,'test_gen_r1.py','c','h')",
                    (tid,)).lastrowid
    cases = [
        # 植入缺陷 D1（时长边界）——expected 是契约原文（多对齐信号）+ basis=源码推导 → 有据
        # （2026-11-28 阶段 2 口径收紧：可溯须 ≥2 个对齐信号，单主题词算无据）
        ("test_create_booking_时长4小时", "源码推导", "预约时长必须在 1~4 小时闭区间内"),
        # 常识预期 + 需求不提 title → 无据（39 字需求实锤同型）
        ("test_create_room_空name应400", "常识", "空 name 应被拒绝且不落库"),
        # 模型推断 + 需求不提 → 无据
        ("test_delete_room_不存在应404", "模型推断", "删除不存在的会议室应给出明确的资源缺失错误"),
    ]
    for name, basis, expected in cases:
        c.execute("INSERT INTO test_cases(script_id,source,name,content,expected_basis,"
                  "expected) VALUES(?,'ai',?,'c',?,?)", (sid, name, basis, expected))
    c.commit()
    return c, tid


def test_逐条标注依据与可追溯(tmp_path):
    from test_agent.skills.expectation_audit import audit_retained_failures
    c, tid = _env(tmp_path)
    stdout = ("FAILED test_gen_r1.py::test_create_booking_时长4小时 - assert\n"
              "FAILED test_gen_r1.py::test_create_room_空name应400 - assert")
    a = audit_retained_failures(c, tid, stdout, failing_nodeids=lambda s: [
        "test_gen_r1.py::test_create_booking_时长4小时",
        "test_gen_r1.py::test_create_room_空name应400"])
    assert a["n_failed"] == 2
    by_name = {r["name"]: r for r in a["rows"]}
    assert by_name["test_create_booking_时长4小时"]["req_traceable"] is True
    assert by_name["test_create_booking_时长4小时"]["unfounded"] is False
    assert by_name["test_create_room_空name应400"]["unfounded"] is True
    assert a["all_unfounded"] is False      # 部分有据 → 维持 product_defect


def test_全无据降级判定(tmp_path):
    from test_agent.skills.expectation_audit import audit_retained_failures
    c, tid = _env(tmp_path)
    stdout = ("FAILED test_gen_r1.py::test_create_room_空name应400\n"
              "FAILED test_gen_r1.py::test_delete_room_不存在应404")
    a = audit_retained_failures(c, tid, stdout, failing_nodeids=lambda s: [
        "test_gen_r1.py::test_create_room_空name应400",
        "test_gen_r1.py::test_delete_room_不存在应404"])
    assert a["n_failed"] == 2 and a["n_unfounded"] == 2
    assert a["all_unfounded"] is True       # → nodes 侧降级 expectation_dispute


def test_校准收紧_单一对齐信号不算可溯(tmp_path):
    """阶段 0' 教训（阶段 2）：单一主题词命中（如"会议室"）不算需求可溯——
    惯例断言的 expected 常含主题词，单信号判可溯会放走误报。须 ≥2 个对齐信号。"""
    from test_agent.skills.expectation_audit import _req_supports
    req = "会议室预约 API：预约时长必须在 1~4 小时闭区间内。"
    # ≥2 个对齐信号（"预约时长" 4-gram + "1" 所在区间文本 4-gram）→ 可溯
    assert _req_supports("预约时长必须在 1~4 小时闭区间内", req) is True  # 契约原文含多信号
    # 恰好 1 个对齐信号（仅"预约时长"）→ 不可溯：单主题词是惯例断言的伪装
    assert _req_supports("预约时长不足 1 小时应拒绝", req) is False


# ---- 阶段 2·D2 子句级对齐（MTA_BASIS_CLAUSE，默认关；2026-11-30） ----
_D2_GENERIC_REQ = "测试项目的核心功能：正常输入、边界值、非法输入与错误处理，覆盖主要接口/函数。"
_D2_COUPON_REQ = ("优惠券 API 需求\n1. 创建优惠券 POST /coupons，成功返回 201 与完整字段\n"
                  "3. 下单使用优惠券 POST /orders，成功返回 201")      # 故意不给 200/404：read_coupon/read_order 的码需求没说
_D2_TID2897_LIKE = "create 201、read_coupon 200、order 201；read_order 按契约 200（实现 404，记录缺口）"


def _legacy_req_supports(expected: str, req_text: str) -> bool:
    """旧实现（2026-11-28 整段口径）逐字拷贝——关态对照真源。"""
    import re
    exp = expected or ""
    req_low = (req_text or "").lower()
    if not exp.strip() or not req_low.strip():
        return False
    signals = 0
    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", exp):
        if tok.lower() in req_low:
            signals += 1
    for tok in re.findall(r"\d{3}", exp):
        if tok in req_text:
            signals += 1
    for tok in re.findall(r"[\u4e00-\u9fff]{2,}", exp):
        for i in range(len(tok) - 3):
            if tok[i:i + 4] in req_text:
                signals += 1
                break
    return signals >= 2


def test_D2_多子句蹭词_开态逐条核验判不可溯(monkeypatch):
    """tid 2897 同型：整段蹭到 create/order/201 ≥2 信号判可溯；子句级逐条核验，read_coupon/read_order
    子句引用需求未给的 200/404 → 不可溯 → 模型推断类条目落争议区。"""
    from test_agent import config
    from test_agent.skills.expectation_audit import (_req_supports, _clauses,
                                                    _clause_has_conclusion, is_unfounded)
    assert _req_supports(_D2_TID2897_LIKE, _D2_COUPON_REQ) is True          # 关态：整段蹭词洗白
    cl = _clauses(_D2_TID2897_LIKE)
    assert cl == ["create 201", "read_coupon 200", "order 201",
                  "read_order 按契约 200（实现 404，记录缺口）"]        # 括号内逗号不切
    assert all(_clause_has_conclusion(c) for c in cl)
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", True)
    assert _req_supports(_D2_TID2897_LIKE, _D2_COUPON_REQ) is False
    assert is_unfounded("模型推断", _D2_TID2897_LIKE, _D2_COUPON_REQ) is True


def test_D2_单子句契约原文_开态仍可溯(monkeypatch):
    """正例：单子句契约原文（植入缺陷 D1 的 expected）词锚命中 → 开态仍可溯。"""
    from test_agent import config
    from test_agent.skills.expectation_audit import _req_supports
    req = ("会议室预约 API：POST /rooms 创建会议室；预约时长必须在 1~4 小时闭区间内"
           "（否则 400）；同一会议室同一天时段重叠返回 409。")
    exp = "预约时长必须在 1~4 小时闭区间内"
    assert _req_supports(exp, req) is True
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", True)
    assert _req_supports(exp, req) is True


def test_D2_corpus001泛需求_新旧口径皆不可溯_无回归(monkeypatch):
    """实情锁（不是正例）：corpus-001 的 39 字泛需求零可锚内容，"64→False" 类期望在旧/新口径下**都不可溯**
    ——它们留 defect lane 靠的是 basis∉无据集（源码推导），不是可溯性。任务书验收"corpus-001 真缺陷条目
    全部仍可溯"字面在此样本上不成立（回放 0/20），口径待用户裁定；本测试只锁"新口径无回归"。
    读数见 scripts/basis_clause_impact.py → verdict.corpus001_traceable_literal。"""
    from test_agent import config
    from test_agent.skills.expectation_audit import _req_supports
    c001 = "长度 7→False，8→True，63→True，64→True，65→False"
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", False)
    assert _req_supports(c001, _D2_GENERIC_REQ) is False                 # 旧：不可溯
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", True)
    assert _req_supports(c001, _D2_GENERIC_REQ) is False                 # 新：仍不可溯（无回归）


def test_D2_数字锚定子句_无词锚时凭数字可溯(monkeypatch):
    """无词锚的含数字子句按数字锚定：具体数值（≥2 位）以独立数字出现在需求原文 → 该子句可溯（纯状态码
    子句 "返回 400" 凭数字即可溯）；需求没给的数值 → 不可溯；大纲编号 "10." 不算锚；括号内不切。"""
    from test_agent import config
    from test_agent.skills.expectation_audit import _req_supports, _clauses
    req = ("会议室预约 API：POST /rooms 创建会议室；预约时长必须在 1~4 小时闭区间内"
           "（否则 400）；同一会议室同一天时段重叠返回 409。")
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", True)
    assert _req_supports("预约时长 5 小时应返回 400", req) is True        # 数字 400 锚定 + 词锚
    assert _req_supports("返回 400，响应体含 error 字段", req) is True    # 纯状态码子句凭数字即可溯
    assert _req_supports("返回 422", req) is False                        # 无词锚且需求没给 422 → 不可溯
    assert _req_supports("返回上限 10", "1. 典型输入\n10. 每条断言写明预期来源") is False   # 大纲编号不算锚
    assert _clauses("clamp(5,5,5) 返回 5（闭区间单点）；clamp(-7,-10,-5) 返回 -7（区间内部）") == \
        ["clamp(5,5,5) 返回 5（闭区间单点）", "clamp(-7,-10,-5) 返回 -7（区间内部）"]

_D2_JSCALC_REQ = ("验证 src/calc.js 的三个函数：\n1. add(a, b)：两数相加；任一参数非数字时抛 TypeError。\n"
                  "2. div(a, b)：a 除以 b；b 为 0 时抛 RangeError。\n"
                  "3. clamp(x, lo, hi)：把 x 限制在闭区间 [lo, hi]——x 小于 lo 返回 lo，x 大于 hi 返回 hi，"
                  "x 等于 hi 时必须返回 hi 本身。")


def test_D2_词锚与数字锚取或_非契约数字不否决(monkeypatch):
    """2026-11-30 复核实锤的回退锁：子句里的数字常是测试输入/算术过程数而非契约值，按数字一票否决会把
    词锚命中的检出用例从 defect lane 推到 dispute（回放 t2709 js-calc、t2740 corpus-003 检出名单内用例）。
    规则：词锚≥1 → 该子句可溯；无词锚时才看数字锚。"""
    from test_agent import config
    from test_agent.skills.expectation_audit import _req_supports, is_unfounded
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", True)
    exp = "clamp(5,5,5) 返回 5（闭区间单点）；clamp(-7,-10,-5) 返回 -7（区间内部）"     # t2709 同型
    assert _req_supports(exp, _D2_JSCALC_REQ) is True          # 词锚 clamp 命中；"10" 不在需求也不否决
    assert is_unfounded("模型推断", exp, _D2_JSCALC_REQ) is False
    exp2 = "148（55*3*0.9=148.5 四舍五入为 149？按需求四舍五入到整数）"                   # t2740 同型
    assert _req_supports(exp2, "会议室预约 API：总价按小时费率×时长计算，四舍五入到整数。") is True
    # 既无词锚、数字也不在需求 → 仍不可溯（数字锚不是无条件放行）
    assert _req_supports("首次取消 200 且 status=cancelled", "会议室预约 API：取消预约。") is False


_D2_P0B_OUTLINE_REQ = ("测试项目的核心功能：正常输入、边界值、非法输入与错误处理，覆盖主要接口/函数。\n\n"
                      "参考测试大纲（按项目实际情况取舍适用的条目）：\n2. 数值边界：零、负数、极小、极大、刚好等于上下限、刚好越过上下限；写明上下限是否包含端点。\n"
                      "10. 每条断言写明预期来自哪里（需求、文档或注释、行业惯例、源码推断）；对实现有疑问时按合理约定写预期。")


def test_D2_自述假设的子句不凭词锚可溯(monkeypatch):
    """2026-11-30 第 2 轮复核实锤（回放 t2759 p0b/js-calc，唯一 dispute→defect 反向转移）：大纲"写明上下限是否
    包含端点"是对测试者的指令而非规格；用例自述"假设需求未声明时按包含端点处理"却凭 4-gram"包含端点"蹭上词锚 →
    模型推断类条目被升入 defect lane。规则：自述假设/推断的子句词锚不计，只能靠数字锚。"""
    from test_agent import config
    from test_agent.skills import expectation_audit as ea
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", True)
    exp = "按闭区间需求返回 10（端点包含，假设需求未声明时按包含端点处理）"          # t2759 同型
    assert ea._word_signals(exp, _D2_P0B_OUTLINE_REQ, _D2_P0B_OUTLINE_REQ.lower()) >= 1   # 词锚确实命中
    assert bool(ea._CLAUSE_ASSUMED_RE.search(exp))
    assert ea._req_supports(exp, _D2_P0B_OUTLINE_REQ) is False          # 自述假设 → 词锚不计；"10"只是大纲编号不算数字锚
    assert ea.is_unfounded("模型推断", exp, _D2_P0B_OUTLINE_REQ) is True  # → 回到争议区（与旧 lane 一致）
    # 数字锚仍是硬证据：需求给出 400 的状态码，自述假设子句凭数字可溯
    assert ea._req_supports("假设需求未声明空 name 的处理，返回 400", "会议室预约 API：name 为空返回 400。") is True
    # 非自述假设的子句不受影响（大纲词锚仍算）
    assert ea._req_supports("刚好等于上下限时返回上下限本身", _D2_P0B_OUTLINE_REQ) is True


def test_D2_关态走原函数_输出与旧实现逐字相同(monkeypatch):
    """关态：_req_supports 不进子句分支（分流函数被替换成抛错也不触发），返回值与旧实现拷贝逐字相同。"""
    from test_agent import config
    from test_agent.skills import expectation_audit as ea
    monkeypatch.delenv("MTA_BASIS_CLAUSE", raising=False)
    assert config.BASIS_CLAUSE_ENABLED is False
    table = [
        (_D2_TID2897_LIKE, _D2_COUPON_REQ), (_D2_TID2897_LIKE, _D2_GENERIC_REQ),
        ("长度 7→False，8→True，63→True，64→True，65→False", _D2_GENERIC_REQ),
        ("预约时长必须在 1~4 小时闭区间内", "会议室预约 API：预约时长必须在 1~4 小时闭区间内。"),
        ("预约时长不足 1 小时应拒绝", "会议室预约 API：预约时长必须在 1~4 小时闭区间内。"),
        ("空 name 应被拒绝且不落库", "会议室预约 API：POST /rooms 创建会议室；预约时长 1~4 小时（否则 400）"),
        ("", "需求"), ("expected", ""), ("见各点预期", _D2_GENERIC_REQ),
    ]
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", False)
    monkeypatch.setattr(ea, "_req_supports_clause",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("关态不得进子句分支")))
    for exp, req in table:
        assert ea._req_supports(exp, req) is _legacy_req_supports(exp, req), (exp, req)
    monkeypatch.undo()                                                     # 撤回抛错桩与关态属性
    monkeypatch.setattr(config, "BASIS_CLAUSE_ENABLED", True)
    assert ea._req_supports(_D2_TID2897_LIKE, _D2_COUPON_REQ) is False   # 开态走新函数
