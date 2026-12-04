"""interface_endpoints 的 source CHECK 枚举迁移单测（2026-12-04）。

同型事故第二次：新提取来源只加代码不加 CHECK → 落库 IntegrityError → L2 提取被
l2.extract 的 `json.loads(res.output or "{}")` 吞成"诚实降级 no_spec"。本测锁两件事：
①新库 DDL 直接接受四档源码路由来源；②老库（CHECK 只有 go_route）首启被重建后可插入。
"""
import sqlite3

from test_agent import config
from test_agent.store import db

_NEW_SOURCES = ("java_route", "js_route", "php_route", "py_route")


def _insert(conn, source: str) -> None:
    conn.execute("INSERT INTO test_tasks (project_id, user_id, requirement_text) "
                 "VALUES (1, 1, 'r')")
    tid = conn.execute("SELECT max(id) FROM test_tasks").fetchone()[0]
    conn.execute("INSERT INTO interface_endpoints (task_id, method, path, source) "
                 "VALUES (?, 'GET', '/x', ?)", (tid, source))


def _seed_old_db(path) -> None:
    """造一个 12 月前的老库：interface_endpoints 的 CHECK 只到 go_route/go_swag。"""
    db.init_db(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys=OFF")
    ddl = config.SCHEMA_PATH.read_text(encoding="utf-8")
    import re
    m = re.search(r"CREATE TABLE IF NOT EXISTS interface_endpoints\s*\(.*?\n\);", ddl, re.S)
    assert m, "schema 缺 interface_endpoints DDL"
    old = m.group(0).replace(
        "'java_route','js_route','php_route','py_route'", "").replace(
        "'go_route','go_swag',\n                                    )", "'go_route','go_swag')")
    if "js_route" in old:      # DDL 形态变了就退化到直接构造最小老表
        old = ("CREATE TABLE interface_endpoints (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "task_id INTEGER NOT NULL REFERENCES test_tasks(id) ON DELETE CASCADE, "
               "method TEXT NOT NULL, path TEXT NOT NULL, operation_id TEXT, params TEXT, "
               "request_schema TEXT, response_schema TEXT, created_at TEXT NOT NULL "
               "DEFAULT (datetime('now')), source TEXT NOT NULL DEFAULT 'spec' "
               "CHECK (source IN ('spec','ast','llm','go_route','go_swag')), "
               "UNIQUE (task_id, method, path))")
    conn.execute("DROP TABLE interface_endpoints")
    conn.execute(old)
    conn.commit()
    conn.close()


def test_fresh_schema_accepts_new_sources(tmp_path):
    p = tmp_path / "t.db"
    db.init_db(p)
    conn = sqlite3.connect(p)
    try:
        for src in _NEW_SOURCES:
            _insert(conn, src)
        conn.commit()
        n = conn.execute("SELECT count(*) FROM interface_endpoints").fetchone()[0]
    finally:
        conn.close()
    assert n == len(_NEW_SOURCES)


def test_old_db_is_rebuilt_and_accepts_new_sources(tmp_path):
    p = tmp_path / "old.db"
    _seed_old_db(p)
    conn = sqlite3.connect(p)
    try:
        with conn:
            _insert(conn, "js_route")      # 重建前必炸（同 3089 的 IntegrityError）
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("老库 CHECK 未拦住新来源——夹具失真，测不出迁移")
    finally:
        conn.close()
    db.init_db(p)                          # 首启迁移：判据缺 js_route → 12 步法重建
    conn = sqlite3.connect(p)
    try:
        _insert(conn, "js_route")
        conn.commit()
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='interface_endpoints'"
                           ).fetchone()[0]
        rows = conn.execute("SELECT source FROM interface_endpoints").fetchall()
    finally:
        conn.close()
    assert "js_route" in sql and "py_route" in sql
    assert [r[0] for r in rows] == ["js_route"]
