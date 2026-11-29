# -*- coding: utf-8 -*-
"""scripts/agentloop_d0_signals.py——阶段 2 D0 难度信号回测（只读库、零 LLM、零 API）。

任务书：docs/工作流-阶段2扩充-令A零API与令B预注册-20261130.md §2.A1
设计真源：docs/设计方案-阶段2扩充-难度路由与依据标签闭环-20261130.md §3

做什么：在现有格上验证哪些零 LLM 信号能分开"循环关漏检"与"循环关全检出"。
  S1 需求子句可溯率（项目级）：需求按 `；;。/\\n` 切子句，每条能锚到索引实体（模块/端点/符号，
     project_index.build_index 现场重建，不落盘）或契约文件（openapi*/swagger*.json、
     REQUIREMENT.md、源码 docstring）的占比。工作区不存在的格记 None 并计数。
  S2 match_requirement kind（module/endpoints/none）——只作辅助（"接口"会蹭到 endpoints）。
  S3 具体度（项目级）：状态码数/子句、英文标识符数/子句、模糊词计数（正确/合理/正常/应该/主要/核心）、字数。
  S4 首 pass 后验（格级）：用例层需求明示占比（test_cases.expected_basis 含"需求明示" ∧ source='ai'
     ÷ ai 用例数，取最低版本脚本=首次生成）；dispute 占比（defect_handoff.load_defects 回放 lane='dispute'
     ÷ 缺陷条数）；端点缺口数（interface_endpoints 注册集 − nodes._endpoint_calls_in_tests，无注册行=None）；
     覆盖率（test_reports.coverage_line 最新）；首轮用例数/失败数。

检出真值（不发明口径，全部照搬现有判读脚本）：
  ab 口径：臂别真源=结算件 arm_loop_enabled（scripts/agentloop_ab_analysis.py）。
  检出判定（scripts/agentloop_1prime_ext_judge.py::detected_of 同款）：js-calc=失败 nodeid 含 clamp；
  go-api-book=失败消息含 delete ∧ want 404；corpus-001/003=g_scores/<label>_t<tid>.json 的
  detection_rate ≥0.2（label 依次尝试 tag / abon|aboff / p1bb / p0a / p0b，只读现成文件，不触发重算）；
  coupon-api 不评分 → truth=None。阶段 0 格另与 phase0_judgment_5.json per_cell 交叉核对。
  给不出真值的格 truth=None 并计数写进报告。

用法（分批/断点：每格算完即写回 d0_signals.json，重跑自动跳过已算格；--fresh 全量重算）：
  python -I scripts/agentloop_d0_signals.py                     # 全流程：格级 S4+真值 → S1-S3 → 扫描 → 报告
  python -I scripts/agentloop_d0_signals.py --stage cells --tags off,p0a --limit 10
  python -I scripts/agentloop_d0_signals.py --stage report      # 只由 json 重出报告
产出：data/reports/agentloop_scale/d0_signals.json + docs/阶段2-D0-难度信号回测-<日期>.md
"""
from __future__ import annotations

import argparse
import collections
import datetime as _dt
import json
import random
import re
import sqlite3
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CELLS = ROOT / "data" / "reports" / "agentloop_scale" / "cells"
DB = ROOT / "data" / "test_agent.db"
OUT = ROOT / "data" / "reports" / "agentloop_scale" / "d0_signals.json"
PHASE0 = ROOT / "data" / "reports" / "agentloop_scale" / "phase0_judgment_5.json"
AB_G2 = ROOT / "data" / "reports" / "agentloop_scale" / "ab_g2_scores.json"
BENCH3_RESULTS = ROOT / "data" / "reports" / "bench3" / "bench3_results.json"
BENCH3_STAGING = ROOT / "data" / "benchmarks" / "staging"
BENCH3_CARDS = BENCH3_STAGING / "healthcards"
HEF_PARQUET = ROOT / "data" / "benchmarks" / "humanevalfix" / "python.parquet"
QUIX = ROOT / "data" / "benchmarks" / "quixbugs" / "QuixBugs-master"
WORKSPACES = ROOT / "data" / "workspaces"

LOOP_OFF_TAGS = ("off", "p0a", "p0b")
LOOP_ON_TAGS = ("on", "p1fl", "p1bb", "v3")        # v3 只用来算"循环救了多少"
DETECT_LINE = 0.2                                  # 1''/阶段 0 判读：detection_rate ≥0.2 = 检出
GATE_ACC, GATE_MAX_HARD_AS_EASY = 0.80, 1          # 设计卡 §3 进闸条件
S4_SIGNALS = ("explicit_share", "dispute_share", "endpoint_gaps", "coverage_line", "n_cases", "n_failed")
S4_DESC = {
    "explicit_share": "用例层需求明示占比",
    "dispute_share": "dispute 占比（load_defects 回放）",
    "endpoint_gaps": "端点缺口数",
    "coverage_line": "覆盖率（最新 test_reports）",
    "n_cases": "首轮用例数",
    "n_failed": "首轮失败数",
}

# ---------------- 需求文本信号（S1/S3） ----------------
SPLIT_RE = re.compile(r"[；;。/\n]")
EN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
PATH_RE = re.compile(r"/[A-Za-z0-9_\-{}.]+(?:/[A-Za-z0-9_\-{}.]+)*")
ZH_RUN_RE = re.compile(r"[\u4e00-\u9fff]{4,}")
CODE_RE = re.compile(r"(?<![0-9])\d{3}(?![0-9])")   # 三位状态码级数字
VAGUE = ("正确", "合理", "正常", "应该", "主要", "核心")
STOP = {"the", "and", "for", "with", "this", "that", "test", "tests", "testing", "should",
        "must", "return", "returns", "value", "values", "when", "not", "all", "any", "each",
        "int", "float", "str", "bool", "list", "dict", "true", "false", "null", "none", "nan",
        "api", "http", "https", "json", "url", "ids", "id", "doc", "docs"}
DOC_PY = re.compile(r'("""|\'\'\')[\s\S]{6,800}?\1')
DOC_C = re.compile(r"/\*[\s\S]{6,800}?\*/")


def _read(p: Path, cap: int = 200_000) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore")[:cap]
    except OSError:
        return ""


def split_clauses(req: str) -> list[str]:
    return [c.strip() for c in SPLIT_RE.split(req or "") if c and len(c.strip()) >= 2]


