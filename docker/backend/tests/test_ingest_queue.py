# docker/backend/tests/test_ingest_queue.py
import io
import json
import re
import time
import uuid

import pytest
import redis

from fastapi.testclient import TestClient
from app.main import app  # 必须先 import(触发 routers/ask → ask_service 的 sys.path.insert(skill_search))
from app.routers import ingest as ingest_router
from app.config import settings
from app.ingest_queue import IngestWorker
from app.task_store import TaskStore

TEST_REDIS_URL = "redis://localhost:6379/15"


def _did() -> str:
    return uuid.uuid4().hex[:16]


@pytest.fixture
def store():
    s = TaskStore(TEST_REDIS_URL)
    yield s
    # 清理本次测试的队列与任务(不 flushdb,不影响其他数据)
    s._r.delete("ingest:queue")
    for rec in s._list("ingest", limit=1000):
        s.delete(rec["task_id"])


def _wait_until(cond, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_worker_processes_in_fifo_order(store):
    ids = []
    dids = []
    for name in ("a", "b", "c"):
        did = _did()
        tid = store.create("ingest", dataset=name, dataset_id=did,
                           filename=f"{name}.xlsx", upload_path=f"/tmp/{name}.xlsx")
        store.enqueue("ingest", tid)
        ids.append(tid)
        dids.append(did)
    order = []
    got_ids = []

    def fake_run(tid, dataset_id, dataset, path, filename, st):
        order.append(dataset)
        got_ids.append(dataset_id)
        st.update(tid, stage="done", status="success")

    worker = IngestWorker(store, run_fn=fake_run, poll_timeout=0.05)
    worker.start()
    try:
        assert _wait_until(lambda: len(order) == 3)
        assert order == ["a", "b", "c"]
        assert got_ids == dids, "worker 必须用任务记录的 dataset_id 跑流水线"
        for tid in ids:
            assert store.get(tid)["status"] == "success"
    finally:
        worker.stop()


def test_worker_runs_one_task_at_a_time(store):
    import threading
    for name in ("a", "b"):
        tid = store.create("ingest", dataset=name, dataset_id=_did(),
                           upload_path=f"/tmp/{name}.xlsx")
        store.enqueue("ingest", tid)
    lock = threading.Lock()
    running = 0
    max_running = 0

    def fake_run(tid, dataset_id, dataset, path, filename, st):
        nonlocal running, max_running
        with lock:
            running += 1
            max_running = max(max_running, running)
        time.sleep(0.15)  # 两个任务重叠窗口: 若并发则 max_running 会到 2
        with lock:
            running -= 1
        st.update(tid, stage="done", status="success")

    worker = IngestWorker(store, run_fn=fake_run, poll_timeout=0.05)
    worker.start()
    try:
        assert _wait_until(lambda: store.list("ingest", limit=10)
                           and all(r["status"] == "success" for r in store.list("ingest", limit=10)))
        assert max_running == 1
    finally:
        worker.stop()


def test_worker_skips_deleted_and_failed_tasks(store):
    deleted = store.create("ingest", dataset="del", dataset_id=_did())
    store.enqueue("ingest", deleted)
    store.delete(deleted)
    failed = store.create("ingest", dataset="fail", dataset_id=_did())
    store.enqueue("ingest", failed)
    store.update(failed, stage="failed", status="error", error="swept")
    ok = store.create("ingest", dataset="ok", dataset_id=_did(), upload_path="/tmp/ok.xlsx")
    store.enqueue("ingest", ok)
    order = []

    def fake_run(tid, dataset_id, dataset, path, filename, st):
        order.append(dataset)
        st.update(tid, stage="done", status="success")

    worker = IngestWorker(store, run_fn=fake_run, poll_timeout=0.05)
    worker.start()
    try:
        assert _wait_until(lambda: len(order) == 1)
        assert order == ["ok"]
        assert store.get(failed)["status"] == "error"  # 未被重新处理
    finally:
        worker.stop()


def test_worker_survives_dequeue_error(store):
    """Redis 瞬时故障(blpop 抛 ConnectionError)不杀死 worker: 记录日志 1s 后重试。"""
    tid = store.create("ingest", dataset="resilient", dataset_id=_did(),
                       upload_path="/tmp/r.xlsx")
    store.enqueue("ingest", tid)
    orig_dequeue = store.dequeue
    calls = {"n": 0}

    def flaky_dequeue(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise redis.exceptions.ConnectionError("blpop 瞬时故障")
        return orig_dequeue(*args, **kwargs)

    store.dequeue = flaky_dequeue

    def fake_run(tid_, dataset_id, dataset, path, filename, st):
        st.update(tid_, stage="done", status="success")

    worker = IngestWorker(store, run_fn=fake_run, poll_timeout=0.05)
    worker.start()
    try:
        assert _wait_until(lambda: store.get(tid)["status"] == "success")
        assert worker.running
        assert calls["n"] >= 2  # 第一次抛错后 worker 仍继续 dequeue
    finally:
        worker.stop()


def test_heartbeat_touches_running_task(store):
    """运行中的任务在长阶段(单阶段 >30min 无 update)期间被心跳 touch,
    防止被 sweep_stale 误标 error。"""
    tid = store.create("ingest", dataset="long-run", dataset_id=_did(),
                       upload_path="/tmp/long.xlsx")
    store.enqueue("ingest", tid)
    touched = []
    store.touch = lambda task_id: touched.append(task_id) or True

    def fake_run(tid_, dataset_id, dataset, path, filename, st):
        st.update(tid_, stage="parsing", status="running")
        time.sleep(1.5)  # 单阶段长时间无更新,等待心跳刷新(1.5s 保证 ≥1 次心跳余量)
        st.update(tid_, stage="done", status="success")

    worker = IngestWorker(store, run_fn=fake_run, poll_timeout=0.05,
                          heartbeat_interval=0.1)
    worker.start()
    try:
        assert _wait_until(lambda: store.get(tid)["status"] == "success")
        assert tid in touched, "运行期间心跳应 touch 当前任务"
    finally:
        worker.stop()


def test_heartbeat_keeps_pending_task_alive_against_sweep(store):
    tid = store.create("ingest", dataset="long-wait", dataset_id=_did())  # pending,不在队列中
    rec = store.get(tid)
    rec["updated_at"] = time.time() - 31 * 60  # 拨到 31 分钟前,超过 30min 阈值
    store._r.set(f"ingest:{tid}", json.dumps(rec))

    worker = IngestWorker(store, run_fn=lambda *a: None, poll_timeout=0.05,
                          heartbeat_interval=0.1)
    worker.start()
    try:
        time.sleep(0.5)  # 心跳至少触发多次,updated_at 被刷新
        assert store.sweep_stale(stale_seconds=1800, min_interval=0) == 0
        assert store.get(tid)["status"] == "pending"
    finally:
        worker.stop()


def test_start_is_idempotent_and_stop(store):
    worker = IngestWorker(store, run_fn=lambda *a: None, poll_timeout=0.05)
    worker.start()
    t1 = worker._thread
    worker.start()  # 第二次 start 不重复起线程
    assert worker._thread is t1
    assert worker.running
    worker.stop()
    assert not worker.running


def test_upload_endpoint_enqueues_and_worker_processes(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "work_dir", str(tmp_path))
    store = TaskStore(TEST_REDIS_URL)
    monkeypatch.setattr(ingest_router, "store", store)  # 路由用 db15 store
    order = []
    got_ids = []

    def fake_run(tid, dataset_id, dataset, path, filename, st):
        order.append(dataset)
        got_ids.append(dataset_id)
        time.sleep(0.5)  # 模拟真实入库耗时: 3 个上传全部落队后仍保持 pending,
        # 否则瞬时 fake_run 会在「初始 pending」断言前就被 worker 消费(竞态)
        st.update(tid, stage="done", status="success")

    worker = IngestWorker(store, run_fn=fake_run, poll_timeout=0.05)
    worker.start()
    ids = []
    try:
        c = TestClient(app)
        for i in range(3):
            r = c.post("/api/ingest", files={
                "file": (f"f{i}.xlsx", io.BytesIO(b"fake"),
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            }, data={"dataset": f"ds{i}"})
            assert r.status_code == 200, r.text
            ids.append(r.json()["task_id"])
        # 初始 pending/queued,且带 upload_path + uuid 格式 dataset_id
        for tid in ids:
            rec = store.get(tid)
            assert rec["status"] == "pending"
            assert rec["stage"] == "queued"
            assert rec["upload_path"].startswith(str(tmp_path))
            assert re.fullmatch(r"[0-9a-f]{16}", rec["dataset_id"])
        # 队列按上传顺序串行处理
        assert _wait_until(lambda: len(order) == 3)
        assert order == ["ds0", "ds1", "ds2"]
        assert all(re.fullmatch(r"[0-9a-f]{16}", g) for g in got_ids)
    finally:
        worker.stop()
        # 清理本测试的任务记录与队列残留,避免污染共享 db15 影响其他测试文件
        for tid in ids:
            store.delete(tid)
        store._r.delete("ingest:queue")
