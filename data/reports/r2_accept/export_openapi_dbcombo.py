# -*- coding: utf-8 -*-
"""导出 db-combo-api 的 openapi.json（D4-① 提取源，重导出脚本）。"""
import json
import os
import sys

os.chdir(r"D:\test agent_docker\data\demo\db-combo-api")
sys.path.insert(0, ".")
from fastapi.testclient import TestClient  # noqa: E402
from app import app  # noqa: E402

with TestClient(app) as c:      # startup 触发建库
    r = c.get("/orders/1")
    assert r.status_code == 404, r.text     # 空库健康
with open("openapi.json", "w", encoding="utf-8") as f:
    f.write(json.dumps(app.openapi(), ensure_ascii=False))
print("openapi.json exported, paths:", list(app.openapi()["paths"]))
