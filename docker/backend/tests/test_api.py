# docker/backend/tests/test_api.py
from io import BytesIO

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
    c = TestClient(app)
    r = c.get("/api/ingest/tasks")
    assert r.status_code == 200
    assert isinstance(r.json(), list)
    r2 = c.get("/api/ask/tasks")
    assert r2.status_code == 200
    assert isinstance(r2.json(), list)


def _ingest_post(dataset: str, filename: str = "test.xlsx"):
    """Helper: POST /api/ingest with multipart form data."""
    return TestClient(app).post(
        "/api/ingest",
        files={"file": (filename, BytesIO(b"fake"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"dataset": dataset},
    )


def test_ingest_dataset_path_traversal_rejected():
    """数据集名含 ../ 应返回 400。"""
    r = _ingest_post("../etc")
    assert r.status_code == 400


def test_ingest_dataset_slash_rejected():
    """数据集名含 / 应返回 400。"""
    r = _ingest_post("a/b")
    assert r.status_code == 400


def test_ingest_dataset_chinese_accepted(monkeypatch, tmp_path):
    """中文数据集名应通过校验（不返回 400 表示通过 dataset 校验）。"""
    from app import config
    monkeypatch.setattr(config.settings, "work_dir", str(tmp_path))
    r = _ingest_post("智能问数测试数据_随机")
    assert r.status_code != 400


def test_ingest_dataset_english_accepted(monkeypatch, tmp_path):
    """合法英文数据集名应通过校验。"""
    from app import config
    monkeypatch.setattr(config.settings, "work_dir", str(tmp_path))
    r = _ingest_post("valid_dataset-01")
    assert r.status_code != 400
