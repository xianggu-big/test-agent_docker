"""多测试路线编排（期 A，2026-11-09）：声明式路线注册表 + 确定性路由器。

设计原则（任务卡纪律）：
1. **preconditions 由确定性代码判定**（文件特征/语言/清单），LLM 不得越过前置条件
   选择路线——LLM 只能在「通过前置条件的候选集」内排序/给理由（期 B 的两臂实验对象）。
2. **每条候选路线必须产出 选/不选 + 理由**——被剔除的也记录原因（可审计），
   落 route_plan 表（第 33 表）供报告页/论文呈现。
3. **统一结果 schema**：各路线执行产物对齐 evaluate/attribution 的输入契约
   （pytest 风格文本 + test_case_results 行 + attribution 三分类），禁止各自造解析。
4. 新能力旗标 MTA_ROUTER 默认关：关闭时 plan 行为逐字节不变。
"""
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


# —————————————————————————— 项目特征提取（确定性，零 LLM） ——————————————————————————

_PY_RE = re.compile(r"\.py$")
_JS_RE = re.compile(r"\.(js|mjs|cjs|ts|tsx)$")
_HTML_RE = re.compile(r"\.html?$")
_PROTO_RE = re.compile(r"\.proto$")
_SQL_RE = re.compile(r"\.(sql|db|sqlite|sqlite3)$", re.I)
_INTERACTIVE_RE = re.compile(
    r"<button\b|<input[^>]+type=[\"'](?:submit|button)[\"']|<a[^>]+onclick", re.I)
_FORM_RE = re.compile(r"<form\b|<table\b|<ul\b|<ol\b", re.I)
_HTTP_FRAMEWORK_RE = re.compile(
    r"from\s+(fastapi|flask|django|starlette|aiohttp)|import\s+(fastapi|flask)", re.M)
# A4（总包 v3 2026-12-02）：Go HTTP 框架信号补全（F-1109-02 ①探测面）——gin/echo/
# chi/net-http 的 import 或注册形态；has_http_framework 语义="HTTP 框架存在"，
# 语言由 lang_eq 区分
_GO_HTTP_RE = re.compile(
    r"gin\.|echo\.New|chi\.New|\"github\.com/gin-gonic/gin\""
    r"|\"github\.com/labstack/echo\"|\"github\.com/go-chi/chi\""
    r"|\bnet/http\"", re.M)
# 三包装配 §0.2（2026-12-03）：C1 ui_storage_audit 前置特征——存储写入面（键名不捕获，
# 只判存在；与 storage_audit._WRITE_RE 三形态同源口径）
_STORAGE_WRITE_RE = re.compile(
    r"localStorage\.setItem|sessionStorage\.setItem|document\.cookie\s*=", re.I)
_SKIP = {".git", "__pycache__", "node_modules", "vendor", ".venv", "venv", "dist", "build"}


