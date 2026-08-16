# -*- coding: utf-8 -*-
"""RAG 问答任务内存存储：线程安全的状态机、中间产物、30 分钟自动清理。

Design Doc §3 定义的任务记录结构：
{
  "task_id": "...", "stage": "...", "created_at": "...", "updated_at": "...",
  "artifacts": { "original_query", "rewritten_query", "candidates": [...],
                 "best": {...}, "sql", "columns", "rows", "answer",
                 "source_excel", "topic" },
  "meta": { "rewrite_ok": bool, "rerank_used": bool, "answer_ok": bool, "error": str|None }
}
"""

import threading
import time
import uuid


_tasks: dict[str, dict] = {}
_lock = threading.Lock()


def create_task(query, dataset=None, task_id=None):
    """创建新任务记录，返回 task_id。

    task_id: 外部调用方（backend ask_service）已有任务 ID 时传入，
    保证 skill 内存任务与 Redis 任务对齐（否则 rewrite 的 entities 等
    中间产物 update 静默失败，实体闸门等依赖中间状态的功能失效）。
    """
    task_id = task_id or uuid.uuid4().hex[:12]
    now = time.time()
    with _lock:
        _tasks[task_id] = {
            "task_id": task_id,
            "stage": "queued",
            "created_at": now,
            "updated_at": now,
            "artifacts": {
                "original_query": query,
                "dataset": dataset,
                "rewritten_query": None,
                "candidates": [],
                "best": None,
                "sql": None,
                "columns": [],
                "rows": [],
                "answer": None,
                "source_excel": None,
                "topic": None,
            },
            "meta": {
                "rewrite_ok": False,
                "rerank_used": False,
                "answer_ok": False,
                "error": None,
            },
        }
    return task_id


def get_task(task_id):
    """获取任务记录，不存在返回 None。"""
    with _lock:
        return _tasks.get(task_id)


def update_task(task_id, **fields):
    """更新任务字段（stage、artifacts.*、meta.*）。对 ephemeral 字段做浅合并。

    Args:
        task_id: 任务 ID
        **fields: 要更新的字段，支持嵌套：
            stage, meta, artifacts 直接合并
            artifacts.xxx 通过 artifacts__xxx=value 设置
            meta.xxx 通过 meta__xxx=value 设置
    """
    with _lock:
        task = _tasks.get(task_id)
        if not task:
            return
        task["updated_at"] = time.time()
        if "stage" in fields:
            task["stage"] = fields["stage"]
        if "meta" in fields:
            task["meta"].update(fields["meta"])
        if "artifacts" in fields:
            task["artifacts"].update(fields["artifacts"])
        # 支持扁平化设置：artifacts__xxx、meta__xxx
        for key, value in fields.items():
            if key.startswith("artifacts__"):
                inner_key = key[len("artifacts__"):]
                task["artifacts"][inner_key] = value
            elif key.startswith("meta__"):
                inner_key = key[len("meta__"):]
                task["meta"][inner_key] = value


def cleanup_expired(max_age_seconds=1800):
    """清理超时任务（默认 30 分钟无轮询），返回清理数量。"""
    now = time.time()
    cutoff = now - max_age_seconds
    removed = 0
    with _lock:
        expired = [tid for tid, t in _tasks.items() if t["updated_at"] < cutoff]
        for tid in expired:
            del _tasks[tid]
            removed += 1
    return removed


def _clear_all():
    """（仅测试用）清空所有任务。"""
    with _lock:
        _tasks.clear()
