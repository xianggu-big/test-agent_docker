# -*- coding: utf-8 -*-
"""D8：expected_basis=需求明示 的确定性校验（零重叠假标注降级模型推断）。"""
from test_agent.skills.gen_tests import _verify_expected_basis

REQ = "对被测项目做功能测试：输入校验（空值/越界）、正常路径、边界值；行覆盖率目标 70%。"


def test_零重叠假标注被降级():
    cases = [{"name": "test_a", "expected": "中间 AND 转为 and", "input": "全大写小词",
              "expected_basis": "需求明示", "code": "def test_a():\n    pass\n"}]
    downgraded = _verify_expected_basis(cases, REQ)
    assert downgraded == ["test_a"]
    assert cases[0]["expected_basis"] == "模型推断"


def test_有重叠的真标注保留():
    cases = [{"name": "test_b", "expected": "输入为空值时拒绝", "input": "空值输入",
              "expected_basis": "需求明示", "code": "def test_b():\n    pass\n"}]
    downgraded = _verify_expected_basis(cases, REQ)
    assert downgraded == []
    assert cases[0]["expected_basis"] == "需求明示"


def test_模板用例不校验():
    """模板形态的 expected_basis 由渲染器语义负责，零重叠也不动。"""
    cases = [{"name": "test_t", "expected": "见各点预期", "expected_basis": "需求明示",
              "template": "T2", "slots": {}}]
    assert _verify_expected_basis(cases, REQ) == []
    assert cases[0]["expected_basis"] == "需求明示"


def test_无需求或其他标注不动():
    cases = [{"name": "test_c", "expected": "中间 AND 转为 and", "expected_basis": "需求明示",
              "code": "def test_c():\n    pass\n"},
             {"name": "test_d", "expected": "任意", "expected_basis": "源码推导",
              "code": "def test_d():\n    pass\n"}]
    assert _verify_expected_basis(cases, "") == []          # 无需求无法校验，诚实不判
    assert cases[0]["expected_basis"] == "需求明示"
    assert cases[1]["expected_basis"] == "源码推导"          # 其他标注不受影响


# ---- 阶段 2·D1 依据透传（MTA_BASIS_INHERIT，默认关；2026-11-30） ----
from test_agent import config as _config
from test_agent.skills.gen_tests import (_inherit_basis_from_hypotheses, case_hits_hypothesis,
                                         hypothesis_target_tokens, inherit_basis)


def _hyp(hid, target, basis, expected="长度 8、9、63、64 返回 True"):
    return {"id": hid, "target": target, "input_construction": "构造输入", "expected": expected, "basis": basis}


_HYPS = [_hyp("H1", "checker.py::check_length", "需求明示"),
         _hyp("H2", "checker.py::has_digit", "惯例", expected="无数字返回 False")]


def _case(name, func, basis, expected="长度 8、9、63、64 返回 True"):
    return {"name": name, "expected": expected, "input": "合法长度串", "steps": f"调用 {func}(...)",
            "expected_basis": basis, "code": f"from checker import {func}\n\n\ndef {name}():\n    assert {func}('Abcdef12') is True\n"}


def _flags_on(monkeypatch):
    monkeypatch.setattr(_config, "BASIS_INHERIT_ENABLED", True)
    monkeypatch.setattr(_config, "HYPOTHESIS_SHEET_ENABLED", True)


def test_D1_命中靶点_继承假设依据(monkeypatch):
    """开态：用例代码调 check_length（H1 靶点）且 expected 与 H1 重叠 → basis 透传为需求明示，留痕 basis_source。"""
    _flags_on(monkeypatch)
    cases = [_case("test_len", "check_length", "模型推断")]
    recs = _inherit_basis_from_hypotheses(cases, {"hypotheses": _HYPS})
    assert cases[0]["expected_basis"] == "需求明示"
    assert cases[0]["basis_source"] == {"kind": "inherit", "hyp": "H1", "from": "模型推断",
                                         "resolved_by": "single"}
    assert recs == [{"name": "test_len", "from": "模型推断", "to": "需求明示",
                     "resolved_by": "single", "hyps": ["H1"]}]


