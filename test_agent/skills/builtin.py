"""内置测试 Skill：与 L4 沙箱联动，全部经 SkillRegistry 调用以留审计台账。

- install_deps：低风险，容器内装项目依赖（依赖清单随项目走、不进镜像：
  requirements.txt / pyproject.toml / setup.py 三类探测分流）
- run_tests：高风险，需人工确认后才能下发（fail-closed 确认门）
- gen_tests：调用 LLM 生成用例；未配置 API Key 时诚实降级（跳过生成）
"""
import json
import logging
import os
from pathlib import Path

from .. import config
from .registry import Skill

log = logging.getLogger(__name__)


def probe_deps_manifest(workspace: str | Path, primary_language: str | None = None) -> str | None:
    """探测被测项目的依赖清单类型（provision 探测、install_deps 分流安装）。

    返回 "requirements" | "pyproject" | "setup_py" | "package_json" | "composer_json"
    | "ts_loose" | None。
    requirements.txt 优先：显式清单最常见且安装最便宜；pyproject.toml / setup.py 项目走
    `pip install .`；package.json（JS/TS 执行链路 Tier2）走 npm ci/install --ignore-scripts；
    ts_loose（白包阶段1）=无任何清单但有 .ts 源——不装项目依赖，只补 ts-jest 工具链
    （全局 ts-jest transformer 实测不可用，本地 node_modules 才有完整依赖树）。
    全部缺返回 None（诚实跳过，不猜依赖）。

    PHP 例外（2026-11-15 卡 2，1150 wordpress 实锤）：phpunit 等 dev 依赖只能来自
    composer——php 项目同时有 package.json 与 composer.json 时（npm 只管前端工具链）
    composer.json 必须优先，否则 composer install 永不执行 → vendor 缺失 → phpunit
    缺失 → 0 收集熔断。"""
    ws = Path(workspace)
    if primary_language == "php" and (ws / "composer.json").exists():
        return "composer_json"
    for name, kind in (("requirements.txt", "requirements"),
                       ("pyproject.toml", "pyproject"),
                       ("setup.py", "setup_py"),
                       ("package.json", "package_json"),
                       ("composer.json", "composer_json")):
        if (ws / name).exists():
            return kind
    if _has_ts_source(ws):
        return "ts_loose"
    return None


def _has_ts_source(ws: Path, max_depth: int = 3) -> bool:
    """散装 TS 判定：深度≤3 扫描 .ts 源（排除 node_modules 等噪声目录）。
    与容器内 find -maxdepth 3 -name '*.ts' 同口径（_ts_tooling_needed 用）。"""
    import os
    root_depth = len(ws.parts)
    for dirpath, dirnames, filenames in os.walk(ws):
        if len(Path(dirpath).parts) - root_depth >= max_depth:
            dirnames[:] = []
        dirnames[:] = [d for d in dirnames if d not in config.SKIP_DIRS]
        if any(f.endswith(".ts") for f in filenames):
            return True
    return False


def _ts_tooling_needed(runner, container) -> bool:
    """TS 工具补装判定（白包阶段1）：项目有 .ts 源且本地 node_modules 缺 ts-jest。

    触发即由 install_deps 以 npm install --no-save 补装 ts-jest/typescript/@types
    （--no-save 不改被测项目 package.json——零侵入，依赖只在容器内生效）。
    带清单与散装（无 package.json）两形态都走此判定：全局 ts-jest transformer 实测
    不可用（2026-11-07 容器探针：npm 全局布局把 jest 依赖嵌套在 jest 包内，
    ts-jest require('jest-util') 经 NODE_PATH 顶层解析不到 → Cannot find module），
    本地 node_modules 才有完整依赖树；npm install --no-save 在无 package.json
    目录实测 exit 0 可用（依赖只在容器内生效，零侵入）。"""
    has_ts = runner.exec_in(container, ["sh", "-c",
                                        "find /work -maxdepth 3 -name '*.ts' "
                                        "-not -path '*/node_modules/*' -print -quit"],
                           timeout_s=30)
    if not (has_ts.ok and has_ts.stdout.strip()):
        return False
    # ts-jest 与 @types/node 都要在本地——镜像全局只装 ts-jest/jest/typescript/@types/jest，
    # 不含 @types/node：用例 import 'http'/'stream' 时 tsc 报 TS2307（2026-12-04 ts-api-book
    # 首格实锤：全局 ts-jest 存在→本判定跳过补装→L1 三轮全挂在 Cannot find module 'http'）。
    probe = runner.exec_in(container, ["sh", "-c",
                                       "test -d /work/node_modules/ts-jest "
                                       "&& test -d /work/node_modules/@types/node"],
                           timeout_s=15)
    return not probe.ok


