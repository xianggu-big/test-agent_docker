"""L2 起服务分支的零 API 容器自检（2026-12-04）。

用平台自己的 runner + graph.l2 辅助函数，在真实镜像里把 demo 服务起起来并用
requests 打一枪——不带 LLM、不入库、跑完删容器。目的：在花 API 跑真格之前，
先确认「起服务」这一环本身是通的（JS 分支首次接线；Java/PHP 分支此前零真机执行）。

用法：python svc_smoke.py <js|php|java> <靶场目录> <容器名>
"""
import sys
import time
from pathlib import Path

from test_agent import config
from test_agent.graph import l2
from test_agent.sandbox.runner import SandboxRunner

_IMAGE = {"js": config.IMAGE_JS, "php": config.IMAGE_PHP, "java": config.IMAGE_JAVA}


def _start(lang: str, runner, container, ws: Path):
    port = int(config.L2_SERVICE_PORT)
    if lang == "js":
        entry = l2._detect_js_entry(ws)
        if entry is None and (ws / "tsconfig.json").is_file():
            entry = l2._compile_ts(runner, container, ws)
        print("entry:", entry)
        if not entry:
            return None, "未找到入口"
        port = l2._detect_js_port(ws, entry) or port
        print("port:", port)
        ok, why = l2._start_service_js(runner, container, entry, port)
        return (port if ok else None), why
    if lang == "php":
        ok, why = l2._start_service_php(runner, container, port)
        return (port if ok else None), why
    main_cls = l2._detect_java_main(ws)
    print("main:", main_cls)
    if not main_cls:
        return None, "未找到主类"
    ok, why = l2._start_service_java(runner, container, main_cls, port)
    return (port if ok else None), why


def main(lang: str, target: str, name: str) -> int:
    ws = Path(target)
    runner = SandboxRunner()
    try:
        container = runner.ensure_container(_IMAGE[lang], name, fresh=True)
        runner.copy_dir_into(container, ws)
        t0 = time.time()
        port, why = _start(lang, runner, container, ws)
        print(f"start: {'ok' if port else 'FAIL'} ({time.time() - t0:.1f}s) {why}")
        if not port:
            tail = runner.exec_in(container, ["sh", "-c",
                                  f"tail -n 25 {l2.APP_LOG_CONTAINER_PATH}"], timeout_s=15)
            print("app log tail:", (tail.stdout or tail.stderr)[-1200:])
            return 3
        code = (
            "import requests\n"
            f"base = 'http://127.0.0.1:{port}'\n"
            "for m, p in [('GET', '/ping'), ('GET', '/books'), ('POST', '/books'), "
            "('GET', '/books/1'), ('GET', '/nope')]:\n"
            "    try:\n"
            "        r = requests.request(m, base + p, json={'title': 'x'} if m == 'POST' else None, timeout=5)\n"
            "        print(m, p, r.status_code, r.text[:60])\n"
            "    except Exception as e:\n"
            "        print(m, p, 'ERR', type(e).__name__, e)\n"
        )
        r = runner.exec_in(container, ["python3", "-c", code], timeout_s=30)
        print(r.stdout)
        if r.stderr:
            print("stderr:", r.stderr[-300:])
        return 0 if r.exit_code == 0 else 4
    finally:
        try:
            runner.cleanup(name)
            print("container removed:", name)
        except Exception as e:      # noqa: BLE001 —— 自检脚本，清理失败如实打印
            print("cleanup:", type(e).__name__, e)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
