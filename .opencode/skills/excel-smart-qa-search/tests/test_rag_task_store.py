# -*- coding: utf-8 -*-
"""rag_task_store 测试：create_task / get_task / update_task / cleanup_expired / _clear_all"""
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import rag_task_store


# ============================================================
# fixtures
# ============================================================

@pytest.fixture(autouse=True)
def _clean_store():
    """每个测试前后清空 store，避免状态泄漏。"""
    rag_task_store._clear_all()
    yield
    rag_task_store._clear_all()


# ============================================================
# create_task
# ============================================================

def test_create_task_returns_12_hex_chars():
    """create_task 返回 12 位十六进制 task_id"""
    tid = rag_task_store.create_task("test query")
    assert len(tid) == 12
    assert all(c in "0123456789abcdef" for c in tid)


def test_create_task_stage_is_queued():
    """create_task 初始 stage 为 'queued'"""
    tid = rag_task_store.create_task("test query")
    task = rag_task_store.get_task(tid)
    assert task["stage"] == "queued"


def test_create_task_sets_original_query_and_dataset():
    """create_task 将 query 和 dataset 存入 artifacts"""
    tid = rag_task_store.create_task("hello world", dataset="my_dataset")
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["original_query"] == "hello world"
    assert task["artifacts"]["dataset"] == "my_dataset"


def test_create_task_dataset_defaults_to_none():
    """create_task 不传 dataset → artifacts.dataset 为 None"""
    tid = rag_task_store.create_task("q")
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["dataset"] is None


def test_create_task_meta_defaults():
    """create_task 的 meta 默认值正确"""
    tid = rag_task_store.create_task("q")
    task = rag_task_store.get_task(tid)
    assert task["meta"]["rewrite_ok"] is False
    assert task["meta"]["rerank_used"] is False
    assert task["meta"]["answer_ok"] is False
    assert task["meta"]["error"] is None


def test_create_task_artifacts_defaults():
    """create_task 的 artifacts 初始值正确"""
    tid = rag_task_store.create_task("q")
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["rewritten_query"] is None
    assert task["artifacts"]["candidates"] == []
    assert task["artifacts"]["best"] is None
    assert task["artifacts"]["sql"] is None
    assert task["artifacts"]["columns"] == []
    assert task["artifacts"]["rows"] == []
    assert task["artifacts"]["answer"] is None
    assert task["artifacts"]["source_excel"] is None
    assert task["artifacts"]["topic"] is None


def test_create_task_has_created_at_and_updated_at():
    """create_task 设置了 created_at 和 updated_at 时间戳"""
    before = time.time()
    tid = rag_task_store.create_task("q")
    after = time.time()
    task = rag_task_store.get_task(tid)
    assert before <= task["created_at"] <= after
    assert before <= task["updated_at"] <= after
    assert task["created_at"] == task["updated_at"]


# ============================================================
# get_task
# ============================================================

def test_get_task_returns_dict_for_existing():
    """get_task 存在 → 返回 dict"""
    tid = rag_task_store.create_task("q")
    task = rag_task_store.get_task(tid)
    assert isinstance(task, dict)
    assert task["task_id"] == tid


def test_get_task_returns_none_for_missing():
    """get_task 不存在 → 返回 None"""
    assert rag_task_store.get_task("nonexistent") is None


# ============================================================
# update_task — stage
# ============================================================

def test_update_task_stage():
    """update_task(stage=...) 更新 stage"""
    tid = rag_task_store.create_task("q")
    rag_task_store.update_task(tid, stage="rewriting")
    assert rag_task_store.get_task(tid)["stage"] == "rewriting"


# ============================================================
# update_task — direct meta merge
# ============================================================

def test_update_task_meta_direct_merge():
    """update_task(meta={...}) 对 meta 做浅合并"""
    tid = rag_task_store.create_task("q")
    rag_task_store.update_task(tid, meta={"rewrite_ok": True, "error": "something"})
    task = rag_task_store.get_task(tid)
    assert task["meta"]["rewrite_ok"] is True
    assert task["meta"]["error"] == "something"
    # 未传的字段保持原值
    assert task["meta"]["rerank_used"] is False
    assert task["meta"]["answer_ok"] is False


# ============================================================
# update_task — direct artifacts merge
# ============================================================

def test_update_task_artifacts_direct_merge():
    """update_task(artifacts={...}) 对 artifacts 做浅合并"""
    tid = rag_task_store.create_task("q")
    rag_task_store.update_task(tid, artifacts={"sql": "SELECT 1", "answer": "ok"})
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["sql"] == "SELECT 1"
    assert task["artifacts"]["answer"] == "ok"
    # 未传的字段保持原值
    assert task["artifacts"]["original_query"] == "q"


# ============================================================
# update_task — flattened artifacts__xxx
# ============================================================

def test_update_task_artifacts_flattened():
    """update_task(artifacts__xxx=value) 设置单个 artifacts 字段"""
    tid = rag_task_store.create_task("q")
    rag_task_store.update_task(tid, artifacts__rewritten_query="rewritten",
                                     artifacts__sql="SELECT 2")
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["rewritten_query"] == "rewritten"
    assert task["artifacts"]["sql"] == "SELECT 2"


