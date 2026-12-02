# 验收需求（db-combo-api，契约+db_assert 组合断言靶场，总包 v3·A1/Q6）

FastAPI + SQLite（orders 表，schema.sql 建表）：

1. POST /orders：item 非空（≤50 字）、amount>0 整数——创建成功返回 201 与完整字段
   （id/item/amount/status='created'），且 orders 表新增一行
2. GET /orders/{id}：存在返回 200 与行内容；不存在返回 404
3. POST /orders 非法 amount（0/负数）→ 422 校验失败，且 orders 表行数不变（不落库）
4. DELETE /orders/{id}：存在返回 204 且行被删除；不存在返回 404

DB 断言关注（A1 组合断言）：
- 写操作用例（POST/DELETE）应带"请求后查库"断言：契约断状态码、db 断落库/删行
- 非法参数用例应断"4xx 且不落库"（行数前后不变）
