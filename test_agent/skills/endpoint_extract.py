"""L2 端点提取（D4 降级链）——契约黑盒轨的输入，纯确定性、零 LLM 零网络。

降级链（蓝图 §3.2/§11-D4）：
  ① 仓库自带 OpenAPI/Swagger spec（JSON）→ 全量解析：路径/方法/参数/请求体 schema/2xx 响应 schema
  ② 框架路由 AST 提取（Flask/FastAPI 无 spec 场景）→ P2（本轮占位不入链）
  ③ 无路由特征 → 诚实降级：返回 None，由调用方如实上报（绝不硬造端点）
  ④ .proto 文件解析（黑包阶段4，2026-11-07）：service/rpc/message 清单——gRPC 真值清单
    （放在 spec 之后：REST 项目带 .proto 的场景 spec 优先，纯 gRPC 项目走本源）

$ref 处理：resolve_refs 确定性展开 components/schemas 引用（深度限 12 防循环），生成物
自包含——契约校验侧（jsonschema.validate）不再依赖 spec 上下文。
"""
import json
import logging
import os
import re
from pathlib import Path

from .. import config

log = logging.getLogger(__name__)

_HTTP_METHODS = {"get", "post", "put", "delete", "patch"}
_SPEC_NAMES = ("openapi.json", "swagger.json")
_SKIP_DIRS = {".git", "__pycache__", "node_modules", "vendor", ".venv", "venv",
              "dist", "build"}          # 与 routes.py/_SKIP 同口径（本文件此前无此常量）
_MAX_REF_DEPTH = 12

# —— proto3 文本解析（黑包阶段4）：正则子集，覆盖 demo/常见 proto3 形态 ——
# 已知边界：嵌套 message（大括号嵌套）不支持——正则取到首个 } 为止，留档不报错（诚实降级）
_SERVICE_RE = re.compile(r"service\s+(\w+)\s*\{([^}]*)\}")
_RPC_RE = re.compile(
    r"rpc\s+(\w+)\s*\(\s*(stream\s+)?([\w.]+)\s*\)\s*returns\s*\(\s*(stream\s+)?([\w.]+)\s*\)")
_MESSAGE_RE = re.compile(r"message\s+(\w+)\s*\{([^}]*)\}")
_FIELD_RE = re.compile(r"^\s*(?:repeated\s+|optional\s+)?([\w.]+)\s+(\w+)\s*=\s*\d+", re.M)


def parse_proto(text: str) -> dict:
    """proto3 文本 → {services:[{name, methods:[{name,input,output}]}], messages:{name:{field:type}}}。

    纯正则子集：不解析 option/enum/nested message（诚实边界，demo/常见形态覆盖）。"""
    doc = {"services": [], "messages": {}}
    for m in _MESSAGE_RE.finditer(text or ""):
        fields = {}
        for fm in _FIELD_RE.finditer(m.group(2) or ""):
            fields[fm.group(2)] = fm.group(1)
        doc["messages"][m.group(1)] = fields
    for sm in _SERVICE_RE.finditer(text or ""):
        methods = []
        for rm in _RPC_RE.finditer(sm.group(2) or ""):
            methods.append({"name": rm.group(1), "input": rm.group(3),
                            "output": rm.group(5)})
        if methods:
            doc["services"].append({"name": sm.group(1), "methods": methods})
    return doc


def proto_endpoints(doc: dict) -> list[dict]:
    """proto 文档 → 端点清单（与 openapi 端点平行的形状，gRPC 闸门/LLM 事实注入共用）。"""
    eps = []
    for svc in doc.get("services") or []:
        for m in svc.get("methods") or []:
            eps.append({"proto": True, "service": svc["name"], "rpc": m["name"],
                        "input": m["input"], "output": m["output"],
                        "input_fields": dict((doc.get("messages") or {}).get(m["input"], {}))})
    return eps


def resolve_refs(schema, components: dict, depth: int = 0):
    """确定性展开 schema 内的 $ref（OAS3 #/components/schemas/Name 与 Swagger2
    #/definitions/Name）；超深或环 → 原样返回（不炸）。

    list 必须下钻（2026-11-15 闲时找bug 修正）：allOf/anyOf/oneOf/items 是 list，
    旧实现在函数首行被 not isinstance(dict) 拦下原样返回——组合式 schema 内的
    $ref 永不展开，"生成物自包含"承诺落空（jsonschema.validate 拿到裸 $ref）。"""
    if depth > _MAX_REF_DEPTH:
        return schema
    if isinstance(schema, list):
        return [resolve_refs(x, components, depth + 1) for x in schema]
    if not isinstance(schema, dict):
        return schema
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
        name = ref.rsplit("/", 1)[-1]
        target = (components or {}).get("schemas", {}).get(name)
        if isinstance(target, dict):
            return resolve_refs(target, components, depth + 1)
        return schema
    if isinstance(ref, str) and ref.startswith("#/definitions/"):
        # Swagger 2 引用（parse_openapi 已把 definitions 并入 components.schemas）
        name = ref.rsplit("/", 1)[-1]
        target = (components or {}).get("schemas", {}).get(name)
        if isinstance(target, dict):
            return resolve_refs(target, components, depth + 1)
        return schema
    return {k: resolve_refs(v, components, depth + 1) for k, v in schema.items()}