def test_D1_不命中不变(monkeypatch):
    """开态：用例调的函数不在假设单靶点里 → basis 不动、不留痕、返回空清单。"""
    _flags_on(monkeypatch)
    cases = [_case("test_other", "has_uppercase", "模型推断", expected="含大写返回 True")]
    assert _inherit_basis_from_hypotheses(cases, {"hypotheses": _HYPS}) == []
    assert cases[0]["expected_basis"] == "模型推断" and "basis_source" not in cases[0]


def test_D1_旗标关_cases一字不动(monkeypatch):
    """关态（两旗标任一关）→ 入口直接返回空清单，cases 深拷贝逐字相同（路径逐字节不变）。
    （2026-12-02 拍板 A：两旗标默认开=cx1 验收底座，关态覆盖改显式 setattr——delenv 不回退 import 时值。）"""
    import copy
    assert _config.BASIS_INHERIT_ENABLED is True and _config.HYPOTHESIS_SHEET_ENABLED is True
    for inherit_on, hyp_on in ((False, False), (False, True), (True, False)):
        monkeypatch.setattr(_config, "BASIS_INHERIT_ENABLED", inherit_on)
        monkeypatch.setattr(_config, "HYPOTHESIS_SHEET_ENABLED", hyp_on)
        cases = [_case("test_len", "check_length", "模型推断")]
        before = copy.deepcopy(cases)
        assert _inherit_basis_from_hypotheses(cases, {"hypotheses": _HYPS}) == []
        assert cases == before
    monkeypatch.undo()
    # 旗标开但 strat 无假设单（priorities 形态）→ 同样不动
    _flags_on(monkeypatch)
    cases = [_case("test_len", "check_length", "模型推断")]
    assert _inherit_basis_from_hypotheses(cases, {"priorities": [{"x": 1}]}) == []
    assert cases[0]["expected_basis"] == "模型推断"


def test_D1_惯例只降不升():
    """h.basis=惯例：用例自报模型推断 → 不动（惯例失败只进争议区，不把推断洗成惯例）；自报需求明示 → 改惯例。"""
    cases = [_case("test_digit", "has_digit", "模型推断", expected="无数字返回 False"),
             {"name": "test_digit2", "code": "from checker import has_digit\n\n\ndef test_digit2():\n    assert has_digit('abc') is False\n",
              "expected": "无数字返回 False", "expected_basis": "需求明示"}]
    recs = inherit_basis(cases, _HYPS)
    assert cases[0]["expected_basis"] == "模型推断" and "basis_source" not in cases[0]
    assert cases[1]["expected_basis"] == "惯例" and cases[1]["basis_source"]["from"] == "需求明示"
    assert [r["name"] for r in recs] == ["test_digit2"]


# ---- 阶段 3（2026-12-01 设计方案 §7）：关态逐字节不变锁（实现前先立锁） ----

def test_阶段3关态_惯例假设在场_四旗标全关_cases不动(monkeypatch):
    """gen_tests cases 不变（关态承诺 §7）：D1 入口四旗标全关返回 []，即便 strat 带
    惯例假设、用例命中靶点且 expected 重叠也一字不改（件②豁免不在此路径，落库前才可能盖章）。"""
    import copy
    # 2026-12-02 拍板 A：四旗标默认开，关态覆盖改显式 setattr（delenv 不回退 import 时值）
    monkeypatch.setattr(_config, "BASIS_INHERIT_ENABLED", False)
    monkeypatch.setattr(_config, "HYPOTHESIS_SHEET_ENABLED", False)
    monkeypatch.setattr(_config, "CONVENTION_EXEMPT_ENABLED", False)
    monkeypatch.setattr(_config, "HYP_GATE_ENABLED", False)
    cases = [_case("test_digit", "has_digit", "模型推断", expected="无数字返回 False")]
    before = copy.deepcopy(cases)
    assert _inherit_basis_from_hypotheses(cases, {"hypotheses": _HYPS}) == []
    assert cases == before
    assert cases[0]["expected_basis"] == "模型推断" and "basis_source" not in cases[0]


# ---- 阶段 3·件② 惯例豁免标记（MTA_CONVENTION_EXEMPT，默认关；2026-12-01 设计方案-阶段3 §3） ----
import copy   # noqa: E402

