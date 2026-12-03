# -*- coding: utf-8 -*-
"""五件 UI/审计路线公共容器执行段（三包装配 §0.2，2026-12-03）。

B1/B2/B4/C1/C2 的容器执行段与 B3 run_idempotency 完全同构（ensure_container →
copy_dir_into → 写脚本 → pytest --junitxml → destroy → 解析 JUnit 成 rows）——
抽一个共享函数，五件只传脚本清单，避免六份复制粘贴。B3 的 run_idempotency
**保持不动**（不回归；任务卡 §0.2 设计决定）。

统一结果 schema（期 A 纪律④）：junitxml 为权威判定，rows origin=generated，
输出与 run_idempotency 同键（generated/executed/passed/failed/rows/summary_text）。
nodeid 的路线前缀由 static_draft 聚合时统一加（本层保持裸 nodeid）。
"""
import json
import xml.etree.ElementTree as ET
from pathlib import Path


def run_ui_scripts(args: dict, task_id: int, runner, scripts: list[tuple[str, str]],
                   *, timeout_s: int = 420) -> dict:
    """共享执行段：scripts=[(脚本文件名, 脚本文本)]（非空），同一 playwright 容器
    逐脚本「写文件→pytest --junitxml」，JUnit 逐份解析聚合。

    单脚本 junit 不可解析不炸整条路线（该脚本计 0 执行，raw_tail 留痕——诚实降级）。
    返回 dict（generated 由调用方按候选数回填）。"""
    if not scripts:
        raise ValueError("run_ui_scripts 需要至少一个脚本")
    ws = Path(args["workspace"])
    container = runner.ensure_container("mta-test:playwright", f"mta-ui-{task_id}",
                                        fresh=True)
    runner.copy_dir_into(container, ws)
    junit_parts: list[str] = []
    raw_tails: list[str] = []
    for name, text in scripts:
        runner.exec_in(container, ["sh", "-c",
                                   f"cat > /work/{name} << 'MTA_UI_EOF'\n"
                                   f"{text}\nMTA_UI_EOF"],
                       timeout_s=20, workdir="/")
        r = runner.exec_in(container,
                           ["sh", "-c",
                            f"cd /work && python3 -m pytest {name} -q --tb=short "
                            f"--junitxml=/tmp/{name}.xml 2>&1 | tail -30; "
                            f"echo '=== JUNIT ==='; cat /tmp/{name}.xml 2>/dev/null"],
                           timeout_s=timeout_s, workdir="/work")
        if "=== JUNIT ===" in (r.stdout or ""):
            junit_parts.append(r.stdout.split("=== JUNIT ===", 1)[1])
        else:
            raw_tails.append((r.stdout or "")[-300:])
    # 容器即弃（run_idempotency 同款：证据已在 stdout，残留由服务重启清扫兜底）
    try:
        container.remove(force=True)
    except Exception:  # noqa: BLE001 —— 回收失败不影响结果产出（留待重启清扫）
        pass
    ok_lines, fail_lines, lines_skipped, rows = [], [], [], []
    for junit in junit_parts:
        try:
            root = ET.fromstring(junit.strip())
        except ET.ParseError:
            continue
        for tc in root.iter("testcase"):
            name = tc.get("name") or ""
            nodeid = tc.get("classname", "") + "::" + name
            if tc.find("failure") is not None:
                msg_ = (tc.find("failure").text or "")[:200]
                fail_lines.append(f"FAILED {nodeid} - {msg_}")
                rows.append({"nodeid": nodeid, "name": name, "status": "failed",
                             "duration_ms": None, "message": msg_, "origin": "generated"})
            elif tc.find("error") is not None:
                msg_ = (tc.find("error").text or "")[:200]
                fail_lines.append(f"ERROR {nodeid} - {msg_}")
                rows.append({"nodeid": nodeid, "name": name, "status": "error",
                             "duration_ms": None, "message": msg_, "origin": "generated"})
            elif tc.find("skipped") is not None:
                # 2026-12-03 Q10：skip 分支——此前 skip 落 else 记 PASSED=假通过
                # （漏报方向同样不许）；skipped 行如实落库且不计入 executed
                msg_ = (tc.find("skipped").get("message") or "")[:200]
                lines_skipped.append(f"SKIPPED {nodeid} - {msg_}")
                rows.append({"nodeid": nodeid, "name": name, "status": "skipped",
                             "duration_ms": None, "message": msg_, "origin": "generated"})
            else:
                ok_lines.append(f"PASSED {nodeid}")
                rows.append({"nodeid": nodeid, "name": name, "status": "passed",
                             "duration_ms": None, "message": "", "origin": "generated"})
    lines = ["=========================== short test summary info ==========================="]
    lines.extend(fail_lines + lines_skipped + ok_lines)
    passed, failed = len(ok_lines), len(fail_lines)
    skipped = len(lines_skipped)
    lines.append(f"=========================== {passed} passed, {failed} failed, "
                 f"{skipped} skipped ===========================")
    out = {"executed": passed + failed,      # skipped 不计 executed（活性条款口径）
           "passed": passed, "failed": failed, "skipped": skipped,
           "rows": rows, "summary_text": "\n".join(lines)}
    if not junit_parts:
        out["executed"] = 0
        out["reason"] = "junit 不可解析（执行环境异常，诚实留痕）"
        out["raw_tail"] = "; ".join(raw_tails)[-300:]
    return out
