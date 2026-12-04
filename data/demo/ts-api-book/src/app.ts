// 最小 TS REST（L2 TypeScript 起服务分支真机载体，2026-12-04）：原生 http，books 列表 + 创建 + 按 id 读回
// 本文件只导出纯函数与服务工厂（便于单测直接 import）；监听端口在 server.ts
import * as http from "http";

export interface Book {
  id: number;
  title: string;
}

export function createBookStore(): Book[] {
  return [];
}

export function listBooks(store: Book[]): Book[] {
  return store;
}

export function createBook(store: Book[], title: string): Book {
  const nextId = 1 + store.reduce((max, b) => (b.id > max ? b.id : max), 0);
  const book: Book = { id: nextId, title };
  store.push(book);
  return book;
}

export function getBook(store: Book[], id: number): Book | undefined {
  return store.find((b) => b.id === id);
}

export function readBody(req: http.IncomingMessage): Promise<string> {
  return new Promise((resolve) => {
    let raw = "";
    req.setEncoding("utf8");
    req.on("data", (chunk: string) => {
      raw += chunk;
    });
    req.on("end", () => resolve(raw));
  });
}

export function createApp(store: Book[]): http.Server {
  return http.createServer((req, res) => {
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    if (url.pathname === "/ping" && req.method === "GET") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ message: "pong" }));
      return;
    }
    if (url.pathname === "/books" && req.method === "GET") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(listBooks(store)));
      return;
    }
    if (url.pathname === "/books" && req.method === "POST") {
      void readBody(req).then((raw) => {
        let body: { title?: string } = {};
        try {
          body = JSON.parse(raw || "{}");
        } catch (e) {
          body = {};
        }
        res.writeHead(201, { "Content-Type": "application/json" });
        res.end(JSON.stringify(createBook(store, String(body.title ?? ""))));
      });
      return;
    }
    const m = url.pathname.match(/^\/books\/(\d+)$/);
    if (m && req.method === "GET") {
      const book = getBook(store, Number(m[1]));
      if (!book) {
        res.writeHead(404, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "not found" }));
        return;
      }
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(book));
      return;
    }
    res.writeHead(404, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: "not found" }));
  });
}