from test_agent.skills.gen_tests import _convention_exempt   # noqa: E402


def _exempt_flags_on(monkeypatch):
    monkeypatch.setattr(_config, "CONVENTION_EXEMPT_ENABLED", True)
    monkeypatch.setattr(_config, "HYPOTHESIS_SHEET_ENABLED", True)


def test_件2_惯例假设命中重叠_改标留痕(monkeypatch):
    """开态：basis='惯例' 假设命中（靶点 has_digit）且 expected 2-gram 重叠 → 改标惯例，
    basis_source={kind:convention_exempt, hyp, from}——expected/代码一字不动。"""
    _exempt_flags_on(monkeypatch)
    cases = [_case("test_digit", "has_digit", "模型推断", expected="无数字返回 False")]
    strat = {"hypotheses": [_hyp("H2", "checker.py::has_digit", "惯例",
                                 expected="无数字返回 False")]}
    recs = _convention_exempt(cases, strat)
    assert cases[0]["expected_basis"] == "惯例"
    assert cases[0]["basis_source"] == {"kind": "convention_exempt", "hyp": "H2",
                                         "from": "模型推断"}
    assert recs == [{"name": "test_digit", "from": "模型推断", "to": "惯例", "hyp": "H2"}]
    assert cases[0]["expected"] == "无数字返回 False" and cases[0]["code"].startswith("from checker")


def test_件2_需求明示假设不碰(monkeypatch):
    """保护条款：豁免只对 basis='惯例' 触发——需求明示/文档假设命中也不动
    （corpus-001 真缺陷路径不受影响）。"""
    _exempt_flags_on(monkeypatch)
    cases = [_case("test_len", "check_length", "模型推断")]
    strat = {"hypotheses": [_hyp("H1", "checker.py::check_length", "需求明示"),
                            _hyp("H3", "checker.py::check_length", "文档")]}
    before = copy.deepcopy(cases)
    assert _convention_exempt(cases, strat) == []
    assert cases == before


def test_件2_2gram不重叠不豁免(monkeypatch):
    """保护条款：靶点命中只说明测同一函数，expected 与假设 expected 零重叠 → 不豁免。"""
    _exempt_flags_on(monkeypatch)
    cases = [_case("test_digit", "has_digit", "模型推断", expected="用例名规范化为小写")]
    strat = {"hypotheses": [_hyp("H2", "checker.py::has_digit", "惯例",
                                 expected="无数字返回 False")]}
    before = copy.deepcopy(cases)
    assert _convention_exempt(cases, strat) == []
    assert cases == before


def test_件2_模板槽位跳过(monkeypatch):
    """模板槽位用例跳过（同 D8 口径：expected_basis 由渲染器语义负责）。"""
    _exempt_flags_on(monkeypatch)
    c = _case("test_digit", "has_digit", "模型推断", expected="无数字返回 False")
    c["template"], c["slots"] = "T2", {}
    strat = {"hypotheses": [_hyp("H2", "checker.py::has_digit", "惯例",
                                 expected="无数字返回 False")]}
    before = copy.deepcopy([c])
    assert _convention_exempt([c], strat) == []
    assert [c] == before


def test_件2_旗标关_cases一字不动(monkeypatch):
    """关态（两旗标任一关）→ 返回空清单，cases 深拷贝逐字相同（关态承诺 §7；拍板 A 后关态由显式 setattr 覆盖）。"""
    monkeypatch.setattr(_config, "CONVENTION_EXEMPT_ENABLED", False)
    monkeypatch.setattr(_config, "HYPOTHESIS_SHEET_ENABLED", False)
    for exempt_on, hyp_on in ((False, False), (False, True), (True, False)):
        monkeypatch.setattr(_config, "CONVENTION_EXEMPT_ENABLED", exempt_on)
        monkeypatch.setattr(_config, "HYPOTHESIS_SHEET_ENABLED", hyp_on)
        cases = [_case("test_digit", "has_digit", "模型推断", expected="无数字返回 False")]
        before = copy.deepcopy(cases)
        assert _convention_exempt(cases, {"hypotheses": _HYPS}) == []
        assert cases == before
        assert "basis_source" not in cases[0]


