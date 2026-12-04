# -*- coding: utf-8 -*-
"""把本批三条经验追加进 项目经验.md（用文件避免 shell 引号/反引号被解释）。"""
import io
from pathlib import Path

P = Path(r"C:/Users/xianggu/Desktop/项目经验/项目经验.md")

ADD = """
## 2026-12-04 12:50 · 踩坑 · test agent_docker
- 问：这些工具不都是全部语言都必须能用上的吗？怎么只有 Python 和 Go 在跑？
- 结：查清了接口测试（L2 腿）只有 python/go 跑过的原因，并补上 JS/TS/Java/PHP。**同一个坑踩了第二次**：`interface_endpoints.source` 的 CHECK 枚举没跟着新提取来源扩——11-15 接 Go 时漏过一次（go_route/go_swag），这次接四档源码路由（java/js/php/py_route）又漏；插入抛 IntegrityError，被 `l2.extract` 的 `json.loads(res.output or "{}")` 吞成"诚实降级 no_spec"，从用户视角看就是"找不到接口"。迁移函数 `_endpoints_source_check_outdated` 当时只判 go_route 在不在，老库已有 go_route 所以不重建。修法=schema 扩枚举＋判据改看最新的 js_route＋「老库先证会炸、迁移后可插」的双段单测。教训：**新增枚举值时要同时改三处——DDL、迁移判据、以及"失败会不会被吞成正常降级"的调用点**；`except → 默认值` 的写法会把基础设施错误伪装成业务结论。

## 2026-12-04 12:52 · 踩坑 · test agent_docker
- 问：（TS 靶场首格）为什么三轮生成全部熔断？
- 结：全挂在 `tsc TS2307 Cannot find module 'http'`。两层成因叠加：①生成闸命令 `collect_gate_cmd` 用 `--types jest --typeRoots /usr/local/lib/node_modules/@types`——`--types` 只自动加载列出的包，`@types/node` 里的 `declare module "http"` 根本没被纳入程序；②镜像全局只装了 `@types/jest`，而 TS 工具补装判定 `_ts_tooling_needed` 只看"本地有没有 ts-jest"，有就跳过补装 → `@types/node` 永远缺席。修法：`--types jest,node`＋typeRoots 并列本地目录＋补装判定同时要求本地 `@types/node`。教训：**类型闸的 `--types` 是白名单不是补充项**，只要被测/生成代码 import 了 node 内置模块就必须显式列出；"文件模式 tsc 不读 tsconfig"这个既有认知只解决了一半问题。

## 2026-12-04 12:54 · 经验 · test agent_docker
- 问：（PHP 两格）API 下发的格为什么跑到一半任务失败、L2 完全没跑？
- 结：`docker events` 显示容器在 provision 完成后被 kill+die+destroy，但服务日志没有任何我们自己回收容器的记录（`已回收容器`／`已销毁旧容器` 都没打）——删除来自平台代码之外。更关键的连带效应：`run_task_levels` 里 `l1_final = run_task(...)` 抛异常时直接 re-raise，**L2 腿根本不会启动**，于是一个环境故障连带丢掉了本可独立执行的接口测试。结论两条：①取证要区分"任务状态 failed"与"腿级结论"，L2 的结论只在 `test_levels`；②环境类异常（容器丢失）是否应放行 L2 属行为变更，写进待拍板，不要现场改。补跑手段：直调 `run_l2_task(tid)`（与 A1/A2 冒烟同法），并在记录里如实标注"非 API 下发"。
"""


def main() -> None:
    text = io.open(P, encoding="utf-8").read()
    if "同一个坑踩了第二次" in text:
        print("already appended; skip")
        return
    with io.open(P, "a", encoding="utf-8", newline="\n") as f:
        f.write(ADD)
    print("appended", len(ADD))


if __name__ == "__main__":
    main()