def extract_route_features(ws: str | Path, max_samples: int = 400) -> dict:
    """确定性提取路由判据特征（零 LLM）：文件类型计数 + 交互/表单特征 + HTTP 框架。"""
    ws = Path(ws)
    f = {"py": 0, "js": 0, "html": 0, "proto": 0, "sql": 0,
         "has_forms": False, "has_interactive": False,
         "has_http_framework": False, "has_package_json": False,
         "has_go_mod": False, "has_cli_entry": False,
         "has_storage_write": False, "samples": 0}
    if not ws.exists():
        return f
    pkg = ws / "package.json"
    f["has_package_json"] = pkg.is_file()
    f["has_go_mod"] = (ws / "go.mod").is_file()
    # CLI 入口（任务卡-D+ 差分路线前置）：__main__.py / cli.py / main.go /
    # package.json bin / py 头部 __main__ 块（采样判定）
    f["has_cli_entry"] = ((ws / "__main__.py").is_file() or (ws / "cli.py").is_file()
                          or (ws / "main.go").is_file())
    http_sampled = 0
    store_sampled = 0
    for p in sorted(ws.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ws)
        if any(part in _SKIP for part in rel.parts):
            continue
        f["samples"] += 1
        s = str(p.suffix.lower())
        if _PY_RE.match(s):
            f["py"] += 1
        elif _JS_RE.match(s):
            f["js"] += 1
        elif _HTML_RE.match(s):
            f["html"] += 1
        elif _PROTO_RE.match(s):
            f["proto"] += 1
        elif _SQL_RE.match(s):
            f["sql"] += 1
        if s == ".html" or s == ".htm":
            try:
                t = p.read_text(encoding="utf-8", errors="ignore")[:20000]
                if _INTERACTIVE_RE.search(t):
                    f["has_interactive"] = True
                if _FORM_RE.search(t):
                    f["has_forms"] = True
                if _STORAGE_WRITE_RE.search(t):
                    f["has_storage_write"] = True   # C1：html 内联脚本写入面
            except OSError:
                pass
        elif s in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue") \
                and store_sampled < 120:
            # C1 特征（三包装配 §0.2）：js 家族存储写入面（同采样预算纪律）
            store_sampled += 1
            try:
                if _STORAGE_WRITE_RE.search(
                        p.read_text(encoding="utf-8", errors="ignore")[:20000]):
                    f["has_storage_write"] = True
            except OSError:
                pass
        elif s == ".py" and http_sampled < 120:
            http_sampled += 1
            try:
                head = p.read_text(encoding="utf-8", errors="ignore")[:8000]
                if _HTTP_FRAMEWORK_RE.search(head):
                    f["has_http_framework"] = True
                if "__main__" in head:
                    f["has_cli_entry"] = True
            except OSError:
                pass
        elif s == ".go" and http_sampled < 120:
            # A4：Go HTTP 框架信号（gin/echo/chi/net-http）——与 py 同采样预算
            http_sampled += 1
            try:
                head = p.read_text(encoding="utf-8", errors="ignore")[:8000]
                if _GO_HTTP_RE.search(head):
                    f["has_http_framework"] = True
            except OSError:
                pass
    if f["has_package_json"] and not f["has_cli_entry"]:
        try:
            if '"bin"' in pkg.read_text(encoding="utf-8", errors="ignore")[:4000]:
                f["has_cli_entry"] = True
        except OSError:
            pass
    return f


# —————————————————————————— 路线注册表（声明式） ——————————————————————————

@dataclass
class Route:
    id: str
    name: str
    preconditions: list      # [(判据函数名, 参数)]，evaluate_route 逐条判定
    toolchain: dict          # {image, skill}
    oracle_type: str         # 对齐 attribution 语义的判定来源
    cost: str                # low / medium / high
    priority: int = 50       # 同通过集内排序（小者优先）
    # 观察方式（2026-11-10 补，依据 docs/经典测试流程与路线参考 §0）：
    # 路线 = 观察方式 × 判据类型。observation 描述"从哪里取得可观察行为"，
    # oracle_type 描述"用什么判定正确"——两轴正交，语言只决定实现后端。
    # 取值：in_process / http / rpc / dom / db / cli / source_static / human_review
    observation: str = ""


def _c_lang_eq(f: dict, lang: str) -> tuple[bool, str]:
    ok = f.get("language") == lang
    return ok, (f"主语言={lang}" if ok else f"主语言={f.get('language')}，需 {lang}")


def _c_min_files(f: dict, key: str, n: int) -> tuple[bool, str]:
    ok = f.get(key, 0) >= n
    return ok, (f"{key} 文件 ≥{n}（实际 {f.get(key, 0)}）"
                if ok else f"{key} 文件不足（实际 {f.get(key, 0)}，需 ≥{n}）")


def _c_flag(f: dict, key: str) -> tuple[bool, str]:
    ok = bool(f.get(key))
    return ok, (f"检测到 {key}" if ok else f"未检测到 {key}")


