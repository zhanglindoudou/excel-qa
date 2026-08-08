# docker/backend/app/task_store.py
import json
import time
import uuid
import redis


class TaskStore:
    """Redis 任务存储：入库/问答共用。key: {kind}:{task_id}，TTL 7 天。"""

    def __init__(self, redis_url: str, ttl: int = 7 * 86400):
        self._r = redis.Redis.from_url(redis_url, decode_responses=True)
        self.ttl = ttl

    def create(self, kind: str, **init) -> str:
        task_id = uuid.uuid4().hex[:12]
        rec = {
            "task_id": task_id, "kind": kind, "stage": "queued",
            "status": "pending", "error": None,
            "artifacts": {}, "meta": {},
            "created_at": time.time(), "updated_at": time.time(),
            **init,
        }
        self._r.setex(f"{kind}:{task_id}", self.ttl, json.dumps(rec, ensure_ascii=False))
        return task_id

    def update(self, task_id: str, **fields):
        key = self._find_key(task_id)
        if not key:
            return
        raw = self._r.get(key)
        rec = json.loads(raw)
        rec.update(fields)
        rec["updated_at"] = time.time()
        self._r.setex(key, self.ttl, json.dumps(rec, ensure_ascii=False))

    def get(self, task_id: str) -> dict | None:
        key = self._find_key(task_id)
        if not key:
            return None
        raw = self._r.get(key)
        return json.loads(raw) if raw else None

    def list(self, kind: str, limit: int = 50) -> list[dict]:
        keys = self._r.keys(f"{kind}:*")
        recs = []
        for k in keys:
            raw = self._r.get(k)
            if raw:
                recs.append(json.loads(raw))
        recs.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return recs[:limit]

    def _find_key(self, task_id: str) -> str | None:
        for kind in ("ingest", "ask"):
            k = f"{kind}:{task_id}"
            if self._r.exists(k):
                return k
        return None
