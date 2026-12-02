# -*- coding: utf-8 -*-
"""修复 repair.py 被 bash 内联脚本写坏的 pm_early 正则（GBK/反斜杠折半坑）。
用行号定位 + 逐行重写，写入后当场 import 验证四种形态。"""
import sys
from pathlib import Path

sys.path.insert(0, r"D:\test agent_docker")
p = Path(r"D:\test agent_docker\test_agent\graph\repair.py")
lines = p.read_text(encoding="utf-8").split("\n")

start = end = None
for i, ln in enumerate(lines):
    if ln.lstrip().startswith("pm_early = re.search"):
        start = i
    if start is not None and ln.strip() == "if pm_early:" and i > start:
        end = i
        break
assert start is not None and end is not None, (start, end)
print("mangled region:", start + 1, "->", end + 1)
for ln in lines[start:end]:
    print("  OLD |", repr(ln))

replacement = [
    '    pm_early = re.search(',
    '        r"\\b(?:TypeError|ReferenceError)\\b[^\\n]*?"',
    '        r"\\b((?:\\S*/)?(?:TestGen\\w+|test_?imported\\w*)\\.php):\\d+", text)',
]
lines[start:end] = replacement
p.write_text("\n".join(lines), encoding="utf-8")

# 当场验证四种形态
import importlib
import test_agent.graph.repair as rp
importlib.reload(rp)
cases = [
    ("gen-typeerror", "FAILED a - TypeError: /work/TestGenR1.php:88", "case_defect"),
    ("pure-assert0", "FAILED a - Failed asserting that 0 is identical to 2", "env"),
    ("sut-typeerror", "FAILED a - TypeError: /work/src/Shop.php:12", "product_defect"),
    ("mixed", "FAILED a - Failed asserting that 0 is identical to 2\n"
              "ERROR b - TypeError: /work/TestGenR1.php:88", "case_defect"),
]
ok = True
for name, text, want in cases:
    got = rp.classify_failure(1, text, "")
    mark = "OK" if got == want else "FAIL"
    ok = ok and got == want
    print(f"[{mark}] {name}: {got} (want {want})")
sys.exit(0 if ok else 1)