_TS_TOOLING_CMD = ["npm", "install", "--no-save", "--ignore-scripts", "--no-audit",
                   "--no-fund", "ts-jest@29", "typescript@5", "@types/jest@29",
                   "@types/node@20"]


def _install_ts_tooling(runner, container) -> str | None:
    """补装 TS 测试工具链（白包阶段1）；不需要时返回 None。版本对齐镜像全局件
    （jest29/ts5），失败 exit_code 如实上报交给执行轮归因，不吞错。"""
    if not _ts_tooling_needed(runner, container):
        return None
    r = runner.exec_in(container, _TS_TOOLING_CMD, timeout_s=300)
    return f"ts_tooling(no-save ts-jest@29+typescript@5) exit={r.exit_code}"


def _try_ts_tooling(parts: list, runner, container) -> None:
    """在 package_json / ts_loose 分支内触发 TS 补装（其余清单不探测——Python 项目
    走 pytest 链路无需 jest 工具链，且保住各清单分支的命令序列契约）。"""
    try:
        ts_part = _install_ts_tooling(runner, container)
        if ts_part:
            parts.append(ts_part)
    except Exception as e:      # noqa: BLE001 —— 补装失败如实上报，交给执行轮归因
        parts.append(f"ts_tooling 补装探测失败：{type(e).__name__}: {e}")


