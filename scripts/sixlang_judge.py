# -*- coding: utf-8 -*-
"""R1b 六语言默认态回归判读器（预注册卡 §3 判据冻结，2026-12-02；不许现场改）。

读 data/reports/sixlang_default/cells/*.json + 生产库，对冻结判据逐条判，
输出 data/reports/sixlang_default/sixlang_judgment.{json,md}。
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CELLS = ROOT / "data" / "reports" / "sixlang_default" / "cells"
OUT_JSON = ROOT / "data" / "reports" / "sixlang_default" / "sixlang_judgment.json"
OUT_MD = ROOT / "data" / "reports" / "sixlang_default" / "sixlang_judgment.md"

# 11-18 n=3 基线（tok mean）与 ×2.0 硬闸；js/go 另有 R1 面板新默认直值
BASELINE = {"python": 16149, "javascript": 12974, "typescript": 12864,
            "java": 20611, "go": 16793, "php": 23954}
PANEL_NEW = {"javascript": 16565, "go": 20641}
LANGS = ["python", "javascript", "typescript", "java", "go", "php"]
DEFECT_PROJECTS = {"javascript", "typescript", "go"}   # 植入缺陷项目：上报=真检出
N_PER_LANG = 3


def classify(stop: str) -> str:
    if stop.startswith("疑似产品缺陷"):
        return "defect_reported"
    if stop.startswith("预期存疑"):
        return "dispute"
    if stop.startswith("达标"):
        return "done_pass"
    return f"other:{stop[:24]}"


def main() -> int:
    recs = {}
    for f in sorted(CELLS.glob("cell_*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        recs[(rec["lang"], rec["rep"])] = rec

    missing = [(l, r) for l in LANGS for r in (1, 2, 3) if (l, r) not in recs]
    res: dict = {"criteria": "docs/任务卡-R1b-六语言默认态回归半段-20261202.md §3（冻结）",
                 "missing_cells": [f"{l}#{r}" for l, r in missing], "langs": {}}
    fails: list[str] = []

    if missing:
        fails.append(f"完成率不足：缺 {res['missing_cells']}")

    all_cells = []
    for lang in LANGS:
        items = [recs[(lang, r)] for r in (1, 2, 3) if (lang, r) in recs]
        cls = [classify(x["metrics"].get("stop") or "") for x in items]
        legal = [x["status"] in ("done", "failed") for x in items]
        toks = [x["metrics"]["tokens"] for x in items]
        covs = [x["metrics"].get("coverage") for x in items]
        gate2 = BASELINE[lang] * 2.0
        over = [(x["lang"], x["rep"], t) for x, t in zip(items, toks) if t > gate2]
        entry = {
            "tids": [x["task_id"] for x in items],
            "legal_all": all(legal) and len(items) == N_PER_LANG,
            "class": cls,
            "defect": cls.count("defect_reported"),
            "dispute": cls.count("dispute"),
            "done_pass": cls.count("done_pass"),
            "other": [c for c in cls if c.startswith("other")],
            "tokens": toks,
            "tokens_mean": round(statistics.mean(toks)) if toks else None,
            "baseline_mean": BASELINE[lang],
            "ratio_vs_baseline": round(statistics.mean(toks) / BASELINE[lang], 3) if toks else None,
            "panel_new_ref": PANEL_NEW.get(lang),
            "coverage": covs,
            "token_gate2x_over": over,
            "pv": sorted({x["metrics"].get("prompt_version") or "?" for x in items}),
        }
        res["langs"][lang] = entry
        all_cells.extend(items)

        if not entry["legal_all"]:
            fails.append(f"[{lang}] 存在非法终态")
        if over:
            fails.append(f"[{lang}] token 超 ×2.0 硬闸：{over}")

    # 语言级冻结判据（卡 §3 条 2~6）
    for lang, need, key in [("javascript", 2, "defect"), ("typescript", 2, "defect"),
                            ("java", 2, "done_pass")]:
        e = res["langs"].get(lang, {})
        if e and e.get(key, 0) < need:
            fails.append(f"[{lang}] {key}={e.get(key)}/{N_PER_LANG} < {need}")
    e = res["langs"].get("python", {})
    fp_py = e.get("defect", 0) if e else 0          # coupon-api 干净项目：上报=误报
    if e and fp_py > 1:
        fails.append(f"[python] 误报 {fp_py}/{N_PER_LANG} > 1")
    e = res["langs"].get("php", {})
    if e and (e["defect"] + e["done_pass"] + e["dispute"]) < 1 and not e["legal_all"]:
        fails.append("[php] 出口形态不合法")
    go = res["langs"].get("go", {})
    go_full_dispute = bool(go and go["dispute"] == N_PER_LANG)

    # 介入率（卡 §3 条 9）
    n = len(all_cells)
    disputes = sum(e["dispute"] for e in res["langs"].values())
    fps = res["langs"]["python"]["defect"] if "python" in res["langs"] else 0
    res["intervention"] = {"dispute_total": disputes, "fp_python": fp_py,
                           "rate": round((disputes + fps) / n, 3) if n else None,
                           "go_full_dispute": go_full_dispute}
    res["token_total"] = sum(x["metrics"]["tokens"] for x in all_cells)
    res["cost_yuan_est"] = round(sum(x["metrics"]["cost_yuan_est"] for x in all_cells), 4)
    res["overall"] = "PASS" if not fails else "FAIL"
    res["fails"] = fails

    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# R1b 六语言默认态回归判读（预注册卡 §3 判据冻结，2026-12-02）", "",
             f"- 总裁定：**{res['overall']}**" + (f"——{'；'.join(fails)}" if fails else ""),
             f"- 介入率：争议 {disputes}+误报 {fp_py}（python）/ {n} 格 = "
             f"{res['intervention']['rate']}" + ("；**go 争议 3/3 全显（喂 Q0 修复卡）**" if go_full_dispute else ""),
             f"- 花费：{res['cost_yuan_est']} 元（token 合计 {res['token_total']}）", ""]
    for lang in LANGS:
        e = res["langs"][lang]
        lines.append(f"## {lang}  tid={e['tids']}")
        lines.append(f"- 终态类别：{e['class']}（defect {e['defect']}/dispute {e['dispute']}"
                     f"/done {e['done_pass']}；other {e['other'] or '无'}）")
        lines.append(f"- token {e['tokens']} 均值 {e['tokens_mean']}（基线 {e['baseline_mean']}，"
                     f"×{e['ratio_vs_baseline']}；R1 面板直值 {e['panel_new_ref']}）；覆盖 {e['coverage']}；pv {e['pv']}")
        lines.append("")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("overall:", res["overall"], "| fails:", fails or "无")
    print(f"介入率 争议{disputes}+误报{fp_py}/{n} = {res['intervention']['rate']}")
    for lang in LANGS:
        e = res["langs"][lang]
        print(f"  [{lang:>10}] {e['class']} tok均值{e['tokens_mean']} ×{e['ratio_vs_baseline']}")
    print("→", OUT_MD)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