def _c_always(f: dict) -> tuple[bool, str]:
    return True, "兜底路线（永真前置）"


def _c_any(f: dict, specs) -> tuple[bool, str]:
    """OR 组合子：任一子前置满足即可（快照路线=DOM（html≥1）或进程输出（CLI 入口））。"""
    ok, reasons = False, []
    for name, arg in specs:
        good, why = _COND_FN[name](f, arg)
        reasons.append(("✓ " if good else "✗ ") + why)
        ok = ok or good
    return ok, ("满足任一：" + "；".join(reasons))


def _c_lang_known(f: dict) -> tuple[bool, str]:
    ok = f.get("language") not in (None, "", "unknown")
    return ok, ("主语言已识别" if ok else "主语言 unknown（无可执行路线的最低前提）")


# 每条路线的前置条件：全部满足才可执行；任一不满足即剔除并记录原因
ROUTES: list[Route] = [
    Route("l1_unit_pytest", "L1 单元测试（pytest）",
          [("lang_eq", "python"), ("min_files", ("py", 1))],
          {"image": "config:IMAGE_PY", "skill": "gen_tests"}, "unit_assert", "medium", 10),
    Route("l2_contract_http", "L2 契约/HTTP（httptest·TestClient）",
          [("lang_eq", "python"), ("flag", "has_http_framework")],
          {"image": "config:IMAGE_PY", "skill": "l2"}, "contract", "medium", 20),
    Route("l3_scenario", "L3 场景测试",
          [("lang_eq", "python"), ("flag", "has_http_framework")],
          {"image": "config:IMAGE_PY", "skill": "l3"}, "scenario", "high", 30),
    Route("l4_acceptance", "L4 验收（GWT 清单）",
          [("lang_eq", "python"), ("flag", "has_http_framework")],
          {"image": "config:IMAGE_PY", "skill": "l4"}, "acceptance", "high", 40),
    # 2026-12-03 三包装配 §0.3：Go 契约轨消费点。Go 的 L2/L3 执行链早已在 graph/l2.py
    # （_start_service_go/go build/同容器 pytest，镜像 mta-test:go127 已烤进 python3+requests+pytest），
    # 此前被 lang_eq=python 锁死、94ba6e1 的 Go HTTP 信号无人消费。镜像两条 Go 专用路线
    # （不改 evaluate_route 语义，Python 路线零风险）；L4 纯 LLM 生成无容器与语言无关，不镜像。
    Route("l2_contract_http_go", "L2 契约/HTTP·Go（同容器 pytest+requests）",
          [("lang_eq", "go"), ("flag", "has_http_framework")],
          {"image": "config:IMAGE_GO", "skill": "l2"}, "contract", "medium", 20),
    Route("l3_scenario_go", "L3 场景测试·Go",
          [("lang_eq", "go"), ("flag", "has_http_framework")],
          {"image": "config:IMAGE_GO", "skill": "l3"}, "scenario", "high", 30),
    Route("ui_static_dom", "UI 静态 DOM（ui_assert·Playwright）",
          [("min_files", ("js", 1))],
          {"image": "config:IMAGE_UI", "skill": "ui_assert"}, "dom_snapshot", "medium", 20),
    Route("ui_interaction_idempotency", "UI 交互幂等（单击/双击/三连击不变量）",
          [("min_files", ("html", 1)), ("flag", "has_interactive")],
          {"image": "config:IMAGE_UI", "skill": "ui_idempotency"},
          "state_invariant", "low", 10),
    # 2026-12-03 三包装配 §0.2：五件 UI/审计路线接线（B1/B2/B4/C1/C2，总包 v3 写好的
    # 模块在此接进生产管线；旗标门在 route_plan，默认关=剔除且理由可审计）
    Route("ui_form_routes", "UI 表单校验（B1·等价类模板：必填/长度/格式/pattern）",
          [("min_files", ("html", 1)), ("flag", "has_forms")],
          {"image": "config:IMAGE_UI", "skill": "ui_form_routes"}, "dom_assert", "low", 11),
    Route("ui_network_routes", "UI 网络条件注入（B2·离线/拦截/延迟/慢网连点）",
          [("min_files", ("html", 1)), ("flag", "has_interactive")],
          {"image": "config:IMAGE_UI", "skill": "ui_network_routes"}, "robustness", "low", 12),
    # B4 前置说明（2026-12-03 三包装配执行时修正）：渲染脚本 v1 面向 hash-SPA 形态
    # （硬编码 navList/vHome/vList/vDetail/v404 视图 ID），"多页 html≥2"前置与单文件
    # hash-SPA 靶场（ui-spa-nav）自相矛盾——前置放宽为 html≥1+交互信号，SPA 形态
    # 匹配由包装器做（缺视图 ID=诚实跳过，不硬跑出成片假失败）
    Route("ui_navigation_routes", "UI 路由导航（B4·hash 导航/back/deep-link/404）",
          [("min_files", ("html", 1)), ("flag", "has_interactive")],
          {"image": "config:IMAGE_UI", "skill": "ui_navigation_routes"},
          "navigation_assert", "low", 13),
    Route("ui_storage_audit", "UI 存储敏感信息审计（C1·三存储全量读+敏感词表法）",
          [("min_files", ("html", 1)), ("flag", "has_storage_write")],
          {"image": "config:IMAGE_UI", "skill": "ui_storage_audit"},
          "sensitive_scan", "low", 14),
    Route("ui_listener_leak", "UI 监听器泄漏（C2·CDP getEventListeners 计数增量）",
          [("min_files", ("html", 1)), ("flag", "has_interactive")],
          {"image": "config:IMAGE_UI", "skill": "ui_listener_leak"},
          "leak_increment", "low", 15),
    Route("db_assert", "数据库断言（db_assert·sidecar）",
          [("min_files", ("sql", 1))],
          {"image": "config:IMAGE_PY", "skill": "db_assert"}, "db_query", "low", 30),
    Route("grpc_contract", "gRPC 契约（grpc_assert·grpcurl）",
          [("min_files", ("proto", 1))],
          {"image": "config:IMAGE_GRPC", "skill": "grpc_assert"}, "rpc_contract", "medium", 30),
    # 任务卡-D+（2026-11-10）：oracle 谱系补白——判据来自参照物/历史输出而非人工声明
    Route("cli_reference_diff", "CLI 差分（参照差分 oracle）",
          [("flag", "has_cli_entry")],
          {"image": "config:IMAGE_PY", "skill": "diff_route"}, "reference_diff", "low", 35),
    Route("snapshot_golden", "快照测试（黄金基线 oracle）",
          [("any", (("min_files", ("html", 1)), ("flag", "has_cli_entry")))],
          {"image": "", "skill": "snapshot_route"}, "golden_file", "low", 36),
    Route("static_scan", "静态扫描（兜底，无执行）",
          [("always", None)],
          {"image": "", "skill": "static_scan"}, "static_draft", "low", 90),
]

