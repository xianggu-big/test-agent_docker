"""L2 的 JS/TS 起服务分支单测（2026-12-04 接线；_start_service_js 此前有定义无调用点）。

镜像选型 / 端口探测 / TS 编译入口 / 执行器依赖自检。容器交互全用假 runner 记录命令，
不依赖 Docker；真机证据见验收批（js-api-book 等格的 test_levels L2 行）。
"""
import json
from pathlib import Path
from types import SimpleNamespace

from test_agent import config
from test_agent.graph import l2


class _FakeRunner:
    """记录 exec_in 命令；按前缀返回预设退出码（缺省 0）。"""

    def __init__(self, exit_for=None):
        self.calls: list = []
        self.exit_for = {tuple(k): v for k, v in (exit_for or {}).items()}

    def exec_in(self, container, cmd, timeout_s=None):
        self.calls.append(list(cmd))
        code = 0
        for prefix, c in self.exit_for.items():
            if tuple(cmd[:len(prefix)]) == prefix and c == 1:
                code = 1
        return SimpleNamespace(exit_code=code, stdout="", stderr="")


def _js(cmd):
    return " ".join(cmd)


def test_image_for_each_language():
    assert l2._l2_image_for("javascript") == config.IMAGE_JS
    assert l2._l2_image_for("typescript") == config.IMAGE_JS
    assert l2._l2_image_for("python") == config.IMAGE_PY
    assert l2._l2_image_for("go") == config.IMAGE_GO
    assert l2._l2_image_for("java") == config.IMAGE_JAVA
    assert l2._l2_image_for("php") == config.IMAGE_PHP


def test_detect_js_port_literal_constant_and_missing(tmp_path):
    (tmp_path / "server.js").write_text('server.listen(8080, "127.0.0.1");', encoding="utf-8")
    assert l2._detect_js_port(tmp_path, "server.js") == 8080
    (tmp_path / "server.js").write_text(
        'const PORT = process.env.PORT || 3000;\napp.listen(PORT);', encoding="utf-8")
    assert l2._detect_js_port(tmp_path, "server.js") == 3000
    (tmp_path / "server.js").write_text("app.listen(app.get('port'));", encoding="utf-8")
    assert l2._detect_js_port(tmp_path, "server.js") is None


def test_detect_js_port_reads_ts_source_when_entry_only_exists_in_container(tmp_path):
    # TS：入口 dist/server.js 只在容器里有，宿主侧靠扫 .ts 源拿端口
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "server.ts").write_text("server.listen(9090);", encoding="utf-8")
    assert l2._detect_js_port(tmp_path, "dist/server.js") == 9090


def test_detect_js_entry_prefers_package_main(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"main": "server.js"}), encoding="utf-8")
    (tmp_path / "server.js").write_text("server.listen(3000);", encoding="utf-8")
    assert l2._detect_js_entry(tmp_path) == "server.js"
    # main 含穿越/元字符：拒绝，退回惯例文件名（P2-6 同款 fail-closed）
    (tmp_path / "package.json").write_text(json.dumps({"main": "../evil.js"}), encoding="utf-8")
    assert l2._detect_js_entry(tmp_path) == "server.js"


DEMO = Path(__file__).resolve().parents[1] / "data" / "demo"


def test_real_targets_port_follows_source_and_ts_entry_needs_compile():
    if not (DEMO / "ts-api-book").is_dir() or not (DEMO / "js-api-book").is_dir():
        import pytest
        pytest.skip("接口靶场缺失：data/demo/{ts,js}-api-book")
    assert l2._detect_js_port(DEMO / "js-api-book", "app.js") == 8080
    assert l2._detect_js_entry(DEMO / "ts-api-book") is None      # TS 入口宿主侧不存在→走 _compile_ts
    assert l2._detect_js_port(DEMO / "ts-api-book", "dist/server.js") == 8081


def test_compile_ts_returns_existing_dist_entry(tmp_path):
    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    (tmp_path / "package.json").write_text(json.dumps({"main": "dist/server.js"}), encoding="utf-8")
    runner = _FakeRunner({("test", "-f", "/work/dist/server.js"): 0,
                          ("test", "-f", "/work/dist/app.js"): 1})
    assert l2._compile_ts(runner, "c", tmp_path) == "dist/server.js"
    assert any("npx tsc -p tsconfig.json --outDir dist" in _js(c) for c in runner.calls)


def test_compile_ts_no_tsconfig_or_no_output_is_honest_none(tmp_path):
    runner = _FakeRunner()
    assert l2._compile_ts(runner, "c", tmp_path) is None and runner.calls == []
    (tmp_path / "tsconfig.json").write_text("{}", encoding="utf-8")
    runner = _FakeRunner({("test", "-f",): 1})
    assert l2._compile_ts(runner, "c", tmp_path) is None


def test_ensure_js_test_deps_probe_ok_installs_nothing():
    runner = _FakeRunner()
    assert l2._ensure_js_test_deps(runner, "c") == (True, "已烘焙")
    assert len(runner.calls) == 1


def test_ensure_js_test_deps_falls_back_to_break_system_packages():
    runner = _FakeRunner({("python3", "-c", "import pytest, requests, jsonschema"): 1})
    assert l2._ensure_js_test_deps(runner, "c") == (True, "provision 补装")
    pip = runner.calls[-1]
    assert "pip3" in pip and "--break-system-packages" in pip
    assert {"requests", "jsonschema", "pytest"} <= set(pip)


def test_ensure_js_test_deps_install_failure_is_reported():
    runner = _FakeRunner({("python3", "-c", "import pytest, requests, jsonschema"): 1,
                          ("pip3", "install"): 1})
    ok, note = l2._ensure_js_test_deps(runner, "c")
    assert ok is False and note
