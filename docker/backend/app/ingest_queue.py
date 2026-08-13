# docker/backend/app/ingest_queue.py
# Excel 入库串行队列: 单 daemon 工作线程,一次只处理一个任务,严格 FIFO。
import asyncio
import inspect
import logging
import threading
import time

from app.config import settings
from app.ingest_service import run_ingest
from app.task_store import TaskStore

logger = logging.getLogger(__name__)


class IngestWorker:
    """从 Redis 队列 {kind}:queue 逐个取出任务串行执行(当前仅 ingest 使用)。

    - 取出的任务已删除/已被清扫标记失败 → 跳过
    - 执行期间心跳 touch_pending,防止排队任务等待超过 sweep_stale 阈值被误杀
    """

    def __init__(self, store: TaskStore, run_fn=None, poll_timeout: float = 1.0,
                 heartbeat_interval: float = 60.0):
        self._store = store
        self._run = run_fn or run_ingest
        self._poll_timeout = poll_timeout
        self._heartbeat_interval = heartbeat_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hb_thread: threading.Thread | None = None
        self._last_heartbeat = 0.0
        self._current: str | None = None  # 正在执行的任务 id(心跳 touch 用)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="ingest-worker",
                                        daemon=True)
        self._thread.start()
        # 心跳独立线程: 任务执行期间(单阶段可能 >30min)worker 线程被 _run 阻塞,
        # 无法在循环内发心跳,必须由独立线程 touch running 任务防 sweep_stale 误杀
        self._hb_thread = threading.Thread(target=self._heartbeat_loop,
                                           name="ingest-heartbeat", daemon=True)
        self._hb_thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None
        if self._hb_thread:
            self._hb_thread.join(timeout)
            self._hb_thread = None

    def _heartbeat_loop(self) -> None:
        while not self._stop.is_set():
            self._heartbeat_if_due()
            # 分段 sleep,stop() 时最多 0.5s 内退出
            for _ in range(max(1, int(self._heartbeat_interval * 2))):
                if self._stop.is_set():
                    return
                time.sleep(0.5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._heartbeat_if_due()
                tid = self._store.dequeue("ingest", timeout=self._poll_timeout)
                if not tid:
                    continue
                rec = self._store.get(tid)
                if not rec or rec.get("status") != "pending":
                    continue  # 已删除或已被清扫标记失败
                try:
                    self._current = tid
                    result = self._run(rec["task_id"],
                                       rec.get("dataset_id") or rec.get("dataset"),
                                       rec.get("dataset"),
                                       rec.get("upload_path"), rec.get("filename"),
                                       self._store)
                    if inspect.isawaitable(result):
                        asyncio.run(result)
                except Exception:
                    logger.exception("入库任务执行异常 task=%s", tid)
                    raise
                finally:
                    self._current = None
            except Exception:
                # Redis 瞬时故障(重启/网络抖动)会让 dequeue 抛 ConnectionError,
                # 若不兜住会直接终止 worker 线程、队列永久停摆。记录后 1s 重试。
                logger.exception("入库 worker 循环异常(1s 后重试)")
                time.sleep(1)
                continue

    def _heartbeat_if_due(self) -> None:
        now = time.time()
        if now - self._last_heartbeat < self._heartbeat_interval:
            return
        self._last_heartbeat = now
        try:
            n = self._store.touch_pending("ingest")
            if n:
                logger.debug("心跳: %s 个排队任务已刷新", n)
            if self._current:
                self._store.touch(self._current)
        except Exception:
            logger.exception("心跳刷新失败")


_worker: IngestWorker | None = None


def ensure_started() -> IngestWorker:
    """启动(或复用)全局入库 worker,幂等。app 启动时调用。"""
    global _worker
    if _worker is None:
        _worker = IngestWorker(TaskStore(settings.redis_url))
    _worker.start()
    return _worker
