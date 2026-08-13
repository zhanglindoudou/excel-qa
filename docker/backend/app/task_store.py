# docker/backend/app/task_store.py
# 延迟注解求值：类方法名 list 会遮蔽内置 list（def _list(...) -> list[dict] 在
# 类体作用域注解求值时拿到方法函数而非内置类），__future__ 注解改为惰性字符串。
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
import redis

logger = logging.getLogger(__name__)

TASK_EVENT_CHANNEL = "qa:tasks"

# 进程内清扫节流（sweep_stale 在 list/get 上触发，避免高频 Redis 扫描）
_sweep_lock = threading.Lock()
_last_sweep_at = 0.0


class TaskStore:
    """Redis 任务存储：入库/问答共用。key: {kind}:{task_id}，索引 task_index:{task_id}，TTL 7 天。"""

    def __init__(self, redis_url: str, ttl: int = 7 * 86400):
        self._r = redis.Redis.from_url(redis_url, decode_responses=True)
        self.ttl = ttl

    def _broadcast(self, rec: dict) -> None:
        """状态写入成功后广播到事件 channel。失败只记日志，不阻断任务状态。"""
        try:
            self._r.publish(TASK_EVENT_CHANNEL, json.dumps(rec, ensure_ascii=False))
        except Exception:
            logger.exception("task 事件广播失败 task=%s", rec.get("task_id"))

    def create(self, kind: str, **init) -> str:
        task_id = uuid.uuid4().hex[:12]
        rec = {
            "task_id": task_id, "kind": kind, "stage": "queued",
            "status": "pending", "error": None,
            "artifacts": {}, "meta": {},
            "created_at": time.time(), "updated_at": time.time(),
            **init,
        }
        data_key = f"{kind}:{task_id}"
        idx_key = f"task_index:{task_id}"
        value = json.dumps(rec, ensure_ascii=False)
        pipe = self._r.pipeline()
        pipe.set(data_key, value, ex=self.ttl)
        pipe.set(idx_key, kind, ex=self.ttl)
        pipe.execute()
        self._broadcast(rec)
        return task_id

    def update(self, task_id: str, **fields):
        key = self._find_key(task_id)
        if not key:
            return
        raw = self._r.get(key)
        rec = json.loads(raw)
        rec.update(fields)
        rec["updated_at"] = time.time()
        value = json.dumps(rec, ensure_ascii=False)
        idx_key = f"task_index:{task_id}"
        pipe = self._r.pipeline()
        pipe.set(key, value, ex=self.ttl)
        pipe.expire(idx_key, self.ttl)
        pipe.execute()
        self._broadcast(rec)

    def get(self, task_id: str) -> dict | None:
        self.sweep_stale()
        key = self._find_key(task_id)
        if not key:
            return None
        raw = self._r.get(key)
        return json.loads(raw) if raw else None

    def list(self, kind: str, limit: int = 50) -> list[dict]:
        self.sweep_stale()
        return self._list(kind, limit)

    def _list(self, kind: str, limit: int = 50) -> list[dict]:
        recs = []
        for key in self._r.scan_iter(match=f"{kind}:*", count=100):
            if self._r.type(key) != "string":
                continue
            raw = self._r.get(key)
            if raw:
                recs.append(json.loads(raw))
        recs.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return recs[:limit]

    # ── 僵尸任务清扫 ──────────────────────────────────────────
    # 任务在 daemon 线程中执行，进程被杀/重启/异常退出后 Redis 记录会永远停在
    # running/pending：既无法删除（running 409）也不会自动流转。以下两个清扫
    # 兜底保证这类任务能被识别为失败，恢复可删除。

    def sweep_stale(self, kinds: tuple = ("ingest", "ask"),
                    stale_seconds: int = 1800, min_interval: int = 30) -> int:
        """把长时间无状态更新的 running/pending 任务标记为失败（僵尸任务）。

        进程内节流：min_interval 秒内最多扫描一次（list/get 高频调用时避免
        重复 Redis 扫描）。返回标记数量。
        """
        global _last_sweep_at
        now = time.time()
        with _sweep_lock:
            if now - _last_sweep_at < min_interval:
                return 0
            _last_sweep_at = now
        marked = 0
        for kind in kinds:
            for rec in self._list(kind, limit=1000):
                if rec.get("status") not in ("running", "pending"):
                    continue
                age = now - rec.get("updated_at", 0)
                if age > stale_seconds:
                    logger.warning("僵尸任务标记失败 kind=%s task=%s dataset=%r 已%s %.0fs",
                                   kind, rec.get("task_id"), rec.get("dataset"),
                                   "运行" if rec.get("status") == "running" else "排队",
                                   age)
                    self.update(rec["task_id"], status="error", stage="failed",
                                error="任务进程已中断（服务重启或异常退出），已标记为失败，可删除")
                    marked += 1
        if marked:
            logger.warning("僵尸任务清扫：共标记 %s 个失败", marked)
        return marked

    def sweep_after_restart(self, kinds: tuple = ("ingest", "ask")) -> int:
        """进程重启后调用：所有在途任务（daemon 线程）已随进程死亡，直接标记失败。"""
        marked = 0
        for kind in kinds:
            for rec in self._list(kind, limit=1000):
                if rec.get("status") in ("running", "pending"):
                    logger.warning("重启清扫 kind=%s task=%s dataset=%r status=%s stage=%s",
                                   kind, rec.get("task_id"), rec.get("dataset"),
                                   rec.get("status"), rec.get("stage"))
                    self.update(rec["task_id"], status="error", stage="failed",
                                error="服务重启，任务进程中断，已标记为失败，可删除")
                    marked += 1
        if marked:
            logger.warning("重启清扫：共标记 %s 个在途任务失败", marked)
        return marked

    def delete(self, task_id: str) -> bool:
        """删除任务记录（data key + index key）。不存在返回 False。"""
        key = self._find_key(task_id)
        if not key:
            return False
        idx_key = f"task_index:{task_id}"
        pipe = self._r.pipeline()
        pipe.delete(key)
        pipe.delete(idx_key)
        pipe.execute()
        return True

    # ── 串行队列 ──────────────────────────────────────────────
    # {kind}:queue 为 FIFO 列表(入库/问答共用接口;当前仅 ingest 使用)。
    # 注意: list/_list 扫描 {kind}:* 时对 list 类型 key 执行 r.get 返回 None,
    # 会被 `if raw:` 过滤,不会混入任务记录。

    def enqueue(self, kind: str, task_id: str) -> None:
        """把任务 id 追加到 {kind} 队列队尾。"""
        self._r.rpush(f"{kind}:queue", task_id)

    def dequeue(self, kind: str, timeout: float = 1.0) -> str | None:
        """从 {kind} 队列队首取一个任务 id(BLPOP,超时返回 None)。"""
        res = self._r.blpop([f"{kind}:queue"], timeout=timeout)
        return res[1] if res else None

    def touch_pending(self, kind: str) -> int:
        """静默刷新 {kind} 全部 pending 任务的 updated_at,防止长时间排队被
        sweep_stale 误杀。只写不广播,返回刷新数量。"""
        n = 0
        now = time.time()
        for key in self._r.scan_iter(match=f"{kind}:*", count=100):
            if self._r.type(key) != "string":
                continue
            raw = self._r.get(key)
            if not raw:
                continue
            rec = json.loads(raw)
            if rec.get("status") != "pending":
                continue
            rec["updated_at"] = now
            self._r.set(key, json.dumps(rec, ensure_ascii=False), ex=self.ttl)
            n += 1
        return n

    def touch(self, task_id: str) -> bool:
        """静默刷新单个任务 updated_at(不广播),供 worker 心跳保护运行中的任务:
        单阶段长时间无 update(大文件+LLM 修正循环)时避免被 sweep_stale 误标失败。
        任务不存在返回 False。"""
        key = self._find_key(task_id)
        if not key:
            return False
        raw = self._r.get(key)
        if not raw:
            return False
        rec = json.loads(raw)
        rec["updated_at"] = time.time()
        self._r.set(key, json.dumps(rec, ensure_ascii=False), ex=self.ttl)
        return True

    def _find_key(self, task_id: str) -> str | None:
        idx_key = f"task_index:{task_id}"
        kind = self._r.get(idx_key)
        if not kind:
            return None
        data_key = f"{kind}:{task_id}"
        if self._r.exists(data_key):
            return data_key
        return None
