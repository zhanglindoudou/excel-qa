# docker/backend/tests/test_task_store.py
import pytest
from app.task_store import TaskStore


@pytest.fixture
def store():
    s = TaskStore(redis_url="redis://localhost:6379/15")  # 依赖 wenshu-redis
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


def test_enqueue_dequeue_fifo(store):
    for tid in ("t1", "t2", "t3"):
        store.enqueue("ingest", tid)
    assert store.dequeue("ingest", timeout=0.5) == "t1"
    assert store.dequeue("ingest", timeout=0.5) == "t2"
    assert store.dequeue("ingest", timeout=0.5) == "t3"


def test_dequeue_timeout_returns_none(store):
    assert store.dequeue("ingest", timeout=0.1) is None


def test_touch_pending_refreshes_updated_at(store):
    import json
    tid = store.create("ingest", dataset="touch")
    rec = store.get(tid)
    rec["updated_at"] = 1  # 拨到过去
    store._r.set(f"ingest:{tid}", json.dumps(rec))
    assert store.touch_pending("ingest") == 1
    assert store.get(tid)["updated_at"] > 1


def test_touch_pending_skips_non_pending(store):
    tid = store.create("ingest", dataset="done", stage="done", status="success")
    assert store.touch_pending("ingest") == 0


def test_touch_pending_no_broadcast(store):
    import json
    tid = store.create("ingest", dataset="quiet")
    pub = store._r.pubsub()
    pub.subscribe("qa:tasks")
    try:
        msg = pub.get_message(timeout=2)
        assert msg and msg["type"] == "subscribe"
        store.touch_pending("ingest")
        assert pub.get_message(timeout=0.5) is None  # 心跳静默,无 SSE 广播
    finally:
        pub.close()


def test_touch_bumps_updated_at(store):
    """touch 刷新单个任务 updated_at,且不广播(与 touch_pending 一致的心跳静默)。"""
    import json
    tid = store.create("ingest", dataset="touch-one")
    rec = store.get(tid)
    rec["updated_at"] = 1  # 拨到过去
    store._r.set(f"ingest:{tid}", json.dumps(rec))
    pub = store._r.pubsub()
    pub.subscribe("qa:tasks")
    try:
        msg = pub.get_message(timeout=2)
        assert msg and msg["type"] == "subscribe"
        assert store.touch(tid) is True
        assert store.get(tid)["updated_at"] > 1
        assert pub.get_message(timeout=0.5) is None  # touch 静默,无 SSE 广播
    finally:
        pub.close()


def test_touch_missing_returns_false(store):
    assert store.touch("no_such_task") is False


def test_list_and_touch_pending_with_nonempty_queue(store):
    """队列非空时 list/touch_pending/sweep_stale 不崩溃,队列 key 不混入任务记录。"""
    store.enqueue("ingest", "t1")
    assert store.list("ingest", limit=10) == []
    assert store.touch_pending("ingest") == 0
    assert store.sweep_stale(min_interval=0) == 0