def build_skills(runner) -> dict[str, Skill]:
    """构造内置 Skill 集合。runner: sandbox.runner.SandboxRunner"""

    def install_deps(task_id: int, args: dict) -> str:
        container = runner.client.containers.get(args["container_name"])
        # 老调用方只传 has_requirements 布尔（=存在 requirements.txt），保持兼容
        manifest = args.get("deps_manifest") or (
            "requirements" if args.get("has_requirements") else None)
        parts = []
        if manifest == "requirements":
            r = runner.exec_in(container, ["pip", "install", "-r", "requirements.txt"],
                               timeout_s=300)
            parts.append(f"requirements exit={r.exit_code}\n{r.stdout[-1500:]}{r.stderr[-500:]}")
            # httpx 补装（2026-11-16 全语言 18 格实锤 task 1166：multi-module-demo 的
            # requirements 只声明 fastapi，漏 httpx——fastapi/starlette 的 TestClient
            # 运行时必需，collect 闸 import 炸→三轮废案→同指纹熔断。requirements 漏
            # 声明是高频真实形态，环境适配补装（非改项目文件））
            try:
                has_fastapi = runner.exec_in(
                    container, ["python", "-c", "import fastapi"], timeout_s=20).exit_code == 0
                has_httpx = runner.exec_in(
                    container, ["python", "-c", "import httpx"], timeout_s=20).exit_code == 0
                if has_fastapi and not has_httpx:
                    rh = runner.exec_in(container, ["pip", "install", "-q", "httpx"],
                                        timeout_s=180)
                    parts.append(f"httpx 补装（fastapi/starlette TestClient 运行时依赖，"
                                 f"requirements 漏声明）exit={rh.exit_code}")
            except Exception as e:      # noqa: BLE001 —— 补装探测失败不炸主流程
                parts.append(f"httpx 补装探测失败：{type(e).__name__}: {e}")
        elif manifest in ("pyproject", "setup_py"):
            # PEP 621 / setup.py 项目：装项目自身，把 [project].dependencies 拉进来；
            # 构建失败时 exit_code 如实上报（诚实降级，不吞错）
            r = runner.exec_in(container, ["pip", "install", "."], timeout_s=300)
            parts.append(f"{manifest} exit={r.exit_code}\n{r.stdout[-1500:]}{r.stderr[-500:]}")
        elif manifest == "package_json":
            # JS：有 lock 走 npm ci（可复现），否则 npm install；--ignore-scripts 防 postinstall
            # 执行仓库任意脚本（提示注入/供应链防线，与 P1-4a import 白名单同哲学）
            has_lock = runner.exec_in(container, ["test", "-f", "package-lock.json"],
                                      timeout_s=10).exit_code == 0
            npm_cmd = ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"] if has_lock \
                else ["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"]
            r = runner.exec_in(container, npm_cmd, timeout_s=600)
            parts.append(f"package_json({'ci' if has_lock else 'install'}) exit={r.exit_code}\n"
                         f"{r.stdout[-1200:]}{r.stderr[-600:]}")
            _try_ts_tooling(parts, runner, container)   # 白包阶段1：TS 项目补工具链
        elif manifest == "composer_json":
            # 白包阶段4（PHP）：composer install（phpunit 等 dev 依赖随项目走）；
            # --no-interaction 非 TTY 必需；依赖随项目走原则同 JS。
            # 失败显式标注（2026-11-15 卡 2，1148 实锤：composer exit≠0 只记数字，
            # provision 消息只打"ok"—— Fatal 只在输出里，证据链断在第一环）
            r = runner.exec_in(container, ["composer", "install", "--no-interaction",
                                           "--no-progress", "--no-plugins"],
                               timeout_s=600)
            mark = "" if r.exit_code == 0 else "（失败）"
            parts.append(f"composer_json(install){mark} exit={r.exit_code}\n"
                         f"{r.stdout[-1200:]}{r.stderr[-600:]}")
        elif manifest == "ts_loose":
            # 白包阶段1：散装 TS（无任何清单但有 .ts 源）——不装项目依赖（无清单可装），
            # 只补 ts-jest 工具链；npm install --no-save 在无 package.json 目录实测可用
            _try_ts_tooling(parts, runner, container)
        else:
            parts.append("未发现依赖清单（requirements.txt / pyproject.toml / setup.py / package.json），跳过项目依赖安装")
        # 方案B：属性测试用例依赖 hypothesis——随开关装进容器（宿主侧由实验环境自备）
        if config.PBT_ENABLED:
            h = runner.exec_in(container, ["pip", "install", "hypothesis"], timeout_s=300)
            parts.append(f"hypothesis exit={h.exit_code}")
        return "\n".join(parts)

    def run_tests(task_id: int, args: dict) -> str:
        try:
            container = runner.client.containers.get(args["container_name"])
        except Exception as e:      # noqa: BLE001 —— 容器缺失结构化为环境错误（2026-11-15
            # E9 实锤：worker 被杀/容器回收后重试轮 get() 裸抛 docker 404 NotFound，
            # error 只有一行英文裸异常，归因链看不到"环境"语义）
            return json.dumps({"exit": -1, "stdout": "",
                               "stderr": f"环境错误：考场容器 {args['container_name']} 不可达"
                                         f"（{type(e).__name__}）——容器已被回收或宿主 Docker "
                                         f"不可用，本轮测试未执行（诚实降级，需重新 provision）"},
                              ensure_ascii=False)
        # PHP 链三修（2026-11-15 卡 2，1148/1150 实锤）：vendor/bin/phpunit 不存在时
        # 明确报错，禁止"exit 127 落 stderr + 适配器统一文本 0/0 假象"的静默 0 收集
        # （composer install 未生效/未跑 → phpunit 缺失 → 三轮 repair_env 熔断而
        # 用户只看到 0 passed）。前置 test -f 探测（同 npm lock 探测口径）。
        if args.get("cmd") and str(args["cmd"][0]).startswith("vendor/bin/phpunit"):
            probe = runner.exec_in(container, ["test", "-f", "vendor/bin/phpunit"],
                                   timeout_s=10)
            if probe.exit_code != 0:
                return json.dumps(
                    {"exit": -1, "stdout": "",
                     "stderr": "环境错误：vendor 未安装（composer install 未执行或失败）——"
                               "vendor/bin/phpunit 不存在，本轮测试未执行（诚实失败）。"
                               "请检查 provision 的依赖安装输出（网络/PHP 版本要求）"},
                    ensure_ascii=False)
        r = runner.exec_in(container, args["cmd"], timeout_s=config.DEFAULT_JOB_TIMEOUT_S)
        # stdout/stderr 分开返回，供宿主侧 Evaluator 归因判读（执行与判定分离）
        return json.dumps({"exit": r.exit_code, "stdout": r.stdout, "stderr": r.stderr},
                          ensure_ascii=False)

    def gen_tests(task_id: int, args: dict) -> str:
        # 2026-11-09 修复（688/689/690 实锤）：原实现直接读 os.environ["DEEPSEEK_API_KEY"]，
        # local 档（ollama，无需 key）被判"未配置"→两轮跳过生成→出题 0 条。统一走
        # llm_profile.effective_key()：显式传参 → 当前 profile 的 key_env（local 恒 ollama）。
        from .llm_profile import current, effective_key, missing_key_message
        api_key = effective_key()
        if not api_key:
            return json.dumps({"generated": 0, "skip_reason": "no_key",
                               "reason": "未配置 Key，跳过用例生成（诚实降级）："
                                         + missing_key_message(current())},
                              ensure_ascii=False)
        from .gen_tests import generate_tests  # 延迟导入，避免未用 Key 时的加载开销
        return generate_tests(api_key, args, task_id, runner)

    def log_analyze(task_id: int, args: dict) -> str:
        # 黑盒能力补齐阶段1：应用日志 LLM 摘要（证据=app_logs 确定性行，引用闸在模块内）
        from .llm_profile import current, effective_key, missing_key_message
        api_key = effective_key()   # 同上：local 档不应被判无 Key
        if not api_key:
            return json.dumps({"skipped": "日志分析不可用（诚实降级）："
                                          + missing_key_message(current())},
                              ensure_ascii=False)
        from ..store.db import get_conn     # skill func 在线程池执行：连接必须自建
        from . import log_analyze as _la
        conn = get_conn()
        try:
            out = _la.run_log_analyze(api_key, conn, task_id,
                                      round_no=int(args.get("round_no") or 1))
            return json.dumps(out, ensure_ascii=False)
        finally:
            conn.close()

    from .db_assert import db_assert as _db_assert_fn

    def db_assert(task_id: int, args: dict) -> str:
        return _db_assert_fn(api_key=None, args=args, task_id=task_id, runner=runner)

    from .ui_assert import ui_assert as _ui_assert_fn

    def ui_assert(task_id: int, args: dict) -> str:
        return _ui_assert_fn(api_key=None, args=args, task_id=task_id, runner=runner)

    from .grpc_assert import grpc_assert as _grpc_assert_fn

    def grpc_assert(task_id: int, args: dict) -> str:
        return _grpc_assert_fn(api_key=None, args=args, task_id=task_id, runner=runner)

    def ui_idempotency(task_id: int, args: dict) -> str:
        # 多测试路线编排 期 A2：UI 交互幂等（oracle=状态不变量，不依赖 LLM 判定）
        from .ui_idempotency import run_idempotency
        return run_idempotency(args.get("api_key") or "", args, task_id, runner)

    def ui_form_routes(task_id: int, args: dict) -> str:
        # 三包装配 §0.2（2026-12-03）：B1 表单校验（等价类模板，零 LLM）
        from .form_routes import run_form_routes
        return run_form_routes(args.get("api_key") or "", args, task_id, runner)

    def ui_network_routes(task_id: int, args: dict) -> str:
        # B2 网络条件注入（四态模板，零 LLM）
        from .network_routes import run_network_routes
        return run_network_routes(args.get("api_key") or "", args, task_id, runner)

    def ui_navigation_routes(task_id: int, args: dict) -> str:
        # B4 路由导航（hash 四场景，零 LLM）
        from .navigation_routes import run_navigation_routes
        return run_navigation_routes(args.get("api_key") or "", args, task_id, runner)

    def ui_storage_audit(task_id: int, args: dict) -> str:
        # C1 存储敏感信息审计（静态线索+动态词表法，零 LLM）
        from .storage_audit import run_storage_audit
        return run_storage_audit(args.get("api_key") or "", args, task_id, runner)

    def ui_listener_leak(task_id: int, args: dict) -> str:
        # C2 监听器泄漏（CDP 计数增量口径，零 LLM）
        from .listener_leak import run_listener_leak
        return run_listener_leak(args.get("api_key") or "", args, task_id, runner)

    return {
        "install_deps": Skill(
            name="install_deps", description="容器内安装被测项目 Python 依赖（三类清单探测分流）",
            func=install_deps, risk_level="low", timeout_ms=300_000,
            arg_schema={"container_name": "str", "deps_manifest": "str"}),
        "run_tests": Skill(
            name="run_tests", description="容器内执行 pytest（需人工确认后下发）",
            func=run_tests, risk_level="high", timeout_ms=config.DEFAULT_JOB_TIMEOUT_S * 1000,
            requires_confirmation=True,
            arg_schema={"cmd": "list[str]"}),
        "gen_tests": Skill(
            name="gen_tests", description="按五种方法生成测试用例（等价类/边界值/判定表/覆盖/错误推测）",
            func=gen_tests, risk_level="medium", timeout_ms=300_000,   # 2026-11-10：local 模型（qwen3-4b）生成常 >120s（711/713 timeout 实锤），调到 300s
            arg_schema={"workspace": "str", "requirement": "str", "module_hint": "str"}),
        "log_analyze": Skill(
            name="log_analyze", description="应用运行时日志 LLM 摘要与异常解释（证据=app_logs 确定性错误/警告行，叙述必须引用真实行号）",
            func=log_analyze, risk_level="low", timeout_ms=150_000,
            arg_schema={"round_no": "int"}),
        "db_assert": Skill(
            name="db_assert", description="DB 验证：验证 SQL 经只读闸（sqlglot 白名单 SELECT/SHOW，任一违规整案拒绝）后在 DB sidecar 内执行并落 db_asserts 表",
            func=db_assert, risk_level="medium", timeout_ms=120_000,
            arg_schema={"sql": "str", "container_name": "str", "engine": "str",
                        "database": "str", "round_no": "int"}),
        "ui_assert": Skill(
            name="ui_assert", description="UI 黑盒验证：操作序列经双闸（动作 schema+selector 真值，虚构元素整案剔除留痕）后在 Playwright 容器内真实执行，逐步截图+trace.zip 落库，失败场景出缺陷报告单",
            func=ui_assert, risk_level="medium", timeout_ms=300_000,
            arg_schema={"scenarios": "str(JSON)", "snapshot": "str(JSON)",
                        "container_name": "str", "url": "str",
                        "round_no": "int", "evidence_dir": "str"}),
        "grpc_assert": Skill(
            name="grpc_assert", description="gRPC 验证：RPC 调用经 method 闸（service+method 必须命中 proto 清单，虚构整条剔除留痕）后经 grpcurl 容器内真实调用并落 grpc_asserts 表",
            func=grpc_assert, risk_level="medium", timeout_ms=120_000,
            arg_schema={"calls": "str(JSON)", "proto_text": "str", "proto_file": "str",
                        "container_name": "str", "host": "str", "port": "int",
                        "round_no": "int"}),
        "ui_idempotency": Skill(
            name="ui_idempotency", description="UI 交互幂等（期 A）：对带 id 交互元素执行单击/双击/三连击，oracle=状态不变量（重复触发不得改变计数），不依赖 LLM 判定；结果对齐 evaluate/attribution 契约",
            func=ui_idempotency, risk_level="medium", timeout_ms=420_000,
            arg_schema={"workspace": "str"}),
        # —— 三包装配 §0.2 五件（2026-12-03）：与 ui_idempotency 同契约（workspace 入参，
        #    junit 权威，rows origin=generated，static_draft 聚合落库） ——
        "ui_form_routes": Skill(
            name="ui_form_routes", description="UI 表单校验（B1）：HTML 静态提取 required/maxlength/pattern/type 约束→等价类校验场景模板，容器内 Playwright 真跑；断言双通道（原生 validationMessage 非空或页面提示变化），junitxml 权威",
            func=ui_form_routes, risk_level="medium", timeout_ms=420_000,
            arg_schema={"workspace": "str"}),
        "ui_network_routes": Skill(
            name="ui_network_routes", description="UI 网络条件注入（B2）：离线/route.abort/延迟/慢网连点四态场景模板，容器内真跑；oracle=不崩（body 在+零未捕获异常）+反馈面如实记录（弱 oracle 不硬断），junitxml 权威",
            func=ui_network_routes, risk_level="medium", timeout_ms=420_000,
            arg_schema={"workspace": "str"}),
        "ui_navigation_routes": Skill(
            name="ui_navigation_routes", description="UI 路由导航（B4）：hash 路由四场景（导航/back/deep-link/404）逐页渲染脚本真跑，深链直达与未知路由视图断言，junitxml 权威",
            func=ui_navigation_routes, risk_level="medium", timeout_ms=420_000,
            arg_schema={"workspace": "str"}),
        "ui_storage_audit": Skill(
            name="ui_storage_audit", description="UI 存储敏感信息审计（C1）：静态层扫描存储写入面+高危键名线索，动态层 Playwright 读 localStorage/sessionStorage/cookie 全量过敏感词表（值脱敏不落原值），junitxml 权威",
            func=ui_storage_audit, risk_level="medium", timeout_ms=420_000,
            arg_schema={"workspace": "str"}),
        "ui_listener_leak": Skill(
            name="ui_listener_leak", description="UI 监听器泄漏（C2）：Playwright CDP getEventListeners 对 window/document 计数，进出 N=5 次增量口径（三采样防抖，内建基线不计），junitxml 权威",
            func=ui_listener_leak, risk_level="medium", timeout_ms=420_000,
            arg_schema={"workspace": "str"}),
    }
