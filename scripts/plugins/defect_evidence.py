"""目录条目 tool.defect.evidence 的本地脚本（阶段 3·件③ 交付打底，2026-12-01 设计方案 §4.3#5）。

确定性失败证据检索：test_agent/skills/defect_analysis.collect_failure_evidence 的 CLI
包装（纯 SQL 零 LLM）。生产库只读打开（file:...?mode=ro URI），不写任何文件、不触网。
输出协议与插件运行时同源：stdout 末行单行 JSON {"status","metrics","summary","code"}；
demo 子命令零 DB 输出固定契约样例（verify_entry 三类 fixture：happy/missing/empty——
金丝雀不得依赖生产库状态）。

安全（设计方案-阶段3 §4.3 主机执行面）：模型只能填参数槽（subcommand/task_id），
task_id 仅接受纯数字；argv 固定模板由平台侧组装（capabilities._tool_b_argv）。
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _emit(payload: dict, exit_code: int = 0) -> None:
    # 协议键：summary 供人读，message/code 供 plugin_runtime._parse_output 归一
    payload.setdefault("message", payload.get("summary", ""))
    print(json.dumps(payload, ensure_ascii=False))
    sys.exit(exit_code)


def _demo(kind: str) -> None:
    """固定契约样例（零 DB）：happy=有失败证据 / missing=任务不存在（known_bad）/
    empty=零失败（edge_empty）。输出确定性，供 verify_entry 三类 fixture 对账。"""
    if kind == "happy":
        _emit({"status": "ok", "metrics": {"failed": 2},
               "summary": "demo: 2 failed cases (happy_path)"})
    if kind == "missing":
        _emit({"status": "error", "code": "E_NO_TASK",
               "summary": "demo: task not found (known_bad)"}, exit_code=2)
    if kind == "empty":
        _emit({"status": "ok", "metrics": {"failed": 0},
               "summary": "demo: zero failures (edge_empty)"})
    _emit({"status": "error", "code": "E_DEMO_KIND",
           "summary": f"unknown demo kind: {kind}"}, exit_code=2)


def _evidence(task_id: int) -> None:
    from test_agent import config
    from test_agent.skills.defect_analysis import collect_failure_evidence
    uri = "file:" + quote(config.DB_PATH.as_posix()) + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        try:
            hit = conn.execute("SELECT id FROM test_tasks WHERE id=?",
                               (task_id,)).fetchone()
            if hit is None:
                _emit({"status": "error", "code": "E_NO_TASK",
                       "summary": f"task {task_id} 不存在"}, exit_code=2)
            ev = collect_failure_evidence(conn, task_id)
        finally:
            conn.close()
    except sqlite3.Error as e:
        _emit({"status": "error", "code": "E_DB",
               "summary": f"db 只读打开失败: {e}"}, exit_code=2)
    n = len(ev.get("failed") or [])
    _emit({"status": "ok", "metrics": {"failed": n},
           "summary": f"失败证据 {n} 条（任务 {task_id}，kind={ev.get('failure_kind') or '-'}）",
           "evidence": ev})


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="失败证据检索（生产库只读，零 LLM）")
    ap.add_argument("subcommand", choices=["evidence", "demo"])
    ap.add_argument("kind", nargs="?", default=None)          # demo 用
    ap.add_argument("--task_id", "--task-id", dest="task_id", default=None)
    a = ap.parse_args(argv)
    if a.subcommand == "demo":
        _demo(a.kind or "happy")
        return
    if not a.task_id or not str(a.task_id).isdigit():
        _emit({"status": "error", "code": "E_BAD_TASK_ID",
               "summary": "--task_id 必须是纯数字"}, exit_code=2)
    _evidence(int(a.task_id))


if __name__ == "__main__":
    main()
