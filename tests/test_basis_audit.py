# -*- coding: utf-8 -*-
"""阶段 2·D4 依据审计器 + 补打留痕表（MTA_BASIS_BACKFILL 默认关；2026-11-30）。

锁：R1–R5 规则各例、真缺陷保护条款 P1/P2、无结论子句不发、旗标默认关、老库自动补表、
scripts/basis_backfill.py 生产库硬拒（铁律 3）。
"""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from test_agent import config as _config
from test_agent.skills import basis_audit as ba

ROOT = Path(__file__).resolve().parent.parent
REQ_GENERIC = "测试项目的核心功能：正常输入、边界值、非法输入与错误处理，覆盖主要接口/函数。"
REQ_RICH = ("优惠券 code 长度 2~8，percent 1~100，min_total ≥ 0；create_coupon 成功返回 201，"
            "use_coupon 重复使用返回 400，read_coupon 不存在返回 404；check_length 长度 8~64 返回 True。")


def _case(name, expected, basis, code="def test_x():\n    pass\n"):
    return {"name": name, "expected": expected, "expected_basis": basis, "code": code, "content": code, "steps": ""}


# ---- R1–R5 ----

def test_R3_多子句惯例断言_疑值惯例():
    """tid 2897 形态：basis=源码推导、多子句、含「按契约」、不可溯 → R3 命中，疑值 惯例。"""
    c = _case("test_四接口成功路径", "create 201、read_coupon 200、order 201；read_order 按契约 200（实现 404，记录缺口）", "源码推导")
    out = ba.audit_case(c, req_text=REQ_GENERIC, in_g_hits=False)
    r3 = [b for b in out if b["rule"] == "R3"]
    assert len(r3) == 1 and r3[0]["suspected"] == "惯例" and "按契约" in r3[0]["evidence"]


def test_R3_可溯的不发():
    """惯例词命中但子句可溯（需求给了 404）→ 不是惯例断言，R3 不发。"""
    c = _case("test_read_coupon", "存在返回 200 且字段一致；不存在返回 404", "源码推导")
    out = ba.audit_case(c, req_text=REQ_RICH, in_g_hits=False)
    assert not [b for b in out if b["rule"] == "R3"]


def test_R1_自报推断但子句可溯_疑值需求明示():
    c = _case("test_dup", "use_coupon 第二次返回 400", "模型推断")
    out = ba.audit_case(c, req_text=REQ_RICH, in_g_hits=False)
    r1 = [b for b in out if b["rule"] == "R1"]
    assert len(r1) == 1 and r1[0]["suspected"] == "需求明示" and "use_coupon" in r1[0]["evidence"]


def test_R1_不可溯不发():
    c = _case("test_x", "空串与纯空白返回 422（长度不足 2）；特殊字符返回 201", "源码推导")
    assert not [b for b in ba.audit_case(c, req_text=REQ_GENERIC, in_g_hits=False) if b["rule"] == "R1"]


def test_R2_命中假设靶点_疑值假设basis_复用D1匹配函数():
    """R2 走 gen_tests.case_hits_hypothesis + resolve_inherit_basis（单一真源）：用例名含靶点函数且 expected 与 H1 重叠。"""
    hyps = [{"id": "H1", "target": "checker.py::check_length", "basis": "需求明示",
             "expected": "长度 8、9、63、64 返回 True；7、65 返回 False"}]
    c = _case("test_check_length_边界值分析", "长度 64 返回 True；65 返回 False", "模型推断")
    out = ba.audit_case(c, req_text=REQ_GENERIC, hypotheses=hyps, in_g_hits=False)
    r2 = [b for b in out if b["rule"] == "R2"]
    assert len(r2) == 1 and r2[0]["suspected"] == "需求明示"
    ev = json.loads(r2[0]["evidence"])
    assert ev["hyp"] == "H1" and ev["target"] == "checker.py::check_length"


def test_R2_零重叠不继承():
    hyps = [{"id": "H1", "target": "checker.py::check_length", "basis": "需求明示", "expected": "长度 8、9、63、64 返回 True"}]
    c = _case("test_check_length_None", "None 输入触发 TypeError", "模型推断")
    assert not [b for b in ba.audit_case(c, req_text=REQ_GENERIC, hypotheses=hyps, in_g_hits=False) if b["rule"] == "R2"]


def test_R4_basis未登记():
    out = ba.audit_case(_case("t", "返回 200", ""), req_text=REQ_GENERIC, in_g_hits=False)
    assert len(out) == 1 and out[0]["rule"] == "R4" and out[0]["suspected"] == "待补" and out[0]["current"] == "（未登记）"


def test_R5_需求明示但不可溯_疑值模型推断():
    """样本不含数值/边界锚（有则 P2 保护、不发）——纯行为断言自报需求明示却不可溯 → R5。"""
    c = _case("t", "四类齐备且长度合法返回 True；缺任一类返回 False", "需求明示")
    out = ba.audit_case(c, req_text=REQ_GENERIC, in_g_hits=False)
    assert [b["rule"] for b in out] == ["R5"] and out[0]["suspected"] == "模型推断"


