# PHP 两格的 docker 404 事故留痕（2026-12-04）

两次 API 下发的 PHP 格（tid 3092 / 3093）都在 provision 完成后、跑测试前**容器被平台代码之外的东西删除**。
本文件是那次事故的证据摘要（格记录已作废，不参与判读）。

## 时间线（tid 3093，本地时间 2026-12-04）

| 时刻 | 事件 |
|---|---|
| 12:34:34 | `docker events`：container create / start（mta-run-3093） |
| 12:34:35 | exec：`chown -R tester:tester /work` |
| 12:34:35–43 | exec：`composer install` / `composer check-platform-reqs` |
| 12:34:43 | 应用消息：`[provision] 容器 mta-run-3093 就绪；依赖安装：ok` |
| 12:34:43 | 应用消息：`[provision·db] 探针执行` |
| **12:34:48** | `docker events`：**kill → die → destroy**（无第二次 create） |
| 12:34:51 | 应用消息：`[generate 第1轮] generated 10` |
| 随后 | 日志：`逐用例结果落库失败 task=3093: 404 ... containers/mta-run-3093/json: Not Found` → `队列任务失败` |

tid 3092 同型（日志第 120–121 行）。

## 关键判据：删除不来自平台代码

服务日志里**没有** `已回收容器`（`runner.cleanup`）也没有 `已销毁旧容器`（`ensure_container(fresh=True)`）——
这两条是平台仅有的两处主动删容器路径。`docker events` 显示的是外部触发的 kill/destroy。
（`docker events --filter type=daemon` 无守护进程事件，不是 Docker Desktop 重启。）

## 连带效应（已入待拍板）

`run_task_levels` 里 `l1_final = run_task(task_id)` 抛异常时直接 re-raise → **L2 腿不会启动**。
于是一次环境故障连带丢掉了本可独立执行的接口测试腿。

## 补跑方式（本次采用）

`run_l2_task(3093)` 直调（与 A1/A2 冒烟同法），L2 `done/pass` 4 过 0 败；
记录 `cells/rx_php_1.json` 已注明"非 API 下发"。