# ============================================================
# update_task — flattened meta__xxx
# ============================================================

def test_update_task_meta_flattened():
    """update_task(meta__xxx=value) 设置单个 meta 字段"""
    tid = rag_task_store.create_task("q")
    rag_task_store.update_task(tid, meta__rewrite_ok=True,
                                     meta__error="some error")
    task = rag_task_store.get_task(tid)
    assert task["meta"]["rewrite_ok"] is True
    assert task["meta"]["error"] == "some error"


# ============================================================
# update_task — updated_at changes
# ============================================================

def test_update_task_changes_updated_at():
    """update_task 之后 updated_at 发生变化"""
    tid = rag_task_store.create_task("q")
    original_updated = rag_task_store.get_task(tid)["updated_at"]
    time.sleep(0.01)  # 确保时间推进
    rag_task_store.update_task(tid, stage="rewriting")
    new_updated = rag_task_store.get_task(tid)["updated_at"]
    assert new_updated > original_updated


# ============================================================
# update_task — non-existent task is no-op
# ============================================================

def test_update_task_nonexistent_no_error():
    """update_task 对不存在的 task_id 不抛异常"""
    # 不应该抛出任何异常
    rag_task_store.update_task("nonexistent", stage="done")
    rag_task_store.update_task("nonexistent", artifacts__sql="x")
    rag_task_store.update_task("nonexistent", meta={"error": "nope"})


# ============================================================
# cleanup_expired
# ============================================================

def test_cleanup_expired_removes_old_tasks():
    """cleanup_expired 清理超过 max_age 的任务"""
    tid = rag_task_store.create_task("q")
    # 手动将 updated_at 改到很久以前
    with rag_task_store._lock:
        rag_task_store._tasks[tid]["updated_at"] = 0  # epoch
    removed = rag_task_store.cleanup_expired(max_age_seconds=1)
    assert removed == 1
    assert rag_task_store.get_task(tid) is None


def test_cleanup_expired_keeps_fresh_tasks():
    """cleanup_expired 保留未超时的任务"""
    tid = rag_task_store.create_task("q")
    removed = rag_task_store.cleanup_expired(max_age_seconds=999999)
    assert removed == 0
    assert rag_task_store.get_task(tid) is not None


def test_cleanup_expired_default_max_age():
    """cleanup_expired 默认 max_age_seconds=1800"""
    tid = rag_task_store.create_task("q")
    with rag_task_store._lock:
        rag_task_store._tasks[tid]["updated_at"] = 0
    # 默认 1800s，epoch 距今远超 1800 → 应清理
    removed = rag_task_store.cleanup_expired()
    assert removed == 1


def test_cleanup_expired_returns_count():
    """cleanup_expired 返回清理数量"""
    # 创建 3 个任务，全部设为过期
    tids = [rag_task_store.create_task("q") for _ in range(3)]
    with rag_task_store._lock:
        for tid in tids:
            rag_task_store._tasks[tid]["updated_at"] = 0
    removed = rag_task_store.cleanup_expired(max_age_seconds=1)
    assert removed == 3


# ============================================================
# _clear_all
# ============================================================

def test_clear_all_empties_store():
    """_clear_all 清空所有任务"""
    rag_task_store.create_task("q1")
    rag_task_store.create_task("q2")
    assert len(rag_task_store._tasks) == 2
    rag_task_store._clear_all()
    assert len(rag_task_store._tasks) == 0


# ============================================================
# thread-safety smoke test
# ============================================================

def test_thread_safety_smoke():
    """多线程并发 create_task + update_task 无异常，任务数据完整"""
    NUM_THREADS = 20
    TASKS_PER_THREAD = 5
    errors = []

    def worker(thread_id):
        try:
            for i in range(TASKS_PER_THREAD):
                tid = rag_task_store.create_task(
                    f"query-{thread_id}-{i}",
                    dataset=f"ds-{thread_id}"
                )
                rag_task_store.update_task(
                    tid,
                    stage="rewriting",
                    artifacts__rewritten_query=f"rw-{thread_id}-{i}",
                    meta__rewrite_ok=True,
                )
        except Exception as e:
            errors.append(f"thread-{thread_id}: {e}")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(NUM_THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0, f"errors: {errors}"
    # 所有任务都应存在
    tasks = dict(rag_task_store._tasks)  # 快照
    assert len(tasks) == NUM_THREADS * TASKS_PER_THREAD
    for task in tasks.values():
        assert task["stage"] == "rewriting"
        assert task["meta"]["rewrite_ok"] is True
        assert task["artifacts"]["rewritten_query"] is not None


def test_create_task_with_explicit_task_id():
    """回归：外部调用方（backend ask_service）可指定 task_id 创建内存任务——
    此前未创建导致 rewrite 的 entities 等中间产物 update 静默失败，
    实体闸门在生产链路从未生效（跨数据集串扰根因）。"""
    from scripts.rag_task_store import create_task, get_task
    tid = create_task("测试问题", dataset="ds1", task_id="fixedtask000001")
    assert tid == "fixedtask000001"
    task = get_task(tid)
    assert task["artifacts"]["original_query"] == "测试问题"
    assert task["artifacts"]["dataset"] == "ds1"
