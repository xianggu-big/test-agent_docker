# 验收需求（ts-api-book，TypeScript 接口靶场·L2 起服务分支真机载体）

被测项目：原生 http 写的最小 books REST（src/app.ts 导出纯函数与服务工厂，src/server.ts 为入口，监听 127.0.0.1:8081）。

1. GET /ping：返回 200 与 {"message": "pong"}
2. GET /books：返回全部书籍列表（初始为空数组）
3. POST /books：请求体 {"title": "..."}，创建后返回 201 与新书记录（id 从 1 自增）
4. GET /books/{id}：按 id 读回，找不到返回 404
5. 其余路径/方法：404