def parse_openapi(spec: dict) -> list[dict]:
    """OpenAPI 3.x/Swagger 2 端点清单。只收 5 个 HTTP 方法；2xx 响应 schema 作契约 oracle。
    paths 非字典 / 无 JSON 响应体（如 204）→ schema 置空但 success_code 如实取文档值。"""
    # Swagger 2 的 definitions 并入 schemas 视图（resolve_refs 双前缀兼容两代规范）
    components = {"schemas": {**(spec.get("definitions") or {}),
                              **((spec.get("components") or {}).get("schemas") or {})}}
    out: list[dict] = []
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return out
    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        shared_params = [p for p in (item.get("parameters") or []) if isinstance(p, dict)]
        for method, op in item.items():
            if method.lower() not in _HTTP_METHODS or not isinstance(op, dict):
                continue
            params = []
            for p in shared_params + [p for p in (op.get("parameters") or []) if isinstance(p, dict)]:
                # OpenAPI 规范：in=path 参数隐含 required=true（大量 spec 漏写该字段；
                # 漏写时按 False 处理会让渲染层"跳过路径参数端点"失效→生成字面
                # /users/{id} URL 必假失败。2026-11-15 闲时找bug 修正）
                params.append({"name": p.get("name"), "in": p.get("in"),
                               "required": p.get("in") == "path" or bool(p.get("required")),
                               "schema": resolve_refs(p.get("schema") or {}, components)})
            req_schema = None
            content = ((op.get("requestBody") or {}).get("content") or {})
            if isinstance(content.get("application/json"), dict):
                req_schema = resolve_refs(content["application/json"].get("schema"), components)
            resp_schema = None
            resp_code: int | None = None
            documented = [str(c) for c in (op.get("responses") or {})]
            for code, resp in (op.get("responses") or {}).items():
                if str(code).startswith("2") and isinstance(resp, dict):
                    if resp_code is None and str(code).isdigit():
                        resp_code = int(code)            # 首个 2xx 即成功码（含 204 无响应体）
                    c2 = resp.get("content") or {}
                    if isinstance(c2.get("application/json"), dict):
                        resp_schema = resolve_refs(c2["application/json"].get("schema"), components)
                        break
            out.append({"method": method.upper(), "path": path,
                        "operation_id": op.get("operationId"),
                        "params": params, "request_schema": req_schema,
                        "response_schema": resp_schema, "source": "spec",
                        "success_code": resp_code or 200,
                        "documented_codes": documented})
    out.sort(key=lambda e: (e["path"], e["method"]))
    return out