# ---- 真缺陷保护条款 ----

def test_保护P1_g_scores检出且不可溯_不发改判():
    """corpus-001 '64→False' 形态：defect lane ∧ 名在 g_scores 检出名单 ∧ 不可溯 → R3/R5 都不发（否则真缺陷被埋进争议区）。"""
    prot = ba.true_defect_protected(name="x", basis="源码推导", expected="全满足返回 True", req_text=REQ_GENERIC, in_g_hits=True)
    assert prot["protected"] and prot["by"] == "P1"
    c = _case("test_is_strong_判定表", "全满足返回 True；其余三组返回 False", "源码推导")
    assert ba.audit_case(c, req_text=REQ_GENERIC, in_g_hits=True) == []


def test_保护P2_数值结论锚():
    """expected 含具体数值→结论（64 返回 True / 7→False / 断言期望 10 / 返回 hi-1）且不可溯 → P2。"""
    for e in ("长度7返回False；8返回True；63返回True；64返回False", "7→False, 8→True, 63→True, 64→True, 65→False",
              "x==hi 时应返回 hi（闭区间需求），实际源码返回 hi-1，断言按需求期望 10"):
        assert ba._has_numeric_conclusion(e), e
        assert ba.true_defect_protected(name="x", basis="需求明示", expected=e, req_text=REQ_GENERIC, in_g_hits=None)["by"] == "P2"


def test_保护P2_边界语义_比较符号无数字也保护():
    assert ba.true_defect_protected(name="x", basis="需求明示", expected="x<lo 返回 lo；x>=hi 返回 hi（闭区间）",
                                    req_text=REQ_GENERIC, in_g_hits=None)["by"] == "P2"
    assert ba.true_defect_protected(name="x", basis="需求明示", expected="1-4 小时成功（4 小时含端点）；5 小时 400",
                                    req_text=REQ_GENERIC, in_g_hits=None)["by"] == "P2"


def test_保护不误伤_状态码不是数值锚():
    """三位状态码（422/201/400）是惯例断言最常见形态，不算数值锚——否则阶段 0 的 coupon 误报全被保护。"""
    for e in ("全部返回 4xx（422），不得返回 5xx 或 201", "空串与纯空白返回 422（长度不足 2）；特殊字符 '@#$' 长度 3 返回 201",
              "全部返回 422（4xx），服务不崩溃"):
        assert not ba._has_numeric_conclusion(e), e
    c = _case("t", "空串与纯空白返回 422（长度不足 2）；特殊字符 '@#$' 长度 3 返回 201", "源码推导")
    assert [b["rule"] for b in ba.audit_case(c, req_text=REQ_GENERIC, in_g_hits=None)] == ["R3"]


def test_无含结论子句_不发任何改判():
    """'见各点预期' 模板占位（t2892 真缺陷检出形态）→ 审计器无依据，R3/R5 都不发。"""
    assert ba.audit_case(_case("t", "见各点预期", "需求明示"), req_text=REQ_GENERIC, in_g_hits=None) == []


def test_已在无据集的不算保护():
    assert not ba.true_defect_protected(name="x", basis="惯例", expected="x", req_text=REQ_GENERIC, in_g_hits=True)["protected"]


# ---- 旗标与表 ----

def test_旗标默认关(monkeypatch):
    monkeypatch.delenv("MTA_BASIS_BACKFILL", raising=False)
    import importlib
    assert _config.BASIS_BACKFILL_ENABLED is False
    importlib.reload(_config)          # 恢复


def test_旗标开(monkeypatch):
    monkeypatch.setenv("MTA_BASIS_BACKFILL", "1")
    import importlib
    importlib.reload(_config)
    try:
        assert _config.BASIS_BACKFILL_ENABLED is True
    finally:
        monkeypatch.delenv("MTA_BASIS_BACKFILL", raising=False)
        importlib.reload(_config)


def test_老库自动补表basis_backfill_log(tmp_path):
    """老库缺表：init_db 迁移后存在且列齐（走 schema IF NOT EXISTS，_migrate 幂等执行整段 schema，不手写 ALTER）。"""
    from test_agent.store import db
    p = tmp_path / "t.db"
    db.init_db(p)
    conn = sqlite3.connect(p)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(basis_backfill_log)")}
    conn.close()
    assert {"id", "task_id", "case_id", "field", "before", "after", "rule", "method", "evidence",
            "llm_call_id", "status", "created_at"} <= cols