# 观察方式标注（2026-11-10，依据 docs/经典测试流程与路线参考 §0 的两轴模型）：
# 用常量表统一回填，避免改动每条 Route 的位置参数（robust against 后续增删路线）。
_OBSERVATION = {
    "l1_unit_pytest": "in_process",              # 进程内直接调用被测函数
    "l2_contract_http": "http",                  # HTTP 请求 + 响应契约
    "l2_contract_http_go": "http",               # 同上（Go 同容器形态）
    "l3_scenario": "http",                       # HTTP 业务流序列
    "l3_scenario_go": "http",                    # 同上（Go 同容器形态）
    "l4_acceptance": "human_review",             # GWT 清单辅助人工确认（非自动观察）
    "ui_static_dom": "dom",                      # DOM 可达性树
    "ui_interaction_idempotency": "dom",         # DOM 交互后状态
    "ui_form_routes": "dom",                     # 表单提交后校验提示（B1）
    "ui_network_routes": "dom",                  # 网络注入后页面反馈（B2）
    "ui_navigation_routes": "dom",               # hash 导航后视图状态（B4）
    "ui_storage_audit": "dom",                   # 三存储读回键值（C1）
    "ui_listener_leak": "dom",                   # CDP 监听器计数（C2）
    "db_assert": "db",                           # 数据库查询结果
    "grpc_contract": "rpc",                      # gRPC 调用
    "cli_reference_diff": "cli",                 # 命令行执行输出（对参照版差分）
    "snapshot_golden": "dom",                    # DOM 骨架/进程输出（对黄金基线）
    "static_scan": "source_static",              # 源码文本（不执行）
}
for _r in ROUTES:
    if not _r.observation:
        _r.observation = _OBSERVATION.get(_r.id, "")