# ———————————————— D4 降级链补档（2026-12-04） ————————————————
# 背景：此前链只有 spec → Go 路由 → proto。JS/TS/Java/PHP（以及不带 openapi.json 的
# FastAPI）项目一律 no_spec 跳过——test_levels 全表实证 L2 腿历史只在 python/go 真跑过，
# 与用户口径"多语言全绿、非对角线"（2026-11-10）不符。②框架路由档自 P2 起一直是占位。
# 补四档确定性路由提取（纯正则、零 LLM）：schema 如实 None、documented_codes=[]（未声明）。
# 旗标 MTA_ROUTE_EXTRACT_V2 默认关（行为变更默认关纪律）：验收批 PASS 后再翻默认。
_V2_SOURCE_EXTS = {
    "java": (".java",),
    "js": (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts"),
    "php": (".php",),
    "py": (".py",),
}
_V2_SKIP_DIRS = {".git", "__pycache__", "node_modules", "vendor", ".venv", "venv", "dist",
                 "build", "coverage", "target", "__tests__", "test", "tests", "spec", "__mocks__"}
_V2_SKIP_FILE_RE = re.compile(r"(\.test\.|\.spec\.|\.d\.ts$|^test_|^conftest\.|_test\.java$|Test\.java$|Tests\.java$|/tests?/)")
_HTTP_VERB = r"get|post|put|delete|patch"


def _strip_comments(text: str, line_prefixes: tuple) -> str:
    """去块注释与整行注释——注释掉的路由不提取。字符串字面量里的注释符极罕见，容忍。"""
    text = re.sub(r"/\*.*?\*/", "", text or "", flags=re.S)
    return "\n".join(ln for ln in text.splitlines()
                     if not ln.strip().startswith(line_prefixes))


def _join_path(base: str | None, path: str | None) -> str:
    base, path = base or "", path or ""
    base = base if base.startswith("/") else "/" + base
    path = path if not path or path.startswith("/") else "/" + path
    if path == "/":
        return base or "/"
    return (base.rstrip("/") + path) or "/"


def _regex_to_path(src: str) -> str:
    """路由正则字面量 → spec 风格路径：^\\/books\\/(\\d+)$ → /books/{id}。
    捕获组与常见字符类统一成路径参数（依次命名 id、id2…）；无法识别的形态如实保留。"""
    s = (src or "").strip().replace("\\/", "/")
    s = re.sub(r"^\^~?", "", s)
    s = re.sub(r"\$+$", "", s)
    s = re.sub(r"\\\((.*?)\\\)", "\x00", s)                  # JS 里转义的捕获组 \(…\)
    s = re.sub(r"\((?:[^()\\]|\\.)*\)", "\x00", s)           # 捕获组
    s = re.sub(r"\\[dD]\+|\\w\+|\[\^[/\]]*\]\+?|\.\+\?|\.\*|\.\+|\{[^}]*\}", "\x00", s)
    segs = s.split("\x00")
    out = segs[0]
    for i, seg in enumerate(segs[1:], 1):
        out += "{" + ("id" if i == 1 else f"id{i}") + "}" + seg
    out = re.sub(r"/+", "/", out)
    return out if out.startswith("/") else "/" + out


def _mk_route(method: str, path: str, source: str, success: int = 200) -> dict:
    path = re.sub(r"\{(\w+)(?::[^}]*)?\}", r"{\1}", path)     # Spring {id:\\d+} → {id}
    path = re.sub(r":(\w+)", r"{\1}", path)                    # Express /books/:id → {id}
    params = [{"name": p, "in": "path", "required": True, "schema": {}}
              for p in re.findall(r"\{(\w+)\}", path)]
    return {"method": method.upper(), "path": path, "operation_id": None,
            "params": params, "request_schema": None, "response_schema": None,
            "source": source, "success_code": success, "documented_codes": []}


def _add_route(out: list, seen: set, method: str, path: str, source: str, success: int = 200) -> None:
    key = (method.upper(), path)
    if key in seen:
        return
    seen.add(key)
    out.append(_mk_route(method, path, source, success))


def _last_2xx(codes: list, default: int = 200) -> int:
    """处理块内出现的成功码：取最后一个 2xx（快乐路径通常在块尾；块内 404 分支在前不算）。"""
    ok = [int(c) for c in codes if 200 <= int(c) < 300]
    return ok[-1] if ok else default


def _block_end(text: str, open_idx: int, cap: int = 3000) -> int:
    """从左花括号起按深度配对找到处理块结束位置（含嵌套 if）；中途遇到 stop 记号
    （如 PHP 分支的 exit;）即止。字符串/正则里的花括号不解析——处理块里罕见，容忍。"""
    end = min(len(text), open_idx + cap)
    stop = text.find("exit;", open_idx, end)
    if stop >= 0:
        end = stop
    depth = 0
    for i in range(open_idx, end):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return end


def _handler_window(text: str, start: int, cap: int = 600) -> str:
    """注册行处理器的取码窗口：有函数体 {…} 就取到体尾（容忍体内分号），否则取到句尾
    分号——不按固定字符数截，否则会串进下一条路由把它的 201 安到本行头上（单测实锤）。"""
    limit = min(len(text), start + cap)
    brace = text.find("{", start, min(limit, start + 200))
    semi = text.find(";", start, limit)
    if brace >= 0 and (semi < 0 or brace < semi):
        return text[start:_block_end(text, brace, cap)]
    if semi >= 0:
        return text[start:semi]
    return text[start:limit]


def _v2_files(ws: Path, lang: str) -> dict:
    """按语言档收集源文件 {相对路径: 文本}（测试文件/依赖目录/构建产物剔除）。
    用 os.walk 带剪枝而不是 rglob：node_modules/.bin 里有 Docker 生成的、宿主无法
    访问的链接，rglob 会在 is_file 上抛 WinError 1920（2026-12-04 实锤）。"""
    out: dict = {}
    for root, dirs, files in os.walk(ws):
        dirs[:] = sorted(d for d in dirs if d not in _V2_SKIP_DIRS and not d.startswith("."))
        for fn in sorted(files):
            if Path(fn).suffix.lower() not in _V2_SOURCE_EXTS[lang]:
                continue
            rel_parts = (*Path(root).relative_to(ws).parts, fn)
            if _V2_SKIP_FILE_RE.search("/".join(rel_parts)):
                continue
            try:
                out["/".join(rel_parts)] = (Path(root) / fn).read_text(
                    encoding="utf-8", errors="ignore")[:200000]
            except OSError:
                continue
            if len(out) >= 300:
                return out
    return out


# —— ⑥ Java：Spring 注解 ——
_JAVA_CLASS_RE = re.compile(r"\b(?:class|interface|record)\s+(\w+)")
_JAVA_MAPPING_RE = re.compile(r"@(Get|Post|Put|Delete|Patch)Mapping\b\s*(\([^)]*\))?")
_JAVA_REQMAP_RE = re.compile(r"@RequestMapping\b\s*(\([^)]*\))?")


def _first_path_arg(args: str | None) -> str:
    """注解参数串里的首个路径字面量：位置参数、value=、path= 三种写法。"""
    if not args:
        return ""
    m = re.search(r'(?:^\s*[({]?\s*|\bvalue\s*=\s*|\bpath\s*=\s*)\{?\s*"([^"]*)"', args.strip()[1:-1])
    return m.group(1) if m else ""


def parse_java_routes(files: dict) -> list[dict]:
    """Spring 路由注解提取（确定性正则零 LLM）：类级 @RequestMapping 作前缀 +
    方法级 @XxxMapping / @RequestMapping(method=…)。成功码：方法级 @ResponseStatus
    写了 CREATED/201 → 201，其余 Spring 默认 200（不按 REST 惯例猜，防假失败）。"""
    out: list[dict] = []
    seen: set = set()
    for text in files.values():
        t = _strip_comments(text, ("//",))
        mc = _JAVA_CLASS_RE.search(t)
        head, body = (t[:mc.start()], t[mc.start():]) if mc else ("", t)
        base = ""
        for m in _JAVA_REQMAP_RE.finditer(head):
            base = _first_path_arg(m.group(1))
            if base:
                break
        events = ([(m.start(), "x", m) for m in _JAVA_MAPPING_RE.finditer(body)]
                  + [(m.start(), "r", m) for m in _JAVA_REQMAP_RE.finditer(body)])
        for _pos, kind, m in sorted(events, key=lambda e: e[0]):
            args = m.group(2) if kind == "x" else m.group(1)
            if kind == "x":
                method = m.group(1)
            else:
                mm = re.search(r"RequestMethod\.(\w+)", args or "")
                method = mm.group(1) if mm else "GET"       # 未写 method=语义不明，按 GET 试探
            full = _join_path(base, _first_path_arg(args))
            tail = body[m.end():m.end() + 400]
            brace = tail.find("{")
            ann = tail[:brace if brace >= 0 else 400]
            _add_route(out, seen, method, full, "java_route",
                       201 if re.search(r"CREATED|\b201\b", ann) else 200)
    out.sort(key=lambda e: (e["path"], e["method"]))
    return out


# —— ⑦ JS/TS：Express 注册行 / route 链 / 原生 http 条件分支 / NestJS 装饰器 ——
_JS_BAD_OBJ = {"res", "response", "req", "request", "reply", "ctx", "client", "fetch", "agent",
               "superagent", "http", "https", "fs", "JSON", "Object", "Array", "String", "Number",
               "Promise", "console", "window", "document", "localStorage", "sessionStorage",
               "Date", "Math", "Reflect", "descriptor", "process"}
_JS_REG_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\.(" + _HTTP_VERB + r")\s*\(\s*([\"'])(/[^\"']*)\3")
_JS_USE_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\.use\(\s*([\"'])(/[^\"']*)\2\s*,\s*([A-Za-z_$][\w$]*)\s*\)")
_JS_CHAIN_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\.route\(\s*([\"'])(/[^\"']*)\2\s*\)((?:\s*\.\w+\([^()]*\))*)")
_JS_METHOD_LIT = re.compile(r"\bmethod\s*===?\s*[\"'](GET|POST|PUT|DELETE|PATCH)[\"']", re.I)
_JS_PATH_LIT = re.compile(r"\b(?:pathname|path|url)\s*===?\s*[\"'](/[^\"'?#]*)")
_JS_PATH_RE = re.compile(r"\b(?:pathname|path|url)\.match\(\s*/(.+?)/\s*\)")
_JS_MATCH_VAR_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s*=\s*[\w$.]*\.match\(\s*/(.+?)/\s*\)")
_JS_STATUS_RE = re.compile(r"(?:writeHead\s*\(\s*|\.status\s*\(\s*|statusCode\s*=\s*)(\d{3})")
_NEST_CTRL_RE = re.compile(r"@Controller\s*\(\s*(?:\{\s*path\s*:\s*)?([\"'])([^\"']*)\1")
_NEST_METHOD_RE = re.compile(r"@(Get|Post|Put|Delete|Patch)\b\s*(?:\(\s*([\"'])([^\"']*)\2\s*\))?")


def parse_js_routes(files: dict) -> list[dict]:
    """JS/TS 路由提取（确定性正则零 LLM）：①Express/Koa/Fastify 注册行（含 app.use 挂载前缀）
    ②app.route().get().post() 链 ③原生 http 的 if 条件（方法字面量+路径字面量/正则同一条件）
    ④NestJS @Controller+@Get。成功码：处理块内最后一个 2xx，没写=Node 默认 200。"""
    out: list[dict] = []
    seen: set = set()
    for text in files.values():
        t = _strip_comments(text, ("//",))
        base = {m.group(4): m.group(3) for m in _JS_USE_RE.finditer(t)}
        regs = list(_JS_REG_RE.finditer(t))
        for i, m in enumerate(regs):
            obj, method, path = m.group(1), m.group(2), m.group(4)
            if obj in _JS_BAD_OBJ:
                continue
            end = regs[i + 1].start() if i + 1 < len(regs) else len(t)
            window = _handler_window(t, m.end())[:end - m.end()]
            _add_route(out, seen, method, _join_path(base.get(obj, ""), path), "js_route",
                       _last_2xx(_JS_STATUS_RE.findall(window)))
        for m in _JS_CHAIN_RE.finditer(t):
            obj, path, chain = m.group(1), m.group(3), m.group(4)
            for meth in re.findall(r"\.(" + _HTTP_VERB + r")\s*\(", chain):
                _add_route(out, seen, meth, _join_path(base.get(obj, ""), path), "js_route",
                           _last_2xx(_JS_STATUS_RE.findall(_handler_window(t, m.end()))))
        for cond in re.finditer(r"\b(?:if|else\s+if)\s*\(([^;{}]*?)\)\s*\{", t):
            mm = _JS_METHOD_LIT.search(cond.group(1))
            if not mm:
                continue
            cond_text = cond.group(1)
            pm = _JS_PATH_LIT.search(cond_text)
            path = pm.group(1) if pm else None
            if path is None:
                rm = _JS_PATH_RE.search(cond_text)
                path = _regex_to_path(rm.group(1)) if rm else None
            if path is None:
                # 常见写法：const m = url.pathname.match(/…/) 先存变量，条件里只引用变量
                #（2026-12-04 js-api-book 实锤）→ 回溯该条件之前最近一次对被引用变量的赋值
                for am in _JS_MATCH_VAR_RE.finditer(t[:cond.start()]):
                    if re.search(r"(?<![\w.$])" + re.escape(am.group(1)) + r"\b", cond_text):
                        path = _regex_to_path(am.group(2))
            if path is None:
                continue
            block = t[cond.end() - 1:_block_end(t, cond.end() - 1)]
            _add_route(out, seen, mm.group(1), path, "js_route",
                       _last_2xx(_JS_STATUS_RE.findall(block)))
        ctrl = list(_NEST_CTRL_RE.finditer(t))
        for i, c in enumerate(ctrl):
            seg_end = ctrl[i + 1].start() if i + 1 < len(ctrl) else len(t)
            for m in _NEST_METHOD_RE.finditer(t, c.end(), seg_end):
                sub = m.group(3) or ""
                full = _join_path(c.group(2), sub.lstrip("/"))
                # HttpCode 只认本方法的装饰器区（到方法体 { 为止），不越到下一个方法
                brace = t.find("{", m.end(), m.end() + 200)
                stop = brace if 0 <= brace < seg_end else min(seg_end, m.end() + 200)
                hc = re.search(r"HttpCode\s*\(\s*(?:HttpStatus\.CREATED|\d+)", t[m.end():stop])
                success = 201 if hc and ("CREATED" in hc.group(0) or "201" in hc.group(0)) else 200
                _add_route(out, seen, m.group(1), full, "js_route", success)
    out.sort(key=lambda e: (e["path"], e["method"]))
    return out


# —— ⑧ PHP：框架注册行 / 前置控制器条件分支 ——
_PHP_REG_RE = re.compile(
    r"(?:\$app|\$router|\$group|\$api|Route|app)\s*(?:->|::)\s*(" + _HTTP_VERB + r")\s*\(\s*([\"'])(/[^\"']*)\2",
    re.I)
_PHP_METHOD_LIT = re.compile(
    r"\$method\s*===?\s*[\"'](GET|POST|PUT|DELETE|PATCH)[\"']"
    r"|\$_SERVER\s*\[\s*[\"']REQUEST_METHOD[\"']\s*\]\s*===?\s*[\"'](GET|POST|PUT|DELETE|PATCH)[\"']",
    re.I)
_PHP_PATH_LIT = re.compile(r"\$path\s*===?\s*[\"'](/[^\"'?#]*)")
_PHP_PATH_RE = re.compile(r'preg_match\s*\(\s*(["\'])(.)\^?((?:[^"\']|\\.)*)\2\1\s*,\s*\$path')
_PHP_STATUS_RE = re.compile(r"http_response_code\s*\(\s*(\d{3})|->json\s*\([^)]*,\s*(\d{3})\s*\)")


def _php_codes(window: str) -> list:
    return [a or b for a, b in _PHP_STATUS_RE.findall(window)]


def parse_php_routes(files: dict) -> list[dict]:
    """PHP 路由提取（确定性正则零 LLM）：①Laravel Route::get / Slim $app->get 注册行
    ②前置控制器 if 条件（$method 字面量 + $path 字面量或 preg_match 正则）。
    成功码：分支内 http_response_code(2xx) / ->json(x, 2xx) 的最后一个，没写=PHP 默认 200。
    诚实边界：$app->group("/api", …) 的分组前缀不解析（v1 不猜）。"""
    out: list[dict] = []
    seen: set = set()
    for text in files.values():
        t = _strip_comments(text, ("//", "#", "<?php //"))
        for m in _PHP_REG_RE.finditer(t):
            _add_route(out, seen, m.group(1), m.group(3), "php_route",
                       _last_2xx(_php_codes(_handler_window(t, m.end()))))
        for cond in re.finditer(r"\bif\s*\(([^;{}]*?)\)\s*\{", t):
            mm = _PHP_METHOD_LIT.search(cond.group(1))
            if not mm:
                continue
            pm = _PHP_PATH_LIT.search(cond.group(1))
            path = pm.group(1) if pm else None
            if path is None:
                rm = _PHP_PATH_RE.search(cond.group(1))
                path = _regex_to_path(rm.group(3)) if rm else None
            if path is None:
                continue
            method = mm.group(1) or mm.group(2)
            block = t[cond.end() - 1:_block_end(t, cond.end() - 1)]
            _add_route(out, seen, method, path, "php_route", _last_2xx(_php_codes(block)))
    out.sort(key=lambda e: (e["path"], e["method"]))
    return out


# —— ⑨ Python：FastAPI 装饰器（②占位兑现；Flask 启动未接线，不提取防起服务白跑） ——
_PY_DECORATOR_RE = re.compile(r"@\s*([A-Za-z_]\w*)\.(get|post|put|delete|patch|api_route|route)\s*\(")
_PY_PREFIX_RE = re.compile(r"([A-Za-z_]\w*)\s*=\s*APIRouter\s*\([^)]*?\bprefix\s*=\s*([\"'])(/[^\"']*)\2")


def _balanced_args(text: str, open_idx: int) -> str:
    """从左括号起到配对右括号的参数串（容忍 dependencies=[Depends(x)] 这类嵌套）。"""
    depth, i = 0, open_idx
    while i < len(text):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:i]
        i += 1
    return text[open_idx + 1:]


def parse_py_routes(files: dict) -> list[dict]:
    """FastAPI 路由装饰器提取（确定性正则零 LLM）：@app.get("/x") / @r.post("/x") /
    @app.api_route("/x", methods=[…])，APIRouter(prefix=…) 作前缀。成功码：装饰器写明
    status_code=201/HTTP_201_CREATED → 201，其余 FastAPI 默认 200。"""
    out: list[dict] = []
    seen: set = set()
    for text in files.values():
        t = _strip_comments(text, ("#",))
        base = {m.group(1): m.group(3) for m in _PY_PREFIX_RE.finditer(t)}
        for m in _PY_DECORATOR_RE.finditer(t):
            obj, kind, args = m.group(1), m.group(2), _balanced_args(t, m.end() - 1)
            pm = re.search(r"([\"'])(/[^\"']*)\1", args)
            if not pm:
                continue
            if kind == "api_route":
                methods = re.findall(r"[\"'](GET|POST|PUT|DELETE|PATCH)[\"']", args, re.I) or ["GET"]
            elif kind == "route":
                if not re.search(r"\bmethods\s*=", args):
                    methods = ["GET"]
                else:
                    methods = re.findall(r"[\"'](GET|POST|PUT|DELETE|PATCH)[\"']", args, re.I) or ["GET"]
            else:
                methods = [kind]
            sc = re.search(r"status_code\s*=\s*(?:status\.HTTP_(\d+)_\w+|(\d+))\b", args)
            code = int(sc.group(1) or sc.group(2)) if sc else 200
            success = code if 200 <= code < 300 else 200     # 204 No Content 如实保留
            for meth in methods:
                _add_route(out, seen, meth, _join_path(base.get(obj, ""), pm.group(2)), "py_route", success)
    out.sort(key=lambda e: (e["path"], e["method"]))
    return out


def extract_source_routes(ws: Path) -> list[dict]:
    """四档源码路由提取的总入口（按语言档依次试，取首个非空；全空=诚实降级 None 语义）。"""
    ws = Path(ws)
    java = _v2_files(ws, "java")
    if java:
        eps = parse_java_routes(java)
        if eps:
            return eps
    js = _v2_files(ws, "js")
    if js:
        eps = parse_js_routes(js)
        if eps:
            return eps
    php = _v2_files(ws, "php")
    if php:
        eps = parse_php_routes(php)
        if eps:
            return eps
    py = _v2_files(ws, "py")
    if py and any("FastAPI(" in t for t in py.values()):
        eps = parse_py_routes(py)
        if eps:
            return eps
    return []


def probe_endpoint_source(ws: Path) -> tuple[list[dict] | None, str]:
    """D4 降级链探测：返回 (端点清单|None, 来源说明)。None = 无可用提取路径（诚实降级）。"""
    ws = Path(ws)
    for name in _SPEC_NAMES:
        p = ws / name
        if not p.exists():
            continue
        try:
            spec = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            log.warning("spec %s 解析失败，降级试下一个来源: %s", name, e)
            continue
        eps = parse_openapi(spec)
        if eps:
            return eps, f"spec:{name}"
        log.warning("spec %s 无可收端点，降级试下一个来源", name)
    # ⑤ Go 提取两级：swag 注释（schema 骨架更全）优先，0 端点降级 go_route——
    # 任务卡-F D4 第①级升级（2026-11-12）。
    # 顺序修正（2026-11-15 闲时找bug）：go 档提到 proto 之前——proto 产物是
    # service/rpc 异形（无 method/path），本链唯一消费方 l2 extract 落库即
    # KeyError 被吞成 failed；Go+proto 并存项目被 proto 截胡则 go 档永远轮不到，
    # L2 假报 no_spec。proto 档保留在最后兜底（grpc 轨的 parse_proto 独立直用不受影响）
    if any(p.suffix == ".go" for p in ws.rglob("*.go")
           if not any(part in _SKIP_DIRS for part in p.parts)):
        go_text = "\n".join(
            p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(ws.rglob("*.go"))
            if not p.name.endswith("_test.go")
            and not any(part in _SKIP_DIRS for part in p.parts))
        eps = parse_swag_annotations(go_text)
        if eps:
            return eps, "go_swag"
        eps = parse_go_routes(go_text)
        if eps:
            return eps, "go_route"
        log.warning("go 路由提取 0 端点（诚实降级）")
    # 源码路由补档（2026-12-04，旗标 MTA_ROUTE_EXTRACT_V2 默认关）：Java/JS·TS/PHP 与
    # 不带 openapi.json 的 FastAPI——此前这些项目一律落到 no_spec、L2 腿整条跳过。
    if getattr(config, "ROUTE_EXTRACT_V2_ENABLED", False):
        eps = extract_source_routes(ws)
        if eps:
            return eps, eps[0]["source"]
    # ④ .proto 源（黑包阶段4）：HTTP 源全部落空后兜底——产物为 service/rpc 异形
    #（grpc 轨消费；L2 HTTP 轨拿到也只作"项目确有接口面"的留痕，不入 interface_endpoints）
    for p in sorted(ws.glob("*.proto")):
        try:
            doc = parse_proto(p.read_text(encoding="utf-8", errors="replace"))
        except OSError as e:
            log.warning("proto %s 读取失败，降级试下一个来源: %s", p.name, e)
            continue
        eps = proto_endpoints(doc)
        if eps:
            return eps, f"proto:{p.name}"
        log.warning("proto %s 无可收 rpc，降级试下一个来源", p.name)
    return None, "no_spec"


def parse_go_routes(text: str) -> list[dict]:
    """Go 路由注册提取（任务卡-F2 阶段 1 #6，确定性正则零 LLM）：gin/echo/chi/
    net-http 主形态 `(r|e|router|mux|app).METHOD("path", ...)` 与
    `http.HandleFunc("path", ...)`。路径参数 `:id` → `{id}`（与 spec 端点口径一致）；
    schema 如实 None（静态提取无契约体）；success_code 恒 200（文档未声明）。
    注释行与非 HTTP 方法调用自然不匹配=剔除。"""
    route_re = re.compile(
        r"\b(?:[A-Za-z_]\w*)\.(GET|POST|PUT|DELETE|PATCH|get|post|put|delete|patch"
        r"|Get|Post|Put|Delete|Patch)"
        r'\s*\(\s*"(/[^"]*)"')
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for ln in (text or "").splitlines():
        stripped = ln.strip()
        if stripped.startswith("//"):
            continue                                   # 注释行剔除
        m = route_re.search(stripped)
        if not m:
            continue
        method = m.group(1).upper()
        path = re.sub(r":([A-Za-z_]\w*)", r"{\1}", m.group(2))
        key = (method, path)
        if key in seen:
            continue
        seen.add(key)
        params = [{"name": p, "in": "path", "required": True, "schema": {}}
                  for p in re.findall(r"\{(\w+)\}", path)]
        # REST 语义：POST 创建默认 201（其余 200）——724 真机实锤：go_route 端点
        # 恒 200 会让 POST 契约断言自错（201 实际=契约断言 200 的假失败）
        success = 201 if method == "POST" else 200
        out.append({"method": method, "path": path, "operation_id": None,
                    "params": params, "request_schema": None,
                    "response_schema": None, "source": "go_route",
                    "success_code": success, "documented_codes": []})
    # HandleFunc 形态（net-http）：方法=GET（语义为全方法注册，契约轨按 GET 试探）
    hf_re = re.compile(r'\bhttp\.HandleFunc\s*\(\s*"(/[^"]*)"')
    for ln in (text or "").splitlines():
        stripped = ln.strip()
        if stripped.startswith("//"):
            continue
        m = hf_re.search(stripped)
        if m and ("GET", m.group(1)) not in seen:
            seen.add(("GET", m.group(1)))
            out.append({"method": "GET", "path": m.group(1), "operation_id": None,
                        "params": [], "request_schema": None,
                        "response_schema": None, "source": "go_route",
                        "success_code": 200, "documented_codes": []})
    out.sort(key=lambda e: (e["path"], e["method"]))
    return out




def parse_swag_annotations(text: str) -> list[dict]:
    """swag 注释提取（任务卡-F D4 第①级升级，2026-11-12，确定性零 LLM）：
    gin 项目惯用 swag 注释块（@Router/@Param/@Success）——比 go_route 多出
    request/response schema 骨架（x-swag-ref 类型引用，字段级解析超 v1 如实标注），
    在 probe 降级链中先于 go_route（schema 更全优先）。
    注释形态：// @Router /albums/{id} [delete] / @Param id path string true "..."
    / @Param request body album.Req true "..." / @Success 200 {object} album.Album
    """
    router_re = re.compile(r"@Router\s+(\S+)\s+\[(\w+)\]")
    param_re = re.compile(
        r'@Param\s+(\w+)\s+(\w+)\s+([\w.\[\]]+)\s+(\w+)(?:\s+"([^"]*)")?')
    success_re = re.compile(r"@Success\s+(\d{3})\s+(?:\{object\}\s+([\w.]+))?")
    out: list[dict] = []
    cur: dict | None = None
    for ln in (text or "").splitlines():
        stripped = ln.strip()
        if not stripped.startswith("//"):
            continue
        if m := router_re.search(stripped):
            if cur:
                out.append(cur)
            cur = {"method": m.group(2).upper(),
                   "path": re.sub(r":([A-Za-z_]\w*)", "{\1}", m.group(1)),
                   "operation_id": None, "params": [],
                   "request_schema": None, "response_schema": None,
                   "source": "go_swag", "success_code": 200,
                   "documented_codes": []}
            continue
        if cur is None:
            continue
        if m := param_re.search(stripped):
            where = m.group(2)
            if where == "body":
                cur["request_schema"] = {"type": "object",
                                          "x-swag-ref": m.group(3),
                                          "properties": {}}
            elif where in ("path", "query"):
                cur["params"].append({"name": m.group(1), "in": where,
                                       "required": m.group(4) == "true",
                                       "schema": {"type": m.group(3)}})
        if m := success_re.search(stripped):
            cur["success_code"] = int(m.group(1))
            if m.group(2):
                cur["response_schema"] = {"type": "object",
                                           "x-swag-ref": m.group(2),
                                           "properties": {}}
    if cur:
        out.append(cur)
    seen: set = set()
    uniq = []
    for e in out:
        key = (e["method"], e["path"])
        if key not in seen:
            seen.add(key)
            uniq.append(e)
    return uniq
