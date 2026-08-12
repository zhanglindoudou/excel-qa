# docker/backend/app/task_store.py
import json
import logging
import time
import uuid
import redis

logger = logging.getLogger(__name__)

TASK_EVENT_CHANNEL = "qa:tasks"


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
        key = self._find_key(task_id)
        if not key:
            return None
        raw = self._r.get(key)
        return json.loads(raw) if raw else None

    def list(self, kind: str, limit: int = 50) -> list[dict]:
        recs = []
        for key in self._r.scan_iter(match=f"{kind}:*", count=100):
            raw = self._r.get(key)
            if raw:
                recs.append(json.loads(raw))
        recs.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return recs[:limit]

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

    def _find_key(self, task_id: str) -> str | None:
        idx_key = f"task_index:{task_id}"
        kind = self._r.get(idx_key)
        if not kind:
            return None
        data_key = f"{kind}:{task_id}"
        if self._r.exists(data_key):
            return data_key
        return None
