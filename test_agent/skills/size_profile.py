"""体量画像与预算分档（阶段 3·件④；MTA_BUDGET 默认关=主链路零引用，2026-12-01 设计方案 §5）。

零 LLM：纯 os.walk + 换行计数（§5.1「体量画像（零 LLM），进策略前算」）。
分档阈值=重设计提案 §6.2「范围内代码」列：S ≤2 千行 / M 2 千–2 万 / L 2 万–10 万 / XL >10 万。
预算按「路由范围内代码量」定，不按仓库总量——scope_paths 非空时只统计命中前缀的文件
（前缀语义与 gen_tests._collect_sources_detailed 同款：rel==sp 或 rel.startswith(sp+"/")）。
budget_for 从 config.AGENT_LOOP_BUDGET_TIERS 查表；S 档四值=现 AGENT_LOOP_* 常量
（关态与 S 档等价）；未知/缺档回落 S（宁可现值不炸主链路）。
"""
from __future__ import annotations

import os
from pathlib import Path

from .. import config

_CODE_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".php"}
_SKIP_DIRS = {".git", "__pycache__", "node_modules", "vendor", "venv", ".venv",
              "target", "dist", "build", ".idea", ".vscode"}


def profile(ws: Path | str, scope_paths: list[str] | None = None) -> dict:
    """体量画像（零 LLM，~60 行）。返回 {tier, files, lines, max_file_lines,
    max_file, test_files, scope}——行数=换行符计数（bytes 层，快；空文件=0 行）。"""
    root = Path(ws)
    sp_dirs = [s.replace("\\", "/").rstrip("/") for s in (scope_paths or [])]
    n_files = n_test = n_lines = 0
    max_lines = 0
    max_name = ""
    for r, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(names):
            p = Path(r) / name
            if p.suffix.lower() not in _CODE_EXTS:
                continue
            rel = p.relative_to(root).as_posix()
            if sp_dirs and not (rel in sp_dirs
                                or any(rel.startswith(sp + "/") for sp in sp_dirs)):
                continue
            try:
                n = p.read_bytes().count(b"\n")
            except OSError:
                continue      # 读不到=不计入（如实，不炸画像）
            n_files += 1
            low = name.lower()
            if low.startswith("test_") or low.endswith("_test.go") or low.startswith("test"):
                n_test += 1
            n_lines += n
            if n > max_lines:
                max_lines, max_name = n, rel
    tier = ("S" if n_lines <= 2000 else
            "M" if n_lines <= 20000 else
            "L" if n_lines <= 100000 else "XL")
    return {"tier": tier, "files": n_files, "lines": n_lines,
            "max_file_lines": max_lines, "max_file": max_name,
            "test_files": n_test, "scope": list(scope_paths or [])}


def budget_for(tier: str | None) -> dict:
    """查预算表（config.AGENT_LOOP_BUDGET_TIERS，env MTA_BUDGET_TABLE 可整体覆盖）。
    未知/None 档回落 S=现值（关态与 S 档等价的兜底半边）。"""
    table = getattr(config, "AGENT_LOOP_BUDGET_TIERS", {}) or {}
    row = table.get(str(tier or "S").upper()) or table.get("S") or {}
    return {"max_steps": int(row.get("max_steps") or 8),
            "max_tokens": int(row.get("max_tokens") or 30000),
            "max_seconds": int(row.get("max_seconds") or 600),
            "observe_cap": int(row.get("observe_cap") or 3)}
