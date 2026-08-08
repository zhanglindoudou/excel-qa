# docker/backend/tests/test_task_store.py
import pytest
from app.task_store import TaskStore


@pytest.fixture
def store():
    return TaskStore(redis_url="redis://localhost:6379/1")  # 依赖 wenshu-redis


def test_create_and_get(store):
    tid = store.create("ingest", dataset="demo", stage="queued")
    rec = store.get(tid)
    assert rec["dataset"] == "demo"
    assert rec["stage"] == "queued"


def test_update(store):
    tid = store.create("ask", question="测试")
    store.update(tid, stage="retrieving", meta={"rewrite_ok": True})
    rec = store.get(tid)
    assert rec["stage"] == "retrieving"
    assert rec["meta"]["rewrite_ok"] is True


def test_list_order(store):
    a = store.create("ingest", dataset="a")
    b = store.create("ingest", dataset="b")
    recs = store.list("ingest", limit=10)
    assert recs[0]["dataset"] == "b"  # 最新在前