def _norm_path(p: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", p.strip().lower()).rstrip("/") or "/"


def _path_hits(tok: str, ep_paths: list[str]) -> bool:
    """需求里的路径 token 与索引端点路径对齐：归一化后相等，或一方是另一方的前缀段。"""
    t = _norm_path(tok)
    for ep in ep_paths:
        e = _norm_path(ep)
        if t == e or e.startswith(t + "/") or t.startswith(e + "/"):
            return True
    return False


def _split_name(name: str) -> set[str]:
    parts = re.split(r"[_\-\d]+|(?<=[a-z])(?=[A-Z])", name)
    return {p.lower() for p in parts if len(p) >= 3}


def _entity_words(index: dict) -> tuple[set[str], list[str]]:
    words: set[str] = set()
    for mod, rec in (index.get("modules") or {}).items():
        words |= _split_name(mod)
        for s in rec.get("symbols") or []:
            words |= _split_name(s)
        for f in rec.get("files") or []:
            words |= _split_name(Path(f).stem)
            words |= _split_name(Path(f).parent.name)
    paths = [str(e.get("path") or "") for e in (index.get("endpoints") or [])]
    for p in paths:
        for seg in re.split(r"[/{}]", p):
            if len(seg) >= 3:
                words.add(seg.lower())
    return words, paths


def _contract_text(ws: Path, src_files: list[Path]) -> tuple[str, list[str]]:
    from test_agent.skills.project_index import _walk_spec_files
    parts: list[str] = []
    names: list[str] = []
    for f in _walk_spec_files(ws):
        parts.append(_read(f)); names.append(f.name)
    for f in sorted(ws.rglob("REQUIREMENT.md")):
        if any(seg in f.parts for seg in ("node_modules", ".git", "venv")):
            continue
        parts.append(_read(f)); names.append(str(f.relative_to(ws)))
    docs: list[str] = []
    for f in src_files:
        rx = DOC_PY if f.suffix == ".py" else DOC_C if f.suffix in (".js", ".ts", ".go", ".java") else None
        if rx is None:
            continue
        docs += [m.group(0) for m in rx.finditer(_read(f))]
    if docs:
        parts.append("\n".join(docs)); names.append(f"<docstring×{len(docs)}>")
    return "\n".join(parts).lower(), names


def req_signals(req: str, index: dict | None, ws: Path | None) -> dict:
    """S1/S2/S3。index/ws 为 None → S1/S2 记 None（工作区不存在）。"""
    cls = split_clauses(req)
    # S3 纯文本
    codes = sum(len(CODE_RE.findall(c)) for c in cls)
    idents = sum(len([t for t in EN_RE.findall(c) if t.lower() not in STOP]) for c in cls)
    vague = sum(req.count(v) for v in VAGUE)
    nums = sum(len(re.findall(r"\d+(?:\.\d+)?", c)) for c in cls)
    s3 = {"clauses": len(cls), "codes": codes, "codes_per_clause": round(codes / len(cls), 3) if cls else None,
          "idents": idents, "idents_per_clause": round(idents / len(cls), 3) if cls else None,
          "numbers": nums, "vague": vague, "chars": len(req or "")}
    out: dict = {"s3": s3, "s1": None, "s2": None, "s1_detail": None, "ws_missing": ws is None or index is None}
    if index is None or ws is None or not cls:
        return out
    from test_agent.skills.project_index import match_requirement
    words, ep_paths = _entity_words(index)
    src_files = [Path(ws) / f for mod in (index.get("modules") or {}) for f in (index["modules"][mod].get("files") or [])]
    contract, cnames = _contract_text(Path(ws), src_files)
    per = []
    for c in cls:
        low = c.lower()
        toks = [t.lower() for t in EN_RE.findall(c) if t.lower() not in STOP]
        paths = [p.lower() for p in PATH_RE.findall(c)]
        ent = bool(set(toks) & words) or any(_path_hits(p, ep_paths) for p in paths)
        zh = ZH_RUN_RE.findall(c)
        con = (any(re.search(rf"(?<![a-z0-9_]){re.escape(t)}(?![a-z0-9_])", contract) for t in toks)
               or any(p in contract for p in paths)
               or any(z[i:i + 4] in contract for z in zh for i in range(len(z) - 3)))
        per.append({"clause": c[:40], "entity": ent, "contract": con})
    n = len(cls)
    hit = match_requirement(index, req)
    out["s1"] = round(sum(1 for p in per if p["entity"] or p["contract"]) / n, 3)
    out["s1_entity"] = round(sum(1 for p in per if p["entity"]) / n, 3)
    out["s1_contract"] = round(sum(1 for p in per if p["contract"]) / n, 3)
    out["s1_detail"] = per
    out["s2"] = {"kind": hit.get("kind"), "module": hit.get("module"),
                 "confidence": hit.get("confidence"), "endpoints_n": hit.get("count")}
    out["contract_files"] = cnames[:6]
    out["index_entities"] = {"modules": len(index.get("modules") or {}), "endpoints": len(ep_paths)}
    return out


# ---------------- 库读取 ----------------
def _conn():
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_cells() -> list[dict]:
    out = []
    for p in sorted(CELLS.glob("scale_*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        d["_file"] = p.name
        out.append(d)
    return out


def _g_score_file(key: str, tag: str, tid: int) -> Path | None:
    gd = ROOT / "data" / "corpus" / key / "g_scores"
    labels = [tag, {"on": "abon", "off": "aboff"}.get(tag, tag), "p1bb", "p0a", "p0b"]
    seen = set()
    for lab in labels:
        if lab in seen:
            continue
        seen.add(lab)
        f = gd / f"{lab}_t{tid}.json"
        if f.exists():
            return f
    return None


def truth_of(conn, d: dict) -> dict:
    """检出真值（口径=agentloop_1prime_ext_judge.detected_of；只读现成评分件）。"""
    tid, key, tag = d["task_id"], d["key"], d["tag"]
    if key == "coupon-api":
        return {"detected": None, "reason": "coupon 不评分（现有判读无口径）"}
    if key == "js-calc":
        fails = conn.execute("SELECT nodeid FROM test_case_results WHERE task_id=? AND status='failed'", (tid,)).fetchall()
        return {"detected": any("clamp" in (r[0] or "").lower() for r in fails), "source": "nodeid~clamp"}
    if key == "go-api-book":
        fails = conn.execute("SELECT message FROM test_case_results WHERE task_id=? AND status='failed'", (tid,)).fetchall()
        return {"detected": any("delete" in (r[0] or "").lower() and "want 404" in (r[0] or "").lower() for r in fails),
                "source": "message~delete+want 404"}
    f = _g_score_file(key, tag, tid)
    if f is None:
        return {"detected": None, "reason": "g_scores 评分件缺失（不触发重算）"}
    try:
        sc = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return {"detected": None, "reason": f"评分件损坏 {f.name}"}
    rate = sc.get("detection_rate")
    if rate is None:
        return {"detected": None, "reason": f"评分件无 detection_rate {f.name}"}
    return {"detected": rate >= DETECT_LINE, "detection_rate": rate, "source": f.name,
            "detected_count": sc.get("detected_count"), "defects_real": sc.get("defects_real")}


def s4_of(conn, tid: int, ws: Path | None, lang: str) -> dict:
    from test_agent.skills.defect_handoff import load_defects
    cases = conn.execute(
        "SELECT c.source, c.expected_basis FROM test_cases c JOIN test_scripts s ON s.id=c.script_id "
        "WHERE s.task_id=? AND s.version=(SELECT MIN(version) FROM test_scripts WHERE task_id=?)", (tid, tid)).fetchall()
    ai = [c for c in cases if (c["source"] or "") == "ai"]
    explicit = sum(1 for c in ai if "需求明示" in (c["expected_basis"] or ""))
    # 首 pass＝首个有 generated 结果的轮次（没有则取首个有任何结果的轮次；go 渲染层会把 origin 标成 repo）；
    # 库里零执行行（如"同指纹熔断"格）→ 用例数/失败数记 None，不记 0。
    first = conn.execute("SELECT MIN(round_no) r FROM test_case_results WHERE task_id=? AND origin='generated'", (tid,)).fetchone()
    if first is None or first["r"] is None:
        first = conn.execute("SELECT MIN(round_no) r FROM test_case_results WHERE task_id=?", (tid,)).fetchone()
    r1 = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) n FROM test_case_results WHERE task_id=? AND round_no=? GROUP BY status", (tid, first["r"] if first else -1))} if (first and first["r"] is not None) else {}
    defects = load_defects(conn, tid)
    dispute = sum(1 for x in defects if x.get("lane") == "dispute")
    reg = conn.execute("SELECT method, path FROM interface_endpoints WHERE task_id=?", (tid,)).fetchall()
    gaps = None
    if reg and ws is not None and ws.exists():
        try:
            from test_agent.graph import nodes as _nodes
            reg_set = {f"{r['method'].upper()} {_nodes._norm_ep_path(r['path'])}" for r in reg}
            called = _nodes._endpoint_calls_in_tests(ws, lang)
            gaps = len(reg_set - called)
        except Exception as e:  # noqa: BLE001——如实记异常，不猜
            gaps = None
            reg = [{"err": str(e)[:80]}]
    cov = conn.execute("SELECT coverage_line FROM test_reports WHERE task_id=? ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
    tok = conn.execute("SELECT COALESCE(SUM(prompt_tokens+completion_tokens),0) t FROM llm_calls WHERE task_id=?", (tid,)).fetchone()
    n_cases = sum(r1.values()) if r1 else None
    n_failed = ((r1.get("failed", 0) + r1.get("error", 0)) if r1 else None)
    return {"explicit_n": explicit, "ai_cases": len(ai), "n_cases": n_cases, "n_failed": n_failed,
            "first_round": (first["r"] if first else None),
            "explicit_share": round(explicit / len(ai), 3) if ai else None,
            "n_defects": len(defects), "n_dispute": dispute,
            "dispute_share": round(dispute / len(defects), 3) if defects else None,
            "endpoint_gaps": gaps, "endpoint_registered": len(reg) if reg and "err" not in reg[0] else None,
            "coverage_line": cov["coverage_line"] if cov else None,
            "tokens": tok["t"] if tok else None}


def cell_arm(d: dict) -> str | None:
    if d["tag"] in ("v3",):
        return None   # 结算件无 arm_loop_enabled（任务书归类为循环开，只用于"救了多少"）
    return "on" if d.get("arm_loop_enabled") else "off" if d.get("arm_loop_enabled") is False else None


def stage_cells(args, data: dict) -> None:
    conn = _conn()
    cells = load_cells()
    tags = set(args.tags.split(",")) if args.tags else set(LOOP_OFF_TAGS + LOOP_ON_TAGS)
    todo = [d for d in cells if d["tag"] in tags]
    if args.limit:
        todo = todo[:args.limit]
    done = 0
    for d in todo:
        tid = d["task_id"]
        key = f"{d['tag']}|{tid}"
        if not args.fresh and key in data["cells"] and not args.recompute:
            continue
        row = conn.execute("SELECT t.requirement_text, t.status, p.primary_language FROM test_tasks t "
                           "JOIN projects p ON p.id=t.project_id WHERE t.id=?", (tid,)).fetchone()
        ws = WORKSPACES / f"task_{tid}"
        ws_ok = ws.is_dir()
        t0 = time.time()
        rec = {"file": d["_file"], "tag": d["tag"], "key": d["key"], "idx": d.get("idx"), "tid": tid,
               "arm": cell_arm(d), "status": row["status"] if row else d.get("status"),
               "req_chars": len(row["requirement_text"]) if row else d.get("req_chars"),
               "lang": row["primary_language"] if row else None,
               "ws_exists": ws_ok, "truth": truth_of(conn, d),
               "s4": s4_of(conn, tid, ws if ws_ok else None, row["primary_language"] if row else "python"),
               "four_table_ok": bool((d.get("four_table") or {}).get("ok")),
               "cost_yuan_est": d.get("cost_yuan_est")}
        rec["hard"] = (None if rec["truth"]["detected"] is None else (not rec["truth"]["detected"]))
        rec["miss_rate"] = (None if rec["truth"].get("detection_rate") is None else round(1 - rec["truth"]["detection_rate"], 3))
        data["cells"][key] = rec
        done += 1
        if done % 10 == 0:
            _save(data, args)
            print(f"[cells] {done}/{len(todo)} 已算 ({time.time() - t0:.1f}s/格最后一格)")
    # 交叉核对：阶段 0 判读 per_cell
    pj = json.loads(PHASE0.read_text(encoding="utf-8"))
    x = {"n": 0, "mismatch": []}
    for key_, arms in pj["per_cell"].items():
        for arm, rs in arms.items():
            for r in rs:
                k = f"p0{arm}|{r['tid']}"
                if k in data["cells"]:
                    x["n"] += 1
                    if data["cells"][k]["truth"]["detected"] != r["detected"]:
                        x["mismatch"].append({"k": k, "d0": data["cells"][k]["truth"]["detected"], "phase0": r["detected"]})
    data["xcheck_phase0"] = x
    _save(data, args)
    print(f"[cells] 本批新算 {done} 格；累计 {len(data['cells'])} 格；阶段 0 交叉核对 {x}")


# ---------------- 项目级 S1-S3 ----------------
def _req_of(conn, tid: int) -> str:
    r = conn.execute("SELECT requirement_text FROM test_tasks WHERE id=?", (tid,)).fetchone()
    return (r[0] if r else "") or ""


def _req_label(req: str) -> str:
    return "泛需求39字" if req.startswith("测试项目的核心功能") and len(req) < 60 else \
        "泛需求+大纲" if req.startswith("测试项目的核心功能") else f"项目默认需求({len(req)}字)"


def stage_s13(args, data: dict) -> None:
    from test_agent.skills.project_index import build_index
    conn = _conn()
    groups: dict[tuple, list[dict]] = collections.OrderedDict()
    for c in data["cells"].values():
        if c["arm"] == "off" or (c["tag"] in LOOP_OFF_TAGS):
            groups.setdefault((c["tag"], c["key"]), []).append(c)
    rows = []
    none_cells = 0
    for (tag, key), cs in sorted(groups.items()):
        req = _req_of(conn, cs[0]["tid"])
        tid = cs[0]["tid"]
        ws = WORKSPACES / f"task_{tid}"
        index = None
        if ws.is_dir():
            try:
                index = build_index(ws, [cs[0]["lang"] or "python"])
            except Exception as e:  # noqa: BLE001
                print(f"[s13] build_index 失败 {tag}/{key}/t{tid}: {e}")
                index = None
                ws = None
        sig = req_signals(req, index, ws if ws.is_dir() else None)
        if sig["s1"] is None:
            none_cells += len(cs)
        det = [c for c in cs if c["hard"] is not None]
        rows.append({"tag": tag, "key": key, "tid": tid, "req_label": _req_label(req), "req_chars": len(req),
                     "req_head": req[:60], "n_cells": len(cs), "n_truth": len(det),
                     "detected": sum(1 for c in det if not c["hard"]),
                     "rate_off": round(sum(1 for c in det if not c["hard"]) / len(det), 3) if det else None,
                     "mean_miss_rate": round(statistics.mean(c["miss_rate"] for c in cs if c["miss_rate"] is not None), 3)
                     if any(c["miss_rate"] is not None for c in cs) else None,
                     **sig})
    # ---- bench3 易侧（71 格）：需求按 run_bench3.py 模板重建；工作区不存在 → S1/S2 None，另给 staging 代算 ----
    bench = []
    b_none = 0
    if BENCH3_RESULTS.exists() and not args.skip_bench3:
        bench = bench3_rows()
        b_none = sum(1 for b in bench if b["s1"] is None)
    data["s13"] = {"rows": rows, "s12_none_cells": none_cells, "bench3": bench,
                   "bench3_n": len(bench), "bench3_s12_none": b_none,
                   "bench3_note": "bench3 71 格跑在 TEMP 临时库，workspaces 已不存在 → S1/S2 按规则记 None；"
                                  "需求文本按 run_bench3.py 四模板逐字重建（S3 可算）；s1_staging/s2_staging 为对 "
                                  "data/benchmarks/staging/*/buggy 现场建索引的代算，仅作易侧分布参考，不进闸。"}
    _save(data, args)
    print(f"[s13] 项目级行 {len(rows)}；S1/S2 为 None 的循环关格 {none_cells}；bench3 行 {len(bench)}（None {b_none}）")


def _bench3_items() -> dict[str, dict]:
    """复刻 data/reports/bench3/run_bench3.py 的需求模板（只读），name → {requirement, ws_buggy}。"""
    items: dict[str, dict] = {}
    items["tqdm-bug9"] = {"requirement": "测试 tqdm 进度条格式化函数 format_meter 的行为（速率/剩余时间的 SI 单位格式化与边界）",
                          "ws_buggy": BENCH3_STAGING / "bugsinpy-tqdm-bug9" / "buggy"}
    if BENCH3_CARDS.exists():
        for hc in sorted(BENCH3_CARDS.glob("*.json")):
            card = json.loads(hc.read_text(encoding="utf-8"))
            if card.get("status") != "ok" or card["id"] == "py-tqdm-bug9":
                continue
            mid = card["id"]
            repo = mid[3:].rsplit("-bug", 1)[0]
            sd = BENCH3_STAGING / f"bugsinpy-{repo}-bug{mid.rsplit('-bug', 1)[1]}"
            if not (sd / "buggy").exists():
                continue
            items[mid[3:]] = {"requirement": (f"测试 {repo} 的行为，重点覆盖官方失败用例所在模块"
                                              f"（{card.get('test_file', '')}）的边界与异常路径"), "ws_buggy": sd / "buggy"}
    if HEF_PARQUET.exists():
        import pandas as pd
        df = pd.read_parquet(HEF_PARQUET)
        for _, row in df.head(30).iterrows():
            tid = row["task_id"].replace("/", "_")
            ep = row["entry_point"]
            items[tid] = {"requirement": f"测试函数 {ep} 的行为。需求描述：{row['docstring']}",
                          "ws_buggy": BENCH3_STAGING / f"hef-{tid}" / "buggy"}
    if QUIX.exists():
        for f in sorted((QUIX / "python_programs").glob("*.py")):
            if f.stem.startswith("_") or f.name.endswith("_test.py"):
                continue
            txt = f.read_text(encoding="utf-8", errors="replace")
            if "import node" in txt or "from ." in txt or f.stem == "node":
                continue
            if not (QUIX / "correct_python_programs" / f.name).exists():
                continue
            doc = txt.split('"""')[1] if '"""' in txt else f.stem
            items[f.stem] = {"requirement": f"测试函数 {f.stem} 的行为。程序说明：{doc.strip()[:400]}",
                             "ws_buggy": BENCH3_STAGING / f"quix-{f.stem}" / "buggy"}
    return items


def bench3_rows() -> list[dict]:
    from test_agent.skills.project_index import build_index
    res = json.loads(BENCH3_RESULTS.read_text(encoding="utf-8"))
    base = {}
    for r in res:
        nm = re.sub(r"(__r\d+|@.*)$", "", r["name"])
        base.setdefault(nm, {"name": nm, "bench": r["bench"], "rounds": 0, "grades": []})
        base[nm]["rounds"] += 1
        base[nm]["grades"].append(r["grade"])
    items = _bench3_items()
    rows = []
    for nm, b in sorted(base.items()):
        it = items.get(nm)
        if it is None:
            rows.append({"name": nm, "bench": b["bench"], "s1": None, "s2": None, "s3": None, "req": None,
                         "grade": "需求不可重建"})
            continue
        grades = [g for g in b["grades"] if g in ("detected", "not_detected")]
        grade = "detected" if grades and all(g == "detected" for g in grades) else \
            "not_detected" if grades and all(g == "not_detected" for g in grades) else "mixed"
        sig = req_signals(it["requirement"], None, None)      # 工作区不存在 → S1/S2 None（规则）
        prox = {"s1_staging": None, "s2_staging": None}
        if it["ws_buggy"].is_dir():
            try:
                idx = build_index(it["ws_buggy"], ["python"])
                ps = req_signals(it["requirement"], idx, it["ws_buggy"])
                prox = {"s1_staging": ps["s1"], "s1_entity_staging": ps.get("s1_entity"),
                        "s1_contract_staging": ps.get("s1_contract"),
                        "s2_staging": (ps.get("s2") or {}).get("kind")}
            except Exception as e:  # noqa: BLE001
                prox = {"s1_staging": None, "s2_staging": None, "staging_err": str(e)[:60]}
        rows.append({"name": nm, "bench": b["bench"], "req": it["requirement"][:120], "grade": grade,
                     "rounds": b["rounds"], "s1": sig["s1"], "s2": sig["s2"], "s3": sig["s3"], **prox})
    return rows


# ---------------- S4 格级扫描 ----------------
def _boot_acc(xs: list[tuple[float, bool]], rule, n_boot: int) -> list[float]:
    rng = random.Random(0)
    accs = []
    for _ in range(n_boot):
        s = [xs[rng.randrange(len(xs))] for _ in xs]
        accs.append(sum(1 for v, h in s if rule(v) == h) / len(s))
    accs.sort()
    return [round(accs[int(0.025 * n_boot)], 3), round(accs[int(0.975 * n_boot)], 3)]


def _auc(xs: list[tuple[float, bool]]) -> float | None:
    """P(难格信号值 < 易格信号值)（并列记 0.5）：<0.5 表示难格信号偏低。"""
    hard = [v for v, h in xs if h]
    easy = [v for v, h in xs if not h]
    if not hard or not easy:
        return None
    s = 0.0
    for a in hard:
        for b in easy:
            s += 1.0 if a < b else 0.5 if a == b else 0.0
    return round(s / (len(hard) * len(easy)), 3)


def _eval(xs, pred) -> dict:
    acc = sum(1 for v, h in xs if pred(v) == h) / len(xs)
    return {"acc": round(acc, 3), "hard_as_easy": sum(1 for v, h in xs if h and not pred(v)),
            "easy_as_hard": sum(1 for v, h in xs if (not h) and pred(v))}


def scan_univariate(cells: list[dict], sig: str, n_boot: int) -> dict | None:
    xs = [(float(c["s4"][sig]), c["hard"]) for c in cells
          if c["s4"].get(sig) is not None and c["hard"] is not None]
    if len(xs) < 10:
        return {"signal": sig, "n": len(xs), "note": "样本<10 或全 None，不扫描"}
    vals = sorted(set(v for v, _ in xs))
    best = None
    for direction in ("<", ">"):
        for i in range(len(vals) - 1):
            t = (vals[i] + vals[i + 1]) / 2
            rule = (lambda v, t=t: v < t) if direction == "<" else (lambda v, t=t: v > t)
            ev = _eval(xs, rule)
            cand = {"signal": sig, "direction": direction, "threshold": round(t, 4), **ev,
                    "rule": f"{sig} {direction} {round(t, 4)} → 难"}
            k = (ev["hard_as_easy"], -ev["acc"])
            if best is None or k < best[0]:
                best = (k, cand, rule)
    cand, rule = best[1], best[2]
    n_hard = sum(1 for _, h in xs if h)
    return {**cand, "n": len(xs), "n_hard": n_hard, "baseline_all_hard": round(n_hard / len(xs), 3),
            "auc_hard_lt_easy": _auc(xs), "acc_CI95": _boot_acc(xs, rule, n_boot),
            "ci_note": "阈值固定在选中值后重抽样的准确率 CI（阈值选择本身未入 CI，偏乐观）",
            "min": vals[0], "max": vals[-1],
            "hard_mean": round(statistics.mean(v for v, h in xs if h), 3),
            "easy_mean": round(statistics.mean(v for v, h in xs if not h), 3)}


def _pred_hard(cand: dict, s4v: dict) -> bool:
    """按候选规则（单变量或两两组合）判难。"""
    def one(sig, op, val):
        return s4v[sig] < val if op == "<" else s4v[sig] > val
    if cand["kind"] == "单变量":
        return one(cand["signal"], cand["direction"], cand["threshold"])
    conds = []
    for r in cand["rules"]:
        m = re.match(r"(\w+) ([<>]) ([\d.]+) → 难", r)
        conds.append(one(m.group(1), m.group(2), float(m.group(3))))
    return all(conds) if cand["combine"] == "AND" else any(conds)


def _flagged(cand: dict, cells: list[dict], want_hard: bool) -> list[dict]:
    """被规则判难但真值易（want_hard=False）/ 判易但真值难（want_hard=True）的格。"""
    out = []
    for c in cells:
        try:
            p = _pred_hard(cand, c["s4"])
        except (KeyError, TypeError):
            continue
        if (c["hard"] is want_hard) and (p is not want_hard):
            out.append({"tag": c["tag"], "key": c["key"], "tid": c["tid"]})
    return out


def stage_s4(args, data: dict) -> None:
    n_boot = args.n_boot
    off = [c for c in data["cells"].values()
           if (c["arm"] == "off") and c["hard"] is not None]
    all_off = [c for c in data["cells"].values() if c["arm"] == "off"]
    none_truth = [c for c in all_off if c["hard"] is None]
    uni = {sig: scan_univariate(off, sig, n_boot) for sig in S4_SIGNALS}
    # 两两组合：各信号取单变量最优规则，OR（任一判难）/AND（同判难）
    pairs = []
    usable = [s for s in S4_SIGNALS if uni[s] and "rule" in uni[s]]

    def _mk(sig, u):
        return (lambda s4, t=u["threshold"]: s4[sig] < t) if u["direction"] == "<" else (lambda s4, t=u["threshold"]: s4[sig] > t)

    for i, a in enumerate(usable):
        for b in usable[i + 1:]:
            xs = [(c["s4"], c["hard"]) for c in off if c["s4"].get(a) is not None and c["s4"].get(b) is not None]
            if len(xs) < 10:
                continue
            pa, pb = _mk(a, uni[a]), _mk(b, uni[b])
            for name, rule in (("OR", lambda s4: pa(s4) or pb(s4)), ("AND", lambda s4: pa(s4) and pb(s4))):
                ev = _eval(xs, rule)
                accs = []
                rng = random.Random(0)
                for _ in range(n_boot):
                    s = [xs[rng.randrange(len(xs))] for _ in xs]
                    accs.append(sum(1 for s4, h in s if rule(s4) == h) / len(s))
                accs.sort()
                pairs.append({"pair": f"{a}+{b}", "combine": name, "n": len(xs), **ev,
                              "rules": [uni[a]["rule"], uni[b]["rule"]],
                              "acc_CI95": [round(accs[int(0.025 * n_boot)], 3), round(accs[int(0.975 * n_boot)], 3)]})
    pairs.sort(key=lambda p: (p["hard_as_easy"], -p["acc"]))
    # ---- 进闸判定 ----
    cands = [dict(u, kind="单变量") for u in uni.values() if u and "rule" in u and u["acc"] >= GATE_ACC and u["hard_as_easy"] <= GATE_MAX_HARD_AS_EASY]
    cands += [dict(p, kind="两两组合", rule=p["rules"]) for p in pairs if p["acc"] >= GATE_ACC and p["hard_as_easy"] <= GATE_MAX_HARD_AS_EASY]
    cands.sort(key=lambda c: (-c["acc"], c["easy_as_hard"]))
    gate2 = {"rule": f"准确率≥{GATE_ACC} 且 难判易≤{GATE_MAX_HARD_AS_EASY}", "passed": bool(cands),
             "chosen": cands[0] if cands else None, "n_candidates": len(cands),
             "threshold": (None if not cands else
                           ({cands[0]["signal"]: {"op": cands[0]["direction"], "value": cands[0]["threshold"]}}
                            if cands[0]["kind"] == "单变量" else
                            {"combine": cands[0]["combine"], "rules": cands[0]["rules"]}))}
    if cands:
        gate2["chosen_easy_flagged_hard"] = _flagged(cands[0], off, want_hard=False)
        gate2["chosen_hard_flagged_easy"] = _flagged(cands[0], off, want_hard=True)
    data["s4"] = {"n_off_truth": len(off), "n_hard": sum(1 for c in off if c["hard"]),
                  "truth_none": [{"tid": c["tid"], "tag": c["tag"], "key": c["key"], "reason": c["truth"].get("reason")} for c in none_truth],
                  "univariate": uni, "pairs": pairs, "gate2": gate2, "n_boot": n_boot,
                  "enough": len(off) >= 30}
    _save(data, args)
    print(f"[s4] 循环关有真值格 {len(off)}（难 {data['s4']['n_hard']}）；真值 None {len(none_truth)}；进闸候选 {len(cands)}")


# ---------------- 闸 1 方向核对 + 报告 ----------------
def gate1_check(data: dict) -> dict:
    rows = data["s13"]["rows"]
    vague_rows = [r for r in rows if r["req_label"] == "泛需求39字" and r["rate_off"] is not None]
    if not vague_rows:
        return {"note": "无泛需求项目级行"}
    hard_rows = [r for r in vague_rows if r["rate_off"] < 0.8]
    easy_rows = [r for r in vague_rows if r["rate_off"] >= 0.8]
    out = {"rows": [{k: r[k] for k in ("tag", "key", "rate_off", "s1", "s1_entity", "s1_contract", "s2", "s3")} for r in vague_rows],
           "hard_projects": sorted({r["key"] for r in hard_rows}), "easy_projects": sorted({r["key"] for r in easy_rows}),
           "n_projects": len({r["key"] for r in vague_rows})}
    for sig in ("s1", "s1_entity"):
        vals = {r["key"]: r[sig] for r in vague_rows if r[sig] is not None}
        if len(vals) >= 2 and out["hard_projects"]:
            hmin = min(vals[k] for k in out["hard_projects"] if k in vals) if any(k in vals for k in out["hard_projects"]) else None
            emin = min((vals[k] for k in vals if k not in out["hard_projects"]), default=None)
            out[sig] = {"hard_min": hmin, "easy_min": emin, "direction_ok": (hmin is not None and emin is not None and hmin < emin)}
        else:
            out[sig] = {"direction_ok": None}
    s3v = {r["key"]: r["s3"]["vague"] for r in vague_rows}
    out["s3_vague"] = s3v
    return out


def _fmt(v, pct=False):
    if v is None:
        return "—"
    return f"{v:.0%}" if pct else str(v)


def write_report(args, data: dict) -> Path:
    g1 = gate1_check(data)
    data["gate1"] = g1
    s4 = data["s4"]
    s13 = data["s13"]
    off_cells = [c for c in data["cells"].values() if c["arm"] == "off"]
    on_cells = [c for c in data["cells"].values() if c["arm"] == "on" or c["tag"] == "v3"]
    # 循环救了多少：按 (key, req_chars) 配对
    rescued = collections.OrderedDict()
    for c in data["cells"].values():
        if c["hard"] is None:
            continue
        grp = rescued.setdefault((c["key"], c["req_chars"], c["tag"] in LOOP_OFF_TAGS), {"n": 0, "miss": 0, "det": 0})
        grp["n"] += 1; grp["miss"] += 1 if c["hard"] else 0; grp["det"] += 0 if c["hard"] else 1
    L = []
    L.append(f"# 阶段 2 · D0 难度信号回测报告（{_dt.date.today().isoformat()}，只读库、零 API）\n")
    L.append("> 任务书：docs/工作流-阶段2扩充-令A零API与令B预注册-20261130.md §2.A1；设计真源：docs/设计方案-阶段2扩充-难度路由与依据标签闭环-20261130.md §3。  ")
    L.append("> 脚本：`scripts/agentloop_d0_signals.py`（零 LLM：不引用任何聊天/模型客户端模块）；数据：`data/reports/agentloop_scale/d0_signals.json`。  ")
    L.append("> 难＝循环关（固定流程）会漏检的格；检出真值全部照搬现有判读口径（ab 臂别真源 / 1''-ext R1 `detection_rate≥0.2` / 阶段 0 判读 / g_scores），未发明新口径。\n")
    L.append("## 0. 一屏结论\n")
    ch = s4["gate2"]["chosen"]
    L.append(f"- **可用真值格**：循环关 {s4['n_off_truth']} 格（难 {s4['n_hard']}／易 {s4['n_off_truth']-s4['n_hard']}）"
             f"{'，≥30 足以扫描' if s4['enough'] else '，<30 **不足以定阈值**'}；真值 None {len(s4['truth_none'])} 格（见 §1）。")
    L.append(f"- **S4（闸 2）**：" + (f"有候选：{ch['kind']} `{ch['rule']}`，准确率 {ch['acc']}（CI95 {ch['acc_CI95']}），难判易 {ch['hard_as_easy']} 格，易判难 {ch['easy_as_hard']} 格 → **进闸 2（方向性）**，起始阈值见 §3/§5；注意难格全为 corpus-001 且同批选阈。"
             if ch else f"**负结果：无信号/组合达到 准确率≥{GATE_ACC} ∧ 难判易≤{GATE_MAX_HARD_AS_EASY} → S4 不进闸，A5 阈值留 None**（各信号最优见 §3）。"))
    ok1 = [g1[s]["direction_ok"] for s in ("s1", "s1_entity") if g1.get(s, {}).get("direction_ok") is not None]
    L.append(f"- **S1/S3（闸 1）**：泛需求项目级方向核对——难项目 {g1['hard_projects']}，易项目 {g1['easy_projects']}（n={g1['n_projects']} 项目）："
             f"S1 方向{'一致' if ok1 and all(ok1) else '不一致' if ok1 else '无法核'}（S1 难min {g1.get('s1', {}).get('hard_min')} vs 易min {g1.get('s1', {}).get('easy_min')}）。"
             "同一项目内需求逐字相同 → 闸 1 只能分项目不能分格，**任何进闸结论只标注「方向性」**。")
    L.append(f"- **S1/S2 为 None 的格**：循环关 {s13['s12_none_cells']} 格（工作区缺失）；bench3 {s13['bench3_s12_none']}/{s13['bench3_n']} 格（TEMP 工作区已不存在，另给 staging 代算）。\n")

    L.append("## 1. 数据格与真值\n")
    by_tag = collections.Counter((c["tag"], c["arm"]) for c in data["cells"].values())
    L.append("| tag | 臂(arm_loop_enabled) | 格数 |\n|---|---|---|")
    for (tag, arm), n in sorted(by_tag.items()):
        L.append(f"| {tag} | {arm} | {n} |")
    L.append(f"\n真值 None 的循环关格 {len(s4['truth_none'])}：")
    rs = collections.Counter((t["key"], t["reason"]) for t in s4["truth_none"])
    for (k, r), n in sorted(rs.items()):
        L.append(f"- {k}：{n} 格——{r}")
    L.append(f"\n阶段 0 判读交叉核对（phase0_judgment_5.json per_cell vs 本脚本 g_scores 直读）：{data['xcheck_phase0']['n']} 格，不一致 {len(data['xcheck_phase0']['mismatch'])}。")
    if data["xcheck_phase0"]["mismatch"]:
        L.append(f"- 不一致明细：{data['xcheck_phase0']['mismatch']}")
    L.append("\n注：`scale_isol_*`(4) 与 `scale_v3rt_*`(2) 不在任务书格清单内，未纳入；v3 45 格结算件无 arm_loop_enabled，按任务书归循环开、只用于「循环救了多少」。\n")

    L.append("### 1b. 循环救了多少（按 项目×需求 配对；检出=现有口径）\n")
    L.append("| 项目 | 需求字数 | 循环关 检出/n (率) | 循环开 检出/n (率) | 开−关 |\n|---|---|---|---|---|")
    keys = sorted({(k, n) for k, n, _ in rescued})
    for k, n in keys:
        o = rescued.get((k, n, True), {"det": 0, "n": 0}); on = rescued.get((k, n, False), {"det": 0, "n": 0})
        ro = round(o["det"] / o["n"], 2) if o["n"] else None; rn = round(on["det"] / on["n"], 2) if on["n"] else None
        L.append(f"| {k} | {n} | {o['det']}/{o['n']} ({_fmt(ro, True)}) | {on['det']}/{on['n']} ({_fmt(rn, True)}) | {_fmt(round(rn-ro, 2) if ro is not None and rn is not None else None)} |")

    L.append("\n## 2. 表一：S1–S3 项目级（循环关格；描述性）\n")
    L.append("| tag | 项目 | 需求 | 格 | 检出率(关) | S1 可溯率 | S1 实体 | S1 契约 | S2 kind | 子句 | 状态码/子句 | 标识符/子句 | 模糊词 | 字数 |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in s13["rows"]:
        L.append(f"| {r['tag']} | {r['key']} | {r['req_label']} | {r['n_cells']} | {_fmt(r['rate_off'], True)} | {_fmt(r['s1'])} | {_fmt(r.get('s1_entity'))} | {_fmt(r.get('s1_contract'))} | "
                 f"{(r['s2'] or {}).get('kind') if r['s2'] else '—'} | {r['s3']['clauses']} | {r['s3']['codes_per_clause']} | {r['s3']['idents_per_clause']} | {r['s3']['vague']} | {r['s3']['chars']} |")
    L.append("\n口径：S1=按 `；;。/\\n` 切子句，每条能锚到索引实体（模块/符号/文件名/端点路径段，`project_index.build_index` 现场重建）或契约文件（openapi*/swagger*.json、REQUIREMENT.md、源码 docstring：英文词边界命中 / 路径子串 / 中文 4-gram）的占比。"
             "S2 泛需求里「接口」蹭到 endpoints 属已知（nodes.py `match_requirement` 第 3 层），只作辅助。\n")
    b = [x for x in s13["bench3"] if x.get("s3")]
    if b:
        def q(vals):
            vals = sorted(v for v in vals if v is not None)
            if not vals:
                return "—"
            return f"min {vals[0]} / P25 {vals[len(vals)//4]} / 中位 {statistics.median(vals)} / P75 {vals[3*len(vals)//4]} / max {vals[-1]}"
        L.append(f"### 2b. bench3 易侧（bench3_results.json 全部 base 格 {s13['bench3_n']} 个，含 @D py38 扩量；bench3 报告口径 71 格）——TEMP 工作区不存在：S1/S2 规则记 None；S3 可算；S1 另给 staging 代算\n")
        L.append("| 分组 | 格 | 状态码/子句 | 标识符/子句 | 模糊词 | 字数 | S1 代算(staging) | S2 代算 |\n|---|---|---|---|---|---|---|---|")
        for lab, sel in (("全部", lambda x: True), ("grade=detected", lambda x: x["grade"] == "detected"),
                         ("grade=not_detected", lambda x: x["grade"] == "not_detected")):
            g = [x for x in b if sel(x)]
            if not g:
                continue
            L.append(f"| {lab} | {len(g)} | {q(x['s3']['codes_per_clause'] for x in g)} | {q(x['s3']['idents_per_clause'] for x in g)} | "
                     f"{q(x['s3']['vague'] for x in g)} | {q(x['s3']['chars'] for x in g)} | {q(x.get('s1_staging') for x in g)} | "
                     f"{dict(collections.Counter(x.get('s2_staging') for x in g))} |")
        L.append("\n逐格明细见 d0_signals.json `s13.bench3`。\n")

    L.append(f"## 3. 表二：S4 格级单变量阈值扫描（循环关有真值格 n={s4['n_off_truth']}，难 {s4['n_hard']}；bootstrap {s4['n_boot']} 次重抽样 95% CI）\n")
    L.append("| 信号 | n | 难均值 | 易均值 | AUC(难<易) | 最优规则 | 准确率 | 准确率 CI95 | 难判易 | 易判难 | 基线(全判难) |\n|---|---|---|---|---|---|---|---|---|---|---|")
    for sig, u in s4["univariate"].items():
        if not u:
            L.append(f"| {sig} | 0 | — | — | — | — | — | — | — | — | — |")
        elif "rule" not in u:
            L.append(f"| {S4_DESC[sig]} ({sig}) | {u['n']} | — | — | — | {u.get('note', '不可扫描')} | — | — | — | — | — |")
        else:
            L.append(f"| {S4_DESC[sig]} ({sig}) | {u['n']} | {u['hard_mean']} | {u['easy_mean']} | {u['auc_hard_lt_easy']} | `{u['rule']}` | {u['acc']} | {u['acc_CI95']} | **{u['hard_as_easy']}** | {u['easy_as_hard']} | {u['baseline_all_hard']} |")
    L.append("\n最优规则按（难判易最少 → 准确率最高）选；CI 为阈值固定后的重抽样，偏乐观。AUC<0.5 表示难格信号偏低。\n")

    L.append("## 4. 表三：S4 两两组合（各信号取表二最优规则；OR=任一判难，AND=同判难；按 难判易→准确率 排序）\n")
    L.append("| 组合 | 方式 | n | 准确率 | CI95 | 难判易 | 易判难 | 规则 |\n|---|---|---|---|---|---|---|---|")
    for p in s4["pairs"][:30]:
        L.append(f"| {p['pair']} | {p['combine']} | {p['n']} | {p['acc']} | {p['acc_CI95']} | **{p['hard_as_easy']}** | {p['easy_as_hard']} | {' ; '.join(p['rules'])} |")
    if len(s4["pairs"]) > 30:
        L.append(f"\n（共 {len(s4['pairs'])} 条，只列前 30；全部见 json `s4.pairs`）")
    L.append("\n注：设计卡 §4.1 闸 2 原定方向为 需求明示占比低 / dispute **高** / 覆盖率**低** / 端点缺口>0 → 难；本批数据里 dispute 与覆盖率的经验方向与之**相反**（难格 dispute=0、覆盖率≈1.0），`n_failed` 不在设计卡闸 2 信号表内（任务书 S4 清单含它）。进闸候选依赖这两点，A5 取用时需标注。")

    L.append("\n### 3b. 循环关逐格 S4 与真值\n")
    L.append("| tag | 项目 | tid | 难 | 检出率 | 需求明示占比 | dispute 占比 | 端点缺口 | 覆盖率 | 用例 | 失败 | 字数 |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
    for c in sorted(off_cells, key=lambda c: (c["key"], c["tag"], c["tid"])):
        s = c["s4"]
        L.append(f"| {c['tag']} | {c['key']} | {c['tid']} | {_fmt(c['hard'])} | {_fmt(c['truth'].get('detection_rate'))} | {_fmt(s['explicit_share'])} | {_fmt(s['dispute_share'])} | {_fmt(s['endpoint_gaps'])} | {_fmt(s['coverage_line'])} | {s['n_cases']} | {s['n_failed']} | {c['req_chars']} |")

    L.append("\n## 5. 进闸结论（逐信号）\n")
    L.append("| 信号 | 结论 | 起始阈值 | 依据 |\n|---|---|---|---|")
    ch = s4["gate2"]["chosen"]
    for sig, u in s4["univariate"].items():
        if u and "rule" in u:
            qual = u["acc"] >= GATE_ACC and u["hard_as_easy"] <= GATE_MAX_HARD_AS_EASY
            is_chosen = bool(ch and ch["kind"] == "单变量" and ch["signal"] == sig)
            if is_chosen:
                L.append(f"| S4 {sig} | **进闸 2（选用）** | {u['threshold']}（{u['direction']}） | 准确率 {u['acc']} ≥{GATE_ACC} ∧ 难判易 {u['hard_as_easy']} ≤{GATE_MAX_HARD_AS_EASY} |")
            elif qual:
                L.append(f"| S4 {sig} | 达标（候选，未选用） | {u['threshold']}（{u['direction']}） | 准确率 {u['acc']}，难判易 {u['hard_as_easy']}，易判难 {u['easy_as_hard']}；AUC {u['auc_hard_lt_easy']} |")
            else:
                why = f"准确率 {u['acc']}{'<' if u['acc'] < GATE_ACC else '≥'}{GATE_ACC}；难判易 {u['hard_as_easy']}{'>' if u['hard_as_easy'] > GATE_MAX_HARD_AS_EASY else '≤'}{GATE_MAX_HARD_AS_EASY}；AUC {u['auc_hard_lt_easy']}"
                L.append(f"| S4 {sig} | 不进 | None | {why} |")
        else:
            L.append(f"| S4 {sig} | 不进 | None | {u.get('note') if u else '无数据'} |")
    for p in s4["pairs"]:
        if not (p["acc"] >= GATE_ACC and p["hard_as_easy"] <= GATE_MAX_HARD_AS_EASY):
            continue
        is_chosen = bool(ch and ch["kind"] == "两两组合" and ch["pair"] == p["pair"] and ch["combine"] == p["combine"])
        L.append(f"| S4 组合 {p['pair']}({p['combine']}) | {'**进闸 2（选用）**' if is_chosen else '达标（候选，未选用）'} | {' ; '.join(p['rules'])} | 准确率 {p['acc']}（CI95 {p['acc_CI95']}），难判易 {p['hard_as_easy']}，易判难 {p['easy_as_hard']} |")
    s1r = g1.get("s1", {})
    s1e = g1.get("s1_entity", {})
    s1_cell = (f"难min {s1r.get('hard_min')} / 易min {s1r.get('easy_min')}（n={g1['n_projects']} 项目，不定阈值）"
               if s1r.get("direction_ok") is not None else "None")
    L.append(f"| S1 可溯率 | {'进闸 1（方向性）' if s1r.get('direction_ok') else '不进'} | {s1_cell} | "
             f"泛需求下难项目 {g1['hard_projects']} S1 须为最低：{'是' if s1r.get('direction_ok') else '否'}；泛需求 5 项目 S1 全为 0（难易同值），而项目默认需求 S1 0.96~1.0——S1 能识别「泛需求」本身，但泛需求下分不出难易；S1 在同一需求下只随项目索引变化（分项目不分格） |")
    L.append(f"| S1 实体锚 | {'进闸 1（方向性）' if s1e.get('direction_ok') else '不进'} | None | 难min {s1e.get('hard_min')} / 易min {s1e.get('easy_min')} |")
    s2k = collections.Counter((r['s2'] or {}).get('kind') if r['s2'] else None for r in g1['rows'])
    L.append(f"| S2 kind | 不进 | None | 泛需求项目 S2 分布 {dict(s2k)}：有端点索引的项目蹭 endpoints、无端点的落 none——与难易无关（设计卡 §3 原注：单独不可信） |")
    L.append(f"| S3 具体度 | 不进 | None | 泛需求文本 5 项目逐字相同 → S3 全同（模糊词 {g1.get('s3_vague')}），分不开难易；项目默认需求（js/coupon/corpus-003）S3 高但全为易侧，无难例可对照 |")
    L.append("\n**A5 闸表起始值**：" + ("闸 2 按上表「进闸 2（选用）」行取起始阈值——**方向性**（难格全为单项目 corpus-001、同批选阈；所选规则的经验方向见 §4 注，与设计卡 §4.1 闸表不一定一致），令 B 预注册 R3/R4 验证不过则回落 None；闸 1 阈值留 None（恒判「难」=宁多开不漏检）。" if s4["gate2"]["chosen"] else "**全部留 None**（闸 1 恒判「难」＝退化成全程开循环；闸 2 无可用后验信号 → 按 A5 保守回落）。"))
    if s4["gate2"].get("chosen_easy_flagged_hard"):
        L.append(f"\n选用规则判难但真值易的格（易判难，{len(s4['gate2']['chosen_easy_flagged_hard'])} 个）：{s4['gate2']['chosen_easy_flagged_hard']}；判易但真值难：{s4['gate2']['chosen_hard_flagged_easy']}。")

    L.append("\n## 6. 诚实边界\n")
    L.append("- 同项目需求逐字相同：S1–S3 只能分项目不能分格；难例基本来自 corpus-001（泛需求）一个项目，闸 1 的\"方向\"n=1 难项目，不可外推。")
    L.append("- S4 阈值在同一批格上选又评（CI 偏乐观）；循环关格 n=" + str(s4["n_off_truth"]) + "，其中难格 " + str(s4["n_hard"]) + "。")
    L.append("- coupon-api 无评分口径 → 真值 None；端点缺口：本批格 `interface_endpoints` 无注册行 → 信号全 None（闸 2 该项无数据）。")
    L.append("- 循环关格里 3 个「同指纹熔断」格（2787/2791/2792）库里零执行行：真值按现有口径取工作区评分件（与阶段 0 判读一致），但其 S4 用例数/失败数记 None、覆盖率 None。")
    L.append("- 难格 7 个全部来自 corpus-001（泛需求/泛需求+大纲）一个项目；S4 任何「分对」都等价于「认出 corpus-001」，不能外推到其他项目的难格。")
    L.append("- bench3 71 格：TEMP 工作区已不存在，S1/S2 按规则记 None；staging 代算只作易侧分布参考。")
    L.append("- 本报告只读生产库（mode=ro），未调 LLM、未跑格、未写库；索引用 build_index 现场重建不落盘。")
    path = Path(args.report) if args.report else ROOT / "docs" / f"阶段2-D0-难度信号回测-{_dt.date.today():%Y%m%d}.md"
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    data["report_path"] = str(path.relative_to(ROOT)).replace("\\", "/")
    _save(data, args)
    print("[report] written", path)
    return path


def _save(data: dict, args) -> None:
    if args.out:
        Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all", choices=["all", "cells", "s13", "s4", "report"])
    ap.add_argument("--tags", default="", help="只算这些 tag（逗号分隔），如 off,p0a")
    ap.add_argument("--limit", type=int, default=0, help="本批最多算多少格（分批）")
    ap.add_argument("--fresh", action="store_true", help="忽略已有结果全量重算")
    ap.add_argument("--recompute", action="store_true", help="重算选中格（覆盖）")
    ap.add_argument("--n-boot", type=int, default=5000)
    ap.add_argument("--skip-bench3", action="store_true")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--report", default="")
    args = ap.parse_args()
    p = Path(args.out)
    data = json.loads(p.read_text(encoding="utf-8")) if (p.exists() and not args.fresh) else {}
    data.setdefault("cells", {})
    data["generated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    data["meta"] = {"detect_line": DETECT_LINE, "gate_acc": GATE_ACC, "gate_max_hard_as_easy": GATE_MAX_HARD_AS_EASY,
                    "loop_off_tags": LOOP_OFF_TAGS, "loop_on_tags": LOOP_ON_TAGS, "db": str(DB.relative_to(ROOT)) + " (mode=ro)"}
    t0 = time.time()
    if args.stage in ("all", "cells"):
        stage_cells(args, data)
    if args.stage in ("all", "s13"):
        stage_s13(args, data)
    if args.stage in ("all", "s4"):
        stage_s4(args, data)
    if args.stage in ("all", "report"):
        write_report(args, data)
    print(f"[done] stage={args.stage} 耗时 {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