_BY_ID = {r.id: r for r in ROUTES}

# 三包装配 §0.2（2026-12-03）：static_draft 可执行 UI/审计路线 → Skill 名映射。
# analyze 用「任一路线 ID 在选中集」判 ui_routes 出口；static_draft 按此映射逐条
# invoke 并聚合（rows 以路线 id 前缀落库防撞）。期 A 幂等路线并入同一聚合面。
UI_ROUTE_SKILLS: dict[str, str] = {
    "ui_interaction_idempotency": "ui_idempotency",
    "ui_form_routes": "ui_form_routes",
    "ui_network_routes": "ui_network_routes",
    "ui_navigation_routes": "ui_navigation_routes",
    "ui_storage_audit": "ui_storage_audit",
    "ui_listener_leak": "ui_listener_leak",
}
UI_EXEC_ROUTE_IDS = list(UI_ROUTE_SKILLS)

# 五件路线旗标门（route_plan 用；键=flags 字典键，值=(剔除理由里的环境变量名, 默认关理由前缀)）
_UI_ROUTE_FLAGS = {
    "ui_form_routes": "MTA_FORM_ROUTES",
    "ui_network_routes": "MTA_NETWORK_ROUTES",
    "ui_navigation_routes": "MTA_NAVIGATION_ROUTES",
    "ui_storage_audit": "MTA_STORAGE_AUDIT",
    "ui_listener_leak": "MTA_LISTENER_LEAK",
}

_COND_FN = {
    "lang_eq": lambda f, a: _c_lang_eq(f, a),
    "min_files": lambda f, a: _c_min_files(f, a[0], a[1]),
    "flag": lambda f, a: _c_flag(f, a),
    "always": lambda f, a: _c_always(f),
    "any": lambda f, a: _c_any(f, a),
}


# —————————————————————————— 路由器 ——————————————————————————

def evaluate_route(route: Route, features: dict) -> tuple[bool, str]:
    """逐条判定前置条件：全过=可选；任一不过=剔除（返回首个不满足的原因，可审计）。"""
    reasons = []
    for name, arg in route.preconditions:
        ok, why = _COND_FN[name](features, arg)
        if not ok:
            return False, f"前置不满足[{name}]：{why}"
        reasons.append(why)
    return True, "；".join(reasons)


