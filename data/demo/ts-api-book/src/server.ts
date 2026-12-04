// 服务入口（L2 TypeScript 起服务分支：npx tsc → dist/server.js → node dist/server.js）
import { createApp, createBookStore } from "./app";

const server = createApp(createBookStore());
server.listen(8081, "127.0.0.1", () => {
  console.log("listening on 8081");
});
