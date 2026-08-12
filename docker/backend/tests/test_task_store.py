# docker/backend/tests/test_task_store.py
import pytest
from app.task_store import TaskStore


@pytest.fixture
def store():
    s = TaskStore(redis_url="redis://localhost:6379/1")  # 依赖 wenshu-redis
    tracked_keys = []

    _orig_create = s.create

    def _create(kind, **init):
        tid = _orig_create(kind, **init)
        tracked_keys.append(f"{kind}:{tid}")
        tracked_keys.append(f"task_index:{tid}")
        return tid

    s.create = _create
    yield s

    # teardown: 清理本次测试创建的 key（不 flushdb，不影响其他数据）
    for key in tracked_keys:
        s._r.delete(key)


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


def test_create_publishes_event(store):
    import json
    pub = store._r.pubsub()
    pub.subscribe("qa:tasks")
    try:
        msg = pub.get_message(timeout=2)  # 消费 subscribe 确认
        assert msg and msg["type"] == "subscribe"
        tid = store.create("ingest", dataset="demo")
        msg = pub.get_message(timeout=2)
        assert msg and msg["type"] == "message"
        rec = json.loads(msg["data"])
        assert rec["task_id"] == tid
        assert rec["kind"] == "ingest"
    finally:
        pub.close()


def test_update_publishes_event(store):
    import json
    tid = store.create("ingest", dataset="demo")
    pub = store._r.pubsub()
    pub.subscribe("qa:tasks")
    try:
        msg = pub.get_message(timeout=2)
        assert msg and msg["type"] == "subscribe"
        store.update(tid, stage="analyzing1")
        msg = pub.get_message(timeout=2)
        assert msg and msg["type"] == "message"
        rec = json.loads(msg["data"])
        assert rec["task_id"] == tid
        assert rec["stage"] == "analyzing1"
        assert rec["status"] == "pending"
    finally:
        pub.close()


def test_delete(store):
    tid = store.create("ingest", dataset="demo")
    assert store.delete(tid) is True
    assert store.get(tid) is None
    # index key 也删除
    assert store._r.get(f"task_index:{tid}") is None


def test_delete_missing_returns_false(store):
    assert store.delete("no_such_task") is False
