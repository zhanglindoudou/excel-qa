# docker/backend/tests/test_api.py
from fastapi.testclient import TestClient
from app.main import app


def test_health():
    c = TestClient(app)
    assert c.get("/api/health").json()["status"] == "ok"


def test_datasets_empty_ok():
    c = TestClient(app)
    r = c.get("/api/datasets")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_ask_missing_query_422():
    c = TestClient(app)
    assert c.post("/api/ask", json={}).status_code == 422


def test_ingest_tasks_route_not_shadowed():
    """/tasks 列表路由不被 /{task_id} 遮蔽（FastAPI 注册顺序）。"""
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    r = c.get("/api/ingest/tasks")
    assert r.status_code == 200
    assert isinstance(r.json(), list)
    r2 = c.get("/api/ask/tasks")
    assert r2.status_code == 200
    assert isinstance(r2.json(), list)
