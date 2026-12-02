"""控制变量对照格驱动（docs/链路方法测试文档.md §5，协议见同文档 §1-§3）。

用法：python scripts/run_grid.py X1|X2|X3|X4|X5|X6|X7|A1|B1|C1 [corpus_id]
每格 = 默认配置上只改一个开关（§3 矩阵）→ 新建语料任务 → run_task 端到端 →
打印摘要行 + LLM token 成本行。阅卷再跑：python scripts/grade_corpus.py <task_id> <corpus_id> "<格标签>"。

纪律：每次只动一格；跑之前先在文档 §5/§6 登记；结果如实记录（含 stop）。
确认门说明：实验任务由本脚本代确认（confirmed=1）——跑格指令本身即用户下达的实验授权。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_agent import config  # noqa: E402
from test_agent.graph.builder import run_task  # noqa: E402
from test_agent.store.db import get_conn, init_db  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# §3 控制变量矩阵（每格只改一个开关，其余保持默认）
GRID = {
    "X1": {},                                   # 默认组（校准/复跑用）
    "X2": {"GEN_METHODS_ENABLED": False},       # V2=False：无五方法骨架，自由发挥
    "X3": {"PLAN_ENABLED": False},              # V3=False：跳过 plan/RTM 测试条件
    "X4": {"COVERAGE_FEEDBACK_ENABLED": False}, # V4=False：无覆盖缺口回灌（盲补）
    "X5": {"GEN_BOUNDARY_ATTACK": True},        # V6=True：边界攻击纪律（corpus-002 改进实验）
    # 三方案改造格（docs/设计方案对比实验.md）：同基线同语料，各改一层
    "A1": {"ASSERTION_GATE_ENABLED": True},     # 方案A：断言质量闸（独有指标=弱断率）
    "B1": {"PBT_ENABLED": True},                # 方案B：属性测试第七法（独有指标=变异杀死率）
    "C1": {"COND_FEEDBACK_ENABLED": True},      # 方案C：条件缺口回灌（独有指标=RTM条件覆盖）
    # 消融延伸格（入口 2026-10-29 补齐，待 DeepSeek 余额复跑；沿 X5=V6 先例：格名 X 系、变量 V 系）
    "X6": {"WITNESS_CONTINUE_ENABLED": True},   # V8=True：证人冻结+继续补测（X2/X4 循环类机制的表达前提）
    "X7": {"GEN_CROSS_REVIEW_ENABLED": True},   # V9=True：生成用例 LLM 交叉语义审（§3.6 第 3 道闸真机消融）
    # —— E6 集成层消融三格（S0-4，2026-10-31；被测 corpus-003，走 levels 接力见 run_e8_levels）——
    "L2E1": {"L2_BLACKBOX_ENABLED": False},     # E6：无黑盒轨（契约/需求用例跳过，只留顺序场景）
    "L2E2": {"L2_WHITEBOX_ENABLED": False},     # E6：无白盒轨（调用图/顺序场景跳过，只留契约用例）
    "L2E3": {"TRACE_ENABLED": False},           # E6：无跨级追踪（溯源建链关）
    "X8": {"FINGERPRINT_BREAKER": 4},           # 熔断阈值对照（默认 3，2026-11-02 起；历史 2 阈值数据见 D8 聚合表）           # 熔断阈值对照：3 轮同指纹（用户 2026-10-31 拍板"按建议来"；三角色 23/30 在第 2 轮熔断的对照）
    # —— 三源知识注入消融三格（docs/领域知识注入调研-20261031.md；df8d573 声称的 XC 格
    # 实际缺失，本轮补齐——提交信息与实现不符的第 2 例，引用前先 grep 实锤）——
    "XC": {"DOCSTRING_GROUNDING_ENABLED": True},  # C源：docstring grounding（预期冲突以文档为准）
    "X-SEED": {"SEED_BOOTSTRAP_ENABLED": True},   # 种子自举：先验证1条最简种子作结构锚点再批量（docs/种子自举模板设计）
    "XA": {"USAGE_EXAMPLES_ENABLED": True},     # A源：repo 调用形态锚点（剥断言防迁就；判据=①类失败中
                                                # "调用形态错误"子类消失 + 监督指标全过率不得上升）
    "X9": {"PITFALL_KB_ENABLED": True},         # B源：语言×类型陷阱库（错误推测法扩展；2026-12-03
                                                # 用户拍板改回默认关，X9 恢复为"打开陷阱库"消融格；
                                                # 判据=检出率+陷阱用例占比+expected_basis 分布；负结果如实写）
    # —— 测试广度增强（.autonomous-loop/e9e10_daily/task_card_breadth_5q.md，2026-11-06）——
    "X-BREADTH": {"BREADTH_SAMPLING_ENABLED": True},  # plan 源码清单注入+「15+5 函数域分散」降采样
                                                      # （判据=条件覆盖函数域数上升+检出不降；负结果如实写）
}


def main() -> int:
    args = sys.argv[1:]
    cell = args[0] if args else ""
    corpus = args[1] if len(args) > 1 else "corpus-001"
    if cell not in GRID:
        print(__doc__)
        print(f"格子必须是 {list(GRID)} 之一")
        return 1
    repo_dir = ROOT / "data" / "corpus" / corpus / "project"
    requirement = (repo_dir / "REQUIREMENT.md").read_text(encoding="utf-8")
    overrides = GRID[cell]
    init_db()
    conn = get_conn()
    uid = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()["id"]
    pid = conn.execute("INSERT INTO projects(user_id,repo_url,name) VALUES(?,?,?)",
                       (uid, str(repo_dir), f"grid-{cell}-{corpus}")).lastrowid
    tid = conn.execute(
        "INSERT INTO test_tasks(project_id,user_id,requirement_text,confirmed,confirmed_by) "
        "VALUES(?,?,?,?,1)", (pid, uid, requirement, uid)).lastrowid
    conn.commit()

    saved = {k: getattr(config, k) for k in overrides}
    for k, v in overrides.items():
        setattr(config, k, v)
    print(f"[grid {cell}/{corpus}] 任务 {tid} 启动，开关覆盖：{overrides or '（默认组）'}")
    try:
        if cell.startswith("L2"):
            # L2E 消融格必须走 levels 接力（L1→L2）——run_task 只有 L1 主图，
            # L2 消融开关根本不会参与（质量检验实锤：三格 L2 腿 None=数据无效）
            from test_agent.graph.levels import run_task_levels
            final = run_task_levels(tid, levels=("L1", "L2"))
        else:
            final = run_task(tid)
    except Exception as e:  # noqa: BLE001 —— 实验格失败也要留痕继续
        print(f"[grid {cell}] 任务 {tid} 异常终止：{type(e).__name__}: {e}")
        return 1
    finally:
        for k, v in saved.items():
            setattr(config, k, v)

    summary = {"cell": cell, "corpus": corpus, "task_id": tid, "verdict": final.get("verdict"),
               "stop_reason": final.get("stop_reason"), "rounds": final.get("round_no"),
               "passed": final.get("passed"), "failed": final.get("failed"),
               "coverage": final.get("coverage_line")}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    usage = conn.execute(  # llm_calls 台账按任务聚合（任务级累积口径，跨轮次/回炉成本都在内）
        "SELECT COUNT(*) c, COALESCE(SUM(total_tokens), 0) t FROM llm_calls WHERE task_id=?",
        (tid,)).fetchone()
    print(f"LLM 成本：{usage['c']} 次调用 / {usage['t']} tokens（llm_calls 台账）")
    print(f"阅卷：python scripts/grade_corpus.py {tid} {corpus} \"{cell} 对照格\"")
    return 0


if __name__ == "__main__":
    sys.exit(main())
