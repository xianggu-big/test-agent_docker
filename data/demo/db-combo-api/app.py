"""db-combo-api：契约+db_assert 组合断言靶场（总包 v3·A1/Q6 备料，2026-12-02）。

FastAPI + SQLite（orders 表）——A1 组合断言（写操作自动带"请求后查库"断言）的
真机验收对象；契约黑盒轨直接消费 openapi.json（D4-① 提取源）。

需求口径（REQUIREMENT.md 同文）：
1. POST /orders：amount>0 整数，创建成功返回 201 且 orders 表新增一行（status='created'）
2. GET /orders/{id}：存在返回 200 与行内容，不存在返回 404
3. POST /orders 非法 amount（0/负数/非整数）→ 422，且不落库（orders 表行数不变）
4. DELETE /orders/{id}：存在返回 204 且行删除，不存在返回 404
"""
import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="db-combo-api")

_DB = "shop.db"


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_DB)
    c.row_factory = sqlite3.Row
    return c


@app.on_event("startup")
def _init_db() -> None:
    schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    c = _conn()
    c.executescript(schema)
    c.commit()
    c.close()


class OrderIn(BaseModel):
    item: str = Field(min_length=1, max_length=50)
    amount: int = Field(gt=0)


@app.post("/orders", status_code=201)
def create_order(body: OrderIn):
    c = _conn()
    cur = c.execute("INSERT INTO orders(item, amount, status) VALUES(?,?, 'created')",
                    (body.item, body.amount))
    c.commit()
    oid = cur.lastrowid
    row = c.execute("SELECT id, item, amount, status FROM orders WHERE id=?", (oid,)).fetchone()
    c.close()
    return dict(row)


@app.get("/orders/{oid}")
def read_order(oid: int):
    c = _conn()
    row = c.execute("SELECT id, item, amount, status FROM orders WHERE id=?", (oid,)).fetchone()
    c.close()
    if row is None:
        raise HTTPException(status_code=404, detail="order not found")
    return dict(row)


@app.delete("/orders/{oid}", status_code=204)
def delete_order(oid: int):
    c = _conn()
    cur = c.execute("DELETE FROM orders WHERE id=?", (oid,))
    c.commit()
    c.close()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="order not found")
    return None


# ---- A2 并发靶场端点（B-B5 超卖真机对象）：库存 1 的秒杀——N 并发抢购应恰 1 单成功 ----
_FLASH_STOCK = {"qty": 1}


class FlashIn(BaseModel):
    buyer: str = Field(min_length=1, max_length=30)


@app.post("/flash-sale", status_code=201, responses={409: {"description": "sold out"}})
def flash_sale(body: FlashIn):
    if _FLASH_STOCK["qty"] <= 0:
        raise HTTPException(status_code=409, detail="sold out")
    _FLASH_STOCK["qty"] -= 1
    c = _conn()
    c.execute("INSERT INTO orders(item, amount, status) VALUES(?, 1, 'flash')", (body.buyer,))
    c.commit()
    rowid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    c.close()
    return {"id": rowid, "item": body.buyer, "status": "flash"}