def route_plan(requirement: str, features: dict, language: str | None = None,
               conn=None, task_id: int | None = None,
               flags: dict | None = None) -> dict:
    """确定性路由器：需求+特征 → 全路线的 选/不选+理由+优先级。

    返回 {routes: [{route_id, name, selected, reason, priority, oracle_type, cost}],
          selected_ids: [...]}。语言与旗标（L2/L3/L4 开关）由调用方注入 features/flags——
    本函数零 LLM、零 IO（落库由调用方在 MTA_ROUTER=1 时执行）。"""
    f = dict(features)
    if language:
        f["language"] = language
    flags = flags or {}
    # 语言执行链路旗标（L2/L3/L4 现有开关语义对齐：路线随链路开关走）
    if not flags.get("l2"):
        f.setdefault("_l2_off", True)
    out = []
    for route in ROUTES:
        # 语言旗标联动：L2/L3/L4 关闭时按既有开关语义剔除（诚实记录）
        # 2026-12-03：Go 镜像路线（*_go）走同一开关——旗标键取路线 id 的首段（l2/l3）
        if route.id in ("l2_contract_http", "l3_scenario", "l4_acceptance",
                        "l2_contract_http_go", "l3_scenario_go") \
                and not flags.get(route.id.split("_")[0]):
            out.append({"route_id": route.id, "name": route.name, "selected": False,
                        "reason": f"路线随执行链路开关关闭（{route.id.split('_')[0]} 旗标 off）",
                        "priority": route.priority, "oracle_type": route.oracle_type, "observation": route.observation,
                        "cost": route.cost})
            continue
        # 任务卡-D+：差分/快照路线旗标（默认关=剔除且理由可审计，主链路零行为变化）
        if route.id == "cli_reference_diff" and not flags.get("diff_route"):
            out.append({"route_id": route.id, "name": route.name, "selected": False,
                        "reason": "差分路线旗标关闭（MTA_DIFF_ROUTE 默认关）",
                        "priority": route.priority, "oracle_type": route.oracle_type,
                        "observation": route.observation, "cost": route.cost})
            continue
        if route.id == "snapshot_golden" and not flags.get("snapshot_route"):
            out.append({"route_id": route.id, "name": route.name, "selected": False,
                        "reason": "快照路线旗标关闭（MTA_SNAPSHOT_ROUTE 默认关）",
                        "priority": route.priority, "oracle_type": route.oracle_type,
                        "observation": route.observation, "cost": route.cost})
            continue
        # 三包装配 §0.2（2026-12-03）：五件 UI/审计路线旗标门（默认关=剔除且理由可审计，
        # 照差分/快照样式；flags 键=MTA_ 环境变量名去前缀小写，analyze 按同键传 config 真值）
        _ui_flag_key = (_UI_ROUTE_FLAGS[route.id].lower().replace("mta_", "")
                        if route.id in _UI_ROUTE_FLAGS else "")
        if _ui_flag_key and not flags.get(_ui_flag_key):
            out.append({"route_id": route.id, "name": route.name, "selected": False,
                        "reason": f"UI 路线旗标关闭（{_UI_ROUTE_FLAGS[route.id]} 默认关）",
                        "priority": route.priority, "oracle_type": route.oracle_type,
                        "observation": route.observation, "cost": route.cost})
            continue
        ok, why = evaluate_route(route, f)
        out.append({"route_id": route.id, "name": route.name, "selected": ok,
                    "reason": why, "priority": route.priority,
                    "oracle_type": route.oracle_type, "observation": route.observation, "cost": route.cost})
    sel = sorted([r for r in out if r["selected"]], key=lambda r: r["priority"])
    result = {"routes": out, "selected_ids": [r["route_id"] for r in sel]}
    if conn is not None and task_id is not None:
        save_route_plan(conn, task_id, out)
    return result


def save_route_plan(conn, task_id: int, routes: list[dict]) -> None:
    """落 route_plan 表（幂等：同任务清后重写）。每条路线一行，含被剔除者（可审计）。"""
    conn.execute("DELETE FROM route_plan WHERE task_id=?", (task_id,))
    for r in routes:
        conn.execute(
            """INSERT INTO route_plan(task_id, route_id, selected, reason, priority)
               VALUES (?,?,?,?,?)""",
            (task_id, r["route_id"], 1 if r["selected"] else 0,
             r["reason"][:500], r["priority"]))
    conn.commit()