def test_件2_已惯例不重复盖章(monkeypatch):
    """已是惯例（含 D1 inherit 盖章）不重复改，保留原 basis_source 留痕。"""
    _exempt_flags_on(monkeypatch)
    cases = [{**_case("test_digit", "has_digit", "惯例", expected="无数字返回 False"),
              "basis_source": {"kind": "inherit", "hyp": "H2", "from": "需求明示",
                               "resolved_by": "single"}}]
    strat = {"hypotheses": [_hyp("H2", "checker.py::has_digit", "惯例",
                                 expected="无数字返回 False")]}
    assert _convention_exempt(cases, strat) == []
    assert cases[0]["basis_source"]["kind"] == "inherit"


def test_件2_下游回放_改标用例lane_dispute_真据用例lane_defect(tmp_path, monkeypatch):
    """下游零改动复用（F5）：件②改标 basis='惯例' → is_unfounded 命中 UNFOUNDED_BASIS
    → load_defects lane='dispute'，不进缺陷清单；需求可溯的真据用例仍 lane='defect'
    （豁免不埋真缺陷的对照）。"""
    from test_agent.skills.defect_handoff import load_defects
    from test_agent.store import db as _db
    _exempt_flags_on(monkeypatch)
    # 生成侧：两条用例，一条被惯例假设豁免改标，一条需求明示（惯例假设不碰）
    cases = [_case("test_digit", "has_digit", "模型推断", expected="无数字返回 False"),
             _case("test_coupon_金额必填", "create_coupon", "需求明示",
                   expected="金额必填，返回 coupon_id")]
    strat = {"hypotheses": [_hyp("H2", "checker.py::has_digit", "惯例",
                                 expected="无数字返回 False")]}
    assert _convention_exempt(cases, strat)[0]["name"] == "test_digit"
    assert cases[0]["expected_basis"] == "惯例"          # 件②改标
    assert cases[1]["expected_basis"] == "需求明示"        # 惯例假设不碰真据用例
    # 落库回放：改标后 expected_basis 插库 → load_defects 分账
    monkeypatch.setattr(_config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(_config, "DB_PATH", tmp_path / "t.db")
    _db.init_db(tmp_path / "t.db")
    c = _db.get_conn(tmp_path / "t.db")
    uid = c.execute("INSERT INTO users(username, password_hash) VALUES ('u','x')").lastrowid
    pid = c.execute("INSERT INTO projects(user_id, repo_url, name) VALUES (?,'r','n')",
                    (uid,)).lastrowid
    tid = c.execute("INSERT INTO test_tasks(project_id, user_id, coverage_target, status, "
                    "confirmed, requirement_text) VALUES (?,?,0.7,'running',1,?)",
                    (pid, uid, "测试 coupon 创建：金额必填、折扣合法")).lastrowid
    sid = c.execute("INSERT INTO test_scripts(task_id, filename, framework, content, content_hash) "
                    "VALUES (?, 't.py', 'pytest', 'x', 'h1')", (tid,)).lastrowid
    for cs in cases:
        c.execute("INSERT INTO test_cases(script_id, name, source, enabled, expected_basis, "
                  "expected, content) VALUES (?, ?, 'ai', 1, ?, ?, 'def t(): pass')",
                  (sid, cs["name"], cs["expected_basis"], cs["expected"]))
        c.execute("INSERT INTO test_case_results(task_id, round_no, level, nodeid, name, "
                  "status, origin, message) VALUES (?, 1, 'L1', ?, ?, 'failed', 'generated', 'assert')",
                  (tid, f"t.py::{cs['name']}", cs["name"]))
    c.commit()
    defects = {d["name"]: d for d in load_defects(c, tid)}
    assert defects["test_digit"]["lane"] == "dispute"          # 件②改标 → 争议区，不进缺陷清单
    assert defects["test_coupon_金额必填"]["lane"] == "defect"   # 真据对照：需求可溯 → 仍是缺陷


def test_D1_端点靶点按路径加方法匹配():
    """含端点路径的靶点只按路径(+方法)匹配：路由函数 setupRouter 每个用例都调，不是判别信息。"""
    tok = hypothesis_target_tokens("main.go::setupRouter DELETE /books/:id 处理器")
    assert tok == {"file": "main.go", "func": None, "path": "/books/:id", "method": "DELETE"}
    assert hypothesis_target_tokens("checker.py::check_length")["func"] == "check_length"
    assert hypothesis_target_tokens("src/calc.js::clamp")["path"] is None   # 文件名里的 / 不是端点
    h = _hyp("H1", "main.go::setupRouter DELETE /books/:id 处理器", "需求明示", expected="两次均返回 200")
    go = lambda body: {"name": "test_go", "code": body, "expected": "两次均返回 200"}  # noqa: E731
    delete_case = go('r := setupRouter()\nreq := httptest.NewRequest(http.MethodDelete, "/books/"+id, nil)')
    post_case = go('r := setupRouter()\nreq := httptest.NewRequest(http.MethodPost, "/books", strings.NewReader(`{}`))')
    shelf_case = go('req := httptest.NewRequest(http.MethodDelete, "/bookshelf/1", nil)')
    py_get = go('resp = client.get("/books")')
    assert case_hits_hypothesis(delete_case, h) is True
    assert case_hits_hypothesis(post_case, h) is False       # 同路径不同方法 → 不命中
    assert case_hits_hypothesis(shelf_case, h) is False      # /books 不吃 /bookshelf
    assert case_hits_hypothesis(py_get, _hyp("H2", "GET /books", "惯例", expected="返回空数组")) is True
    assert case_hits_hypothesis(py_get, h) is False          # 路径匹配但方法不是 DELETE


def test_D1_用例名含靶点函数名或假设id也命中():
    """API 项目的处理器名不出现在 HTTP 测试代码里，只在生成器按靶点命名的用例名里（35 格实况）；
    token 边界允许下划线作分隔（test_create_coupon_… 吃 create_coupon），但纯字母数字相邻不吃（add 不吃 address）。"""
    h = _hyp("H1", "app.py::create_coupon", "需求明示", expected="返回 201，响应体含 id")
    c = {"name": "test_create_coupon_合法输入_等价类划分", "code": 'def test_create_coupon_合法输入_等价类划分(client):\n    resp = client.post("/coupons", json={"code": "SAVE10"})\n    assert resp.status_code == 201\n',
          "expected": "返回 201，响应体含 id", "expected_basis": "模型推断"}
    assert case_hits_hypothesis(c, h) is True
    by_id = {"name": "test_H7_边界", "code": "def test_H7_边界():\n    pass\n", "expected": "任意"}
    assert case_hits_hypothesis(by_id, {"id": "H7", "target": "app.py::create_order", "basis": "文档"}) is True
    assert case_hits_hypothesis(by_id, {"id": "H8", "target": "app.py::create_order", "basis": "文档"}) is False
    # 纯字母数字边界：add 不吃 address
    add = {"name": "test_x", "code": "const y = address(1)\n", "expected": "返回 3"}
    assert case_hits_hypothesis(add, _hyp("H1", "src/calc.js::add", "文档", expected="返回 3")) is False


def test_D1_同靶点多假设_按expected重叠消歧():
    """同一端点三条依据不同的假设：expected 与哪条重叠就继承哪条；零重叠 → 保守取惯例（推断案不动）。"""
    hs = [_hyp("H1", "main.go::setupRouter DELETE /books/:id", "需求明示", expected="两次均返回 200（删除幂等）"),
          _hyp("H2", "main.go::setupRouter DELETE /books/:id", "惯例", expected="返回 404 而非 200"),
          _hyp("H3", "main.go::setupRouter DELETE /books/:id", "文档", expected="返回 400 且 body 含 error 字段")]
    base = {"code": 'req := httptest.NewRequest(http.MethodDelete, "/books/"+id, nil)', "input": "两次删除同一 id"}
    a = {**base, "name": "test_a", "expected": "两次均返回 200", "expected_basis": "模型推断"}
    b = {**base, "name": "test_b", "expected": "不存在的 id 返回 404", "expected_basis": "模型推断"}
    c = {**base, "name": "test_c", "expected": "非法 JSON 体返回 400 且 body 含 error 字段", "expected_basis": "源码推导"}
    d = {**base, "name": "test_d", "expected": "记录响应时间", "expected_basis": "模型推断"}
    recs = inherit_basis([a, b, c, d], hs)
    assert a["expected_basis"] == "需求明示" and a["basis_source"]["resolved_by"] == "overlap"
    assert a["basis_source"]["hyp"] == "H1"
    assert b["expected_basis"] == "模型推断" and "basis_source" not in b   # 选中惯例：只降不升，推断案不动、不留痕
    assert c["expected_basis"] == "文档" and c["basis_source"]["hyp"] == "H3"
    assert d["expected_basis"] == "模型推断" and "basis_source" not in d   # 零重叠：保守惯例 → 推断案不动
    assert [r["name"] for r in recs] == ["test_a", "test_c"]


def test_D1_重叠门_同函数不同预期不继承():
    """靶点命中只说明测的是同一函数；check_length(None) 的预期假设单并未表态（零重叠）→ 不继承，进 skipped。"""
    h = _hyp("H1", "checker.py::check_length", "需求明示", expected="长度 8、9、63、64 返回 True")
    c = {"name": "test_none", "code": "from checker import check_length\n\n\ndef test_none():\n    assert check_length(None) is False\n",
          "expected": "None 输入抛出 TypeError", "expected_basis": "源码推导"}
    skipped: list = []
    assert inherit_basis([c], [h], skipped=skipped) == []
    assert c["expected_basis"] == "源码推导" and "basis_source" not in c
    assert skipped == [{"name": "test_none", "from": "源码推导", "would": "需求明示", "hyps": ["H1"], "resolved_by": "single"}]
    assert inherit_basis([c], [h], overlap_gate=False) != []   # 门可关（回放对照用）


def test_D1_模板槽位用例跳过与不可继承依据过滤():
    """模板槽位用例不处理（同 D8）；basis 不在 需求明示/文档/惯例 三值里的假设不参与。"""
    tpl = {"name": "test_t", "template": "T2", "slots": {}, "code": "def test_t():\n    assert check_length('Abcdef12')\n",
           "expected": "长度 8、9、63、64 返回 True", "expected_basis": "常识"}
    cases = [tpl, _case("test_len", "check_length", "常识")]
    recs = inherit_basis(cases, _HYPS + [_hyp("H9", "checker.py::check_length", "源码推导")])
    assert tpl["expected_basis"] == "常识" and "basis_source" not in tpl
    assert cases[1]["expected_basis"] == "需求明示" and [r["name"] for r in recs] == ["test_len"]
    assert inherit_basis(cases, [{"id": "H1", "target": "", "basis": "需求明示"}]) == []   # 空靶点


def test_D1_flag环境覆盖语义(monkeypatch):
    """_flag() env 语义：MTA_BASIS_INHERIT=1→True、off→False（模块默认 2026-12-02 拍板 A 起 True，env 永远可覆盖）。"""
    monkeypatch.setenv("MTA_BASIS_INHERIT", "1")
    assert _config._flag("MTA_BASIS_INHERIT", True) is True
    monkeypatch.setenv("MTA_BASIS_INHERIT", "off")
    assert _config._flag("MTA_BASIS_INHERIT", True) is False


def test_D1_老库自动补列basis_source(tmp_path):
    """老库缺 basis_source 列：init_db 迁移后存在（走 _MIGRATIONS，不手写 ALTER）；新库由 schema 直接建出。"""
    import sqlite3
    from test_agent.store import db as store_db
    p = tmp_path / "old.db"
    old = sqlite3.connect(p)
    old.execute("CREATE TABLE test_cases (id INTEGER PRIMARY KEY AUTOINCREMENT, script_id INTEGER NOT NULL,"
                " source TEXT NOT NULL, name TEXT NOT NULL, content TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,"
                " created_at TEXT NOT NULL DEFAULT (datetime('now')))")
    old.commit()
    old.close()
    store_db.init_db(p)
    conn = store_db.get_conn(p)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(test_cases)")}
        assert {"expected_basis", "basis_source"} <= cols
    finally:
        conn.close()
    fresh = tmp_path / "new.db"
    store_db.init_db(fresh)
    conn = store_db.get_conn(fresh)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(test_cases)")}
        assert "basis_source" in cols
    finally:
        conn.close()