def test_留痕表状态机CHECK(tmp_path):
    from test_agent.store import db
    p = tmp_path / "t.db"
    db.init_db(p)
    conn = sqlite3.connect(p)
    conn.execute("INSERT INTO users(username, password_hash, role) VALUES ('u','x','admin')")
    conn.execute("INSERT INTO projects(user_id, name, repo_url, primary_language) VALUES (1,'p','r','python')")
    conn.execute("INSERT INTO test_tasks(project_id, user_id, requirement_text) VALUES (1,1,'r')")
    conn.execute("INSERT INTO basis_backfill_log(task_id, case_id, field, before, after, rule, method, status) "
                 "VALUES (1,NULL,'expected_basis','源码推导','惯例','R3','rule','pending')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO basis_backfill_log(task_id, rule, status) VALUES (1,'R1','bogus')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO basis_backfill_log(task_id, rule, method, status) VALUES (1,'R1','magic','pending')")
    conn.close()


# ---- 驱动器 ----

def _load_script():
    f = ROOT / "scripts" / "basis_backfill.py"
    spec = importlib.util.spec_from_file_location("basis_backfill_script", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_驱动器_生产库硬拒():
    """铁律 3：--db 指向生产库且无 --i-know-this-is-prod → _guard 返回 None（main 退出 2）。"""
    m = _load_script()
    assert m._guard(Path("data/test_agent.db"), False) is None
    assert m._guard(m.PROD_DB, False) is None
    assert m._guard(m.COPY_DB, False) == m.COPY_DB            # 副本放行
    assert m._guard(m.PROD_DB, True) == m.PROD_DB.resolve()   # 显式确认放行


def test_驱动器_默认db是副本():
    m = _load_script()
    assert Path(m.COPY_DB).name == "test_agent_copy_d4.db"
    assert m.COPY_DB.resolve() != m.PROD_DB.resolve()


def test_驱动器_干净副本打开即补留痕表_生产库口径不动schema(tmp_path):
    """复核轮实锤（2026-11-30）：Copy-Item 生产库的副本缺 basis_backfill_log（生产库只读、从未迁移），
    --self-check 第一步就崩 no such table。_conn 默认对非生产库走 store/db._migrate 幂等补表+索引
    （schema IF NOT EXISTS，不手写 ALTER）；migrate=False（生产库口径）不碰 schema。"""
    from test_agent.store import db
    p = tmp_path / "copy.db"
    db.init_db(p)
    c = sqlite3.connect(p)
    c.execute("DROP TABLE basis_backfill_log")            # 模拟生产库原样复制（无第 45 张表）
    c.commit()
    c.close()
    m = _load_script()
    assert m._is_prod(p) is False and m._is_prod(m.PROD_DB) is True and m._is_prod(m.COPY_DB) is False
    conn = m._conn(p)                                      # 默认 migrate=True
    names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','index')")}
    conn.close()
    assert {"basis_backfill_log", "idx_basis_backfill_task"} <= names
    c = sqlite3.connect(p)
    c.execute("DROP TABLE basis_backfill_log")
    c.commit()
    c.close()
    conn = m._conn(p, migrate=False)                      # 生产库口径：不隐式改 schema
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert "basis_backfill_log" not in names


def test_audit_task_定位到条且最新版本胜出(tmp_path):
    from test_agent.store import db
    p = tmp_path / "t.db"
    db.init_db(p)
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.execute("INSERT INTO users(username, password_hash, role) VALUES ('u','x','admin')")
    conn.execute("INSERT INTO projects(user_id, name, repo_url, primary_language) VALUES (1,'p','r','python')")
    conn.execute("INSERT INTO test_tasks(project_id, user_id, requirement_text) VALUES (1,1,?)", (REQ_GENERIC,))
    conn.execute("INSERT INTO test_scripts(task_id, version, filename, framework, content, content_hash) VALUES (1,1,'a.py','pytest','','h1')")
    conn.execute("INSERT INTO test_scripts(task_id, version, filename, framework, content, content_hash) VALUES (1,2,'a.py','pytest','','h2')")
    sid1 = conn.execute("SELECT id FROM test_scripts WHERE version=1").fetchone()[0]
    sid2 = conn.execute("SELECT id FROM test_scripts WHERE version=2").fetchone()[0]
    conn.execute("INSERT INTO test_cases(script_id, name, expected, expected_basis, source, content) VALUES (?,?,?,?,?,?)",
                 (sid1, "test_a", "create 201；read_order 按契约 200", "源码推导", "ai", ""))
    conn.execute("INSERT INTO test_cases(script_id, name, expected, expected_basis, source, content) VALUES (?,?,?,?,?,?)",
                 (sid2, "test_a", "create 201 返回", "需求明示", "ai", ""))   # v2 覆盖 v1
    conn.commit()
    out = ba.audit_task(conn, 1, g_available=False)
    cid2 = conn.execute("SELECT id FROM test_cases WHERE script_id=? AND name='test_a'", (sid2,)).fetchone()[0]
    assert len(out) == 1
    assert out[0]["task_id"] == 1 and out[0]["case_id"] == cid2 and out[0]["current"] == "需求明示"
    assert out[0]["rule"] == "R5"            # v2 的 expected 无假设靶点、不可溯、自报需求明示 → R5
    conn.close()
