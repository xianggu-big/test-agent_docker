# -*- coding: utf-8 -*-
"""0'' 堵点修复锁（2026-11-29 续跑卡任务 A：收集闸两处行级修复）。

实锤（data/reports/agentloop_scale/p0p2_judgment.json + server_p0p2_v3.log
+ 库 agent_messages task 2840）：
① 顺延收集闸跑在 install_deps **之前** → 容器缺 fastapi，pytest --collect-only
   必挂 → test_imported.py 与 test_gen_r1.py 全废案 → 注入用例永不执行（I3 堵点）。
② 废案取证三缺口：log 只打 stderr（server_p0p2_v3.log 28 行起"废案 ...: "恒空）；
   原因取 stderr or stdout（stderr 空白串真值盖掉 stdout）；[-160:] 截断把根因
   ModuleNotFoundError 切掉、完整输出无处落档。
修法：A-1=闸移 install_deps 之后；A-2=stdout+stderr 合并禁空+完整输出落档
COLLECT_GATE_FAIL_DIR。
"""
import inspect
from pathlib import Path

import pytest

from test_agent import config
from test_agent.skills.gen_tests import collect_gate_files


@pytest.fixture()
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    from test_agent.store.db import get_conn, init_db
    init_db()
    conn = get_conn()
    conn.execute("INSERT INTO users(username,password_hash) VALUES('u','x')")
    conn.commit()
    yield conn
    conn.close()


class _R:
    def __init__(self, exit_code, stdout="", stderr=""):
        self.exit_code, self.stdout, self.stderr = exit_code, stdout, stderr


def _mk_task(conn) -> int:
    pid = conn.execute("INSERT INTO projects(user_id,repo_url,name) VALUES(1,'r','n')").lastrowid
    tid = conn.execute("INSERT INTO test_tasks(project_id,user_id) VALUES(?,1)",
                       (pid,)).lastrowid
    conn.commit()
    return tid


def _seed_script(conn, tid, filename):
    sid = conn.execute(
        "INSERT INTO test_scripts(task_id,framework,version,filename,content,content_hash)"
        " VALUES(?,1,1,?,'c','h')", (tid, filename)).lastrowid
    conn.execute("INSERT INTO test_cases(script_id,source,name,content)"
                 " VALUES(?,'ai','x','code')", (sid,))
    conn.commit()
    return sid


class _StdoutFailRunner:
    """收集闸失败形态（0'' 实锤）：pytest 收集错误在 stdout，stderr 只有空白。"""

    def exec_in(self, container, cmd, workdir="/work", timeout_s=30):
        joined = " ".join(cmd)
        if cmd[0] == "sh" and "rm -f" in joined:
            return _R(0)
        if cmd[0] == "pytest":
            return _R(1, stdout="ERROR test_gen_r1.py\n"
                                "ModuleNotFoundError: No module named 'fastapi'",
                      stderr="\n")
        return _R(0)


# ---------- A-1：顺序锁（闸必须在 install_deps 之后） ----------

def test_顺延收集闸在install_deps之后():
    from test_agent.graph import nodes
    src = inspect.getsource(nodes.make_nodes)
    prov = src[src.index("    def provision("):src.index("    def generate(")]
    gate = prov.find("collect_gate_files(runner, container")
    inst = prov.find('registry.invoke(tid, skills["install_deps"]')
    assert gate != -1 and inst != -1, "provision 内必须能找到闸调用与 install_deps 调用"
    assert gate > inst, \
        "0'' 实锤：顺延收集闸必须跑在 install_deps 之后（容器缺依赖时 --collect-only 必挂）"


# ---------- A-2：废案取证（合并禁空 + 完整落档） ----------

def test_废案原因_stdout根因不丢且完整落档(tmp_db, tmp_path, monkeypatch):
    (tmp_path / "test_gen_r1.py").write_text("def test_x():\n    assert False\n",
                                             encoding="utf-8")
    tid = _mk_task(tmp_db)
    _seed_script(tmp_db, tid, "test_gen_r1.py")
    monkeypatch.setattr(config, "COLLECT_GATE_FAIL_DIR", tmp_path / "gatefail")
    dropped, reasons = collect_gate_files(_StdoutFailRunner(), object(), tmp_db,
                                          tid, tmp_path)
    assert dropped == ["test_gen_r1.py"]
    reason = reasons["test_gen_r1.py"]
    assert reason, "废案原因禁空（0''：log 只打 stderr 恒空=取证缺口）"
    assert "ModuleNotFoundError" in reason, \
        "根因必须可见（0''：[-160:] 截断把 ModuleNotFoundError 切掉）"
    # 完整输出落档（不截断，stdout+stderr 都在）
    arch = list(Path(config.COLLECT_GATE_FAIL_DIR).glob(f"t{tid}_*test_gen_r1*"))
    assert arch, "废案完整输出必须落 data/reports/collect_gate_fail/（留档取证）"
    body = arch[0].read_text(encoding="utf-8")
    assert "No module named 'fastapi'" in body and "--- stderr ---" in body
    # 废案语义不变：文件+DB 行都删
    assert not (tmp_path / "test_gen_r1.py").exists()
    n = tmp_db.execute("SELECT COUNT(*) AS n FROM test_scripts WHERE task_id=?",
                       (tid,)).fetchone()["n"]
    assert n == 0


def test_废案原因_全空时占位符禁空(tmp_db, tmp_path, monkeypatch):
    (tmp_path / "test_gen_r1.py").write_text("def test_x():\n    pass\n",
                                             encoding="utf-8")
    tid = _mk_task(tmp_db)
    _seed_script(tmp_db, tid, "test_gen_r1.py")
    monkeypatch.setattr(config, "COLLECT_GATE_FAIL_DIR", tmp_path / "gatefail")

    class _SilentFail(_StdoutFailRunner):
        def exec_in(self, container, cmd, workdir="/work", timeout_s=30):
            if cmd[0] == "pytest":
                return _R(1, stdout="", stderr="")
            return super().exec_in(container, cmd, workdir, timeout_s)

    dropped, reasons = collect_gate_files(_SilentFail(), object(), tmp_db,
                                          tid, tmp_path)
    assert dropped == ["test_gen_r1.py"]
    assert reasons["test_gen_r1.py"] == "（闸输出为空，exit=1）", \
        "全空输出必须记占位符（exit 码是唯一证据），不许空串"
