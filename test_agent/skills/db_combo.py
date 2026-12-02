# -*- coding: utf-8 -*-
"""db_combo：契约+db_assert 组合断言（总包 v3·A1，2026-12-02；旗标 MTA_DB_COMBO 默认关）。

必测清单卡 §三包A·A1：写操作用例自动带"请求后查库"断言（SELECT COUNT），契约断
状态码、db 断落库/不落库——解锁 B-B9（非法参数→4xx 不落库）与 B-W8 部分。

v1 诚实边界（本模块探测面）：
- 只服务 sqlite 家族（服务端库走既有 db_assert skill sidecar 路径，v1 不自动注入）；
- 表名/DB 文件路径全部**源码静态提取**，任一步失败 → 该端点不注入（fail-open，
  宁缺勿滥——组合断言是硬断言，表名猜错=误报，与用户口径背道而驰）；
- 提取两级路径：connect(字面量) / connect(变量)→变量赋值；表名 CREATE TABLE 正则。
"""
import re
from pathlib import Path

_CONNECT_LIT_RE = re.compile(r"sqlite3?\.connect\(\s*[\"']([^\"']+\.(?:db|sqlite3?))[\"']")
_CONNECT_VAR_RE = re.compile(r"sqlite3?\.connect\(\s*([A-Za-z_]\w*)\s*[,)]")
_ASSIGN_RE = r"{var}\s*=\s*[\"']([^\"']+\.(?:db|sqlite3?))[\"']"
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?(\w+)[\"'`\]]?",
    re.I)
_SRC_EXTS = (".py", ".sql", ".js", ".ts")
_SKIP = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__",
         "coverage", "vendor"}


def probe(ws: Path) -> dict:
    """静态探测（纯函数，fail-open）：{"db_file": str|None, "tables": set[str]}。"""
    ws = Path(ws)
    tables: set[str] = set()
    db_file: str | None = None
    var_hits: list[str] = []
    seen = 0
    for p in sorted(ws.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in _SRC_EXTS:
            continue
        rel_parts = p.relative_to(ws).parts
        if any(part in _SKIP for part in rel_parts[:-1]):
            continue
        seen += 1
        if seen > 400:
            break
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")[:60000]
        except OSError:
            continue
        tables.update(m.group(1).lower() for m in _CREATE_TABLE_RE.finditer(text))
        if db_file is None:
            m = _CONNECT_LIT_RE.search(text)
            if m:
                db_file = m.group(1)
            else:
                var_hits.extend(m.group(1) for m in _CONNECT_VAR_RE.finditer(text))
    if db_file is None and var_hits:
        all_text = text_glob(ws, _SRC_EXTS)
        for var in dict.fromkeys(var_hits):     # 去重保序
            m = re.search(_ASSIGN_RE.format(var=var), all_text, re.I)
            if m:
                db_file = m.group(1)
                break
    return {"db_file": db_file, "tables": tables}


def text_glob(ws: Path, exts: tuple[str, ...]) -> str:
    """工作区全部源码拼接（变量赋值二次查找用；量小项目专用，文件数×60k 截断）。"""
    parts: list[str] = []
    n = 0
    for p in sorted(ws.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in exts:
            continue
        rel_parts = p.relative_to(ws).parts
        if any(part in _SKIP for part in rel_parts[:-1]):
            continue
        n += 1
        if n > 400:
            break
        try:
            parts.append(p.read_text(encoding="utf-8", errors="ignore")[:60000])
        except OSError:
            continue
    return "\n".join(parts)


def table_for(path: str, tables: set[str]) -> str | None:
    """端点路径 → 表名（资源词匹配；匹配不上返回 None=不注入）。

    /orders → "orders"：表名与尾段全等（复数约定）或等于去 s 单词。"""
    seg = [s for s in (path or "").split("/") if s and "{" not in s]
    if not seg or not tables:
        return None
    tail = seg[-1].lower()
    stem = tail[:-1] if tail.endswith("s") and len(tail) > 3 else tail
    for t in tables:
        if t in (tail, stem):
            return t
    return None


def combo_expect_lines(table: str, kind: str, py_ident: str) -> str:
    """组合断言行渲染。kind ∈ pre（请求前记数）/ happy（落库 +1）/ negative（不落库 =0）。"""
    fn = f"_db_count_{py_ident}"
    if kind == "pre":
        return f"    _c0 = {fn}()\n"
    if kind == "happy":
        return (f"    assert {fn}() == _c0 + 1"
                f"   # db 组合断言[落库]\n")
    if kind == "negative":
        return (f"    assert {fn}() == _c0"
                f"   # db 组合断言[不落库]\n")
    return ""


def helper_lines(db_file: str, tables: list[str], idents: list[str]) -> list[str]:
    """模块头 helper：连接 + 每表 count 函数（表名与 ident 一一对应）。"""
    out = ["import sqlite3 as _sqlite3_combo",
           f"_DB_COMBO_CONN = _sqlite3_combo.connect({db_file!r}, timeout=5)", ""]
    for table, ident in zip(tables, idents):
        out += [f"def _db_count_{ident}() -> int:",
                f"    return _DB_COMBO_CONN.execute("
                f"\"SELECT COUNT(*) FROM {table}\").fetchone()[0]", ""]
    return out
