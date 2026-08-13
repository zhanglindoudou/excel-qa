# Excel 上传排队 + 文件自动替换 + 折叠侧边栏 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Excel 入库任务串行排队处理;上传新文件自动替换旧文件;折叠侧边栏改为居中正方形图标按钮。

**Architecture:** 后端用 Redis List(`ingest:queue`)做 FIFO 队列 + 单 daemon 工作线程(`IngestWorker`)串行执行 `run_ingest`;前端 el-upload 隐藏内置文件列表改为自绘 chip,文件选择状态提取为可测试 composable;侧边栏折叠态 CSS 改为固定 40px 居中按钮。

**Tech Stack:** Python 3.12 / FastAPI / Redis(已有 TaskStore)、Vue 3 / Element Plus 2.14 / vitest(node 环境)、pytest。

## Global Constraints

- **后端测试命令**(必须从 `docker/backend` 目录执行,完整环境变量见下;`.`venv 3.12 + `.pylib`(已从 qa-backend 容器同步 py312 包,`docker cp qa-backend:/usr/local/lib/python3.12/site-packages/. .pylib/`)):

```bash
MINIO_IP=$(docker inspect my_minio --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa \
SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search \
PGHOST=localhost PGUSER=vector_admin PGPASSWORD='MySecurePassword123!' PGDATABASE=excel_qa \
MINIO_ENDPOINT=$MINIO_IP:9001 MINIO_ACCESS_KEY=superadmin MINIO_SECRET_KEY='137305zhang..' \
REDIS_URL=redis://localhost:6379/15 WORK_DIR=/tmp/qa_work ASSETS_DIR=/tmp/qa_assets \
PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/<文件> -q
```

- **已知既有失败(基线 116 通过 / 2 失败,与本次改动无关)**: `tests/test_ingest_service.py::test_analysis1_extra_rules_contains_required_keywords` 与 `test_analysis2_table_rules_contains_required_keywords` — 断言 `dim_hotel` 等旧关键词,skill 内容已更新导致漂移。回归时如实记录,不要为了"变绿"修改这些断言。
- **前端测试命令**(必须从 `docker/frontend` 目录执行): `npm test`(vitest run,`environment: 'node'`,无 jsdom)
- **Redis**: 测试一律用 `redis://localhost:6379/15`(conftest 已 session 级 flushdb;wenshu-redis 需运行中)
- **run_ingest 签名**: `async def run_ingest(task_id, dataset, excel_path, upload_name, store)`(async!worker 调用需 `asyncio.run`)
- **提交信息**: 每次 commit 末尾带 `Co-Authored-By: Claude <noreply@anthropic.com>`;只 add 本任务相关文件,绝不夹带未提交的工作区改动(当前工作区有他人未提交改动,`git add` 时必须精确到文件)
- **不新增任何依赖**
- 每个任务必须: 先写失败测试 → 跑通确认红 → 实现 → 跑通确认绿 → commit

---

### Task 1: TaskStore 队列与心跳方法

**Files:**
- Modify: `docker/backend/app/task_store.py`(在 `delete` 方法后追加 3 个方法)
- Test: `docker/backend/tests/test_task_store.py`(追加 5 个测试)

**Interfaces:**
- Consumes: 现有 `TaskStore(redis_url)`、`create(kind, **init)`、`update(task_id, **fields)`、`get(task_id)`
- Produces:
  - `enqueue(kind: str, task_id: str) -> None` — RPUSH 到 `{kind}:queue`(队尾)
  - `dequeue(kind: str, timeout: float = 1.0) -> str | None` — BLPOP 队首,超时返回 None
  - `touch_pending(kind: str) -> int` — 静默刷新全部 pending 任务的 `updated_at`(不广播),返回刷新数

- [ ] **Step 1: 写失败测试**

在 `tests/test_task_store.py` 末尾追加:

```python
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/backend && PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/test_task_store.py -q`
Expected: `AttributeError: 'TaskStore' object has no attribute 'enqueue'` — FAIL

- [ ] **Step 3: 实现**

在 `docker/backend/app/task_store.py` 的 `delete` 方法之后追加:

```python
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
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/backend && PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/test_task_store.py -q`
Expected: 全部 PASS(原有 7 个 + 新 5 个)

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa/docker/backend
git add app/task_store.py tests/test_task_store.py
git commit -m "$(cat <<'EOF'
feat: TaskStore 增加串行队列 enqueue/dequeue 与静默心跳 touch_pending

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 2: IngestWorker 串行工作线程

**Files:**
- Create: `docker/backend/app/ingest_queue.py`
- Test: `docker/backend/tests/test_ingest_queue.py`

**Interfaces:**
- Consumes: Task 1 的 `enqueue/dequeue/touch_pending`;`run_ingest(task_id, dataset, excel_path, upload_name, store)`(async,来自 `app.ingest_service`)
- Produces:
  - `class IngestWorker(store: TaskStore, run_fn=None, poll_timeout=1.0, heartbeat_interval=60.0)`
  - 方法: `start() -> None`(幂等)、`stop(timeout=5.0) -> None`、属性 `running -> bool`
  - `ensure_started() -> IngestWorker`(模块级单例,main.py 用)
- 行为: 从 `dequeue("ingest")` 取任务;任务不存在或 `status != "pending"` 时跳过;每 `heartbeat_interval` 秒调 `touch_pending("ingest")`

- [ ] **Step 1: 写失败测试**

创建 `tests/test_ingest_queue.py`:

```python
# docker/backend/tests/test_ingest_queue.py
import json
import time

import pytest

from app.ingest_queue import IngestWorker
from app.task_store import TaskStore

TEST_REDIS_URL = "redis://localhost:6379/15"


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
    for name in ("a", "b", "c"):
        tid = store.create("ingest", dataset=name, filename=f"{name}.xlsx",
                           upload_path=f"/tmp/{name}.xlsx")
        store.enqueue("ingest", tid)
        ids.append(tid)
    order = []

    def fake_run(tid, dataset, path, filename, st):
        order.append(dataset)
        st.update(tid, stage="done", status="success")

    worker = IngestWorker(store, run_fn=fake_run, poll_timeout=0.05)
    worker.start()
    try:
        assert _wait_until(lambda: len(order) == 3)
        assert order == ["a", "b", "c"]
        for tid in ids:
            assert store.get(tid)["status"] == "success"
    finally:
        worker.stop()


def test_worker_runs_one_task_at_a_time(store):
    import threading
    for name in ("a", "b"):
        tid = store.create("ingest", dataset=name, upload_path=f"/tmp/{name}.xlsx")
        store.enqueue("ingest", tid)
    lock = threading.Lock()
    running = 0
    max_running = 0

    def fake_run(tid, dataset, path, filename, st):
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
    deleted = store.create("ingest", dataset="del")
    store.enqueue("ingest", deleted)
    store.delete(deleted)
    failed = store.create("ingest", dataset="fail")
    store.enqueue("ingest", failed)
    store.update(failed, stage="failed", status="error", error="swept")
    ok = store.create("ingest", dataset="ok", upload_path="/tmp/ok.xlsx")
    store.enqueue("ingest", ok)
    order = []

    def fake_run(tid, dataset, path, filename, st):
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


def test_heartbeat_keeps_pending_task_alive_against_sweep(store):
    tid = store.create("ingest", dataset="long-wait")  # pending,不在队列中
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/backend && PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/test_ingest_queue.py -q`
Expected: `ModuleNotFoundError: No module named 'app.ingest_queue'` — FAIL

- [ ] **Step 3: 实现 IngestWorker**

创建 `docker/backend/app/ingest_queue.py`:

```python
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
        self._last_heartbeat = 0.0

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

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._heartbeat_if_due()
            tid = self._store.dequeue("ingest", timeout=self._poll_timeout)
            if not tid:
                continue
            rec = self._store.get(tid)
            if not rec or rec.get("status") != "pending":
                continue  # 已删除或已被清扫标记失败
            try:
                result = self._run(rec["task_id"], rec["dataset"],
                                   rec.get("upload_path"), rec.get("filename"),
                                   self._store)
                if inspect.isawaitable(result):
                    asyncio.run(result)
            except Exception:
                logger.exception("入库任务执行异常 task=%s", tid)

    def _heartbeat_if_due(self) -> None:
        now = time.time()
        if now - self._last_heartbeat < self._heartbeat_interval:
            return
        self._last_heartbeat = now
        try:
            n = self._store.touch_pending("ingest")
            if n:
                logger.debug("心跳: %s 个排队任务已刷新", n)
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
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/backend && PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/test_ingest_queue.py -q`
Expected: 5 个测试全部 PASS

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa/docker/backend
git add app/ingest_queue.py tests/test_ingest_queue.py
git commit -m "$(cat <<'EOF'
feat: IngestWorker 串行入库工作线程(FIFO + 跳过无效任务 + 心跳保活)

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 3: API 接线(上传入队 + 启动 worker)

**Files:**
- Modify: `docker/backend/app/routers/ingest.py`
- Modify: `docker/backend/app/main.py`
- Test: `docker/backend/tests/test_ingest_queue.py`(追加 1 个 API 级测试)

**Interfaces:**
- Consumes: Task 1 的 `store.enqueue("ingest", tid)`;Task 2 的 `ensure_started()`
- Produces: `POST /api/ingest` 行为变化 — 不再起线程,改为入队并立即返回 `{task_id}`;任务记录带 `upload_path` 字段

- [ ] **Step 1: 写失败测试**

在 `tests/test_ingest_queue.py` 末尾追加(文件头部补充 import):

```python
import io

from fastapi.testclient import TestClient
from app.main import app  # 必须先 import(触发 routers/ask → ask_service 的 sys.path.insert(skill_search))
from app.routers import ingest as ingest_router
from app.config import settings
```

测试函数:

```python
def test_upload_endpoint_enqueues_and_worker_processes(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "work_dir", str(tmp_path))
    store = TaskStore(TEST_REDIS_URL)
    monkeypatch.setattr(ingest_router, "store", store)  # 路由用 db15 store
    order = []

    def fake_run(tid, dataset, path, filename, st):
        order.append(dataset)
        st.update(tid, stage="done", status="success")

    worker = IngestWorker(store, run_fn=fake_run, poll_timeout=0.05)
    worker.start()
    try:
        c = TestClient(app)
        ids = []
        for i in range(3):
            r = c.post("/api/ingest", files={
                "file": (f"f{i}.xlsx", io.BytesIO(b"fake"),
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            }, data={"dataset": f"ds{i}"})
            assert r.status_code == 200, r.text
            ids.append(r.json()["task_id"])
        # 初始 pending/queued,且带 upload_path
        for tid in ids:
            rec = store.get(tid)
            assert rec["status"] == "pending"
            assert rec["stage"] == "queued"
            assert rec["upload_path"].startswith(str(tmp_path))
        # 队列按上传顺序串行处理
        assert _wait_until(lambda: len(order) == 3)
        assert order == ["ds0", "ds1", "ds2"]
    finally:
        worker.stop()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/backend && PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/test_ingest_queue.py::test_upload_endpoint_enqueues_and_worker_processes -q`
Expected: FAIL(上传后任务没有 upload_path / worker 未消费,`_wait_until` 超时)

- [ ] **Step 3: 实现**

修改 `docker/backend/app/routers/ingest.py`:

1. 删除不再使用的 import: `import asyncio` 和 `import threading`(确认文件内无其他使用处)
2. 删除 `from app.ingest_service import run_ingest`
3. `create_ingest` 改为:

```python
    ext = os.path.splitext(file.filename or "")[1]
    upload_dir = os.path.join(settings.work_dir, "uploads")
    os.makedirs(upload_dir, exist_ok=True)
    path = os.path.join(upload_dir, f"{tid}{ext}")
    with open(path, "wb") as f:
        f.write(await file.read())
    store.update(tid, upload_path=path)  # 记录落盘路径(worker 据此执行)
    store.enqueue("ingest", tid)
    logger.info("上传入库 task=%s dataset=%s file=%s size=%s -> %s (已入队)",
                tid, dataset, file.filename, os.path.getsize(path), path)
    return {"task_id": tid}
```

注意: `store.create` 保持原样(只传 dataset/filename),`upload_path` 用 `store.update` 在文件落盘后写入(避免 create 时路径尚未确定)。

修改 `docker/backend/app/main.py`:

```python
from app.ingest_queue import ensure_started
```

在 `startup_check` 函数末尾追加:

```python
    # 启动入库队列工作线程(幂等;失败不阻断服务启动,排队任务会停留在 pending)
    try:
        ensure_started()
    except Exception:
        logger.exception("入库队列 worker 启动失败(不影响服务启动)")
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/backend && PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/test_ingest_queue.py tests/test_api.py tests/test_task_store.py -q`
Expected: 全部 PASS

- [ ] **Step 5: 回归其他后端测试**

Run: `cd /data/excel-smart-qa/docker/backend && PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/ -q`
Expected: 全部 PASS(含 test_ingest_events_api.py 的 uvicorn 子进程测试,约 1-2 分钟;若子进程测试因环境问题失败,记录输出并在最终回归任务重试)

- [ ] **Step 6: 提交**

```bash
cd /data/excel-smart-qa/docker/backend
git add app/routers/ingest.py app/main.py tests/test_ingest_queue.py
git commit -m "$(cat <<'EOF'
feat: 上传 API 改为入队执行 + 启动时拉起 IngestWorker

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 4: 前端 useIngestUpload + queuePosition + STATUS_LABELS

**Files:**
- Create: `docker/frontend/src/composables/useIngestUpload.js`
- Modify: `docker/frontend/src/stages.js`
- Test: `docker/frontend/src/__tests__/useIngestUpload.test.js`

**Interfaces:**
- Consumes: Vue `ref`;现有 `src/stages.js`(含 `STAGE_LABELS`)
- Produces:
  - `useIngestUpload()` 返回 `{ file, dataset, submitting, status, stage, error, taskId, onNewFile, removeFile, onSubmitting, onSubmitted, onStage, onDone, resetForNextUpload }`
    - `status`: `'idle' | 'submitting' | 'queued' | 'running' | 'success' | 'error'`
    - `onNewFile(raw)` — 直接替换 `file`(核心需求: 无需先移除)
    - `onSubmitted(taskId)` — 置 queued;`onStage({stage, status?, error?})` — running/error 转变;`onDone({status, stage, error})`
    - `resetForNextUpload()` — 清空 file(保留 dataset),提交成功后调用
  - `queuePosition(tasks, taskId) -> number | null` — created_at 更早的 pending 任务数 + 1
  - `STATUS_LABELS`(stages.js): `{ pending: '排队中', running: '处理中', success: '完成', error: '失败' }`

- [ ] **Step 1: 写失败测试**

创建 `docker/frontend/src/__tests__/useIngestUpload.test.js`:

```js
import { describe, it, expect } from 'vitest'
import { useIngestUpload, queuePosition } from '../composables/useIngestUpload'
import { STATUS_LABELS } from '../stages'

describe('useIngestUpload 文件选择', () => {
  it('选择新文件直接替换旧文件(无需先移除)', () => {
    const u = useIngestUpload()
    u.onNewFile({ name: 'a.xlsx', size: 10 })
    u.onNewFile({ name: 'b.xlsx', size: 20 })
    expect(u.file.value.name).toBe('b.xlsx')
    expect(u.file.value.size).toBe(20)
  })

  it('替换后清空任务状态', () => {
    const u = useIngestUpload()
    u.onNewFile({ name: 'a.xlsx' })
    u.onSubmitted('t1')
    u.onStage({ stage: 'parsing', status: 'running' })
    u.onNewFile({ name: 'b.xlsx' })
    expect(u.status.value).toBe('idle')
    expect(u.taskId.value).toBe('')
    expect(u.stage.value).toBe('')
  })

  it('removeFile 清除文件与状态', () => {
    const u = useIngestUpload()
    u.onNewFile({ name: 'a.xlsx' })
    u.removeFile()
    expect(u.file.value).toBeNull()
    expect(u.status.value).toBe('idle')
  })
})

describe('useIngestUpload 任务状态机', () => {
  it('onSubmitted 进入排队状态', () => {
    const u = useIngestUpload()
    u.onNewFile({ name: 'a.xlsx' })
    u.onSubmitting()
    expect(u.submitting.value).toBe(true)
    u.onSubmitted('t1')
    expect(u.submitting.value).toBe(false)
    expect(u.status.value).toBe('queued')
    expect(u.taskId.value).toBe('t1')
  })

  it('onStage 切到 running', () => {
    const u = useIngestUpload()
    u.onSubmitted('t1')
    u.onStage({ stage: 'parsing', status: 'running' })
    expect(u.status.value).toBe('running')
    expect(u.stage.value).toBe('parsing')
  })

  it('onDone 成功/失败', () => {
    const u = useIngestUpload()
    u.onSubmitted('t1')
    u.onDone({ status: 'success', stage: 'done' })
    expect(u.status.value).toBe('success')
    const v = useIngestUpload()
    v.onSubmitted('t2')
    v.onDone({ status: 'error', stage: 'failed', error: 'boom' })
    expect(v.status.value).toBe('error')
    expect(v.error.value).toBe('boom')
  })

  it('resetForNextUpload 清空文件保留数据集', () => {
    const u = useIngestUpload()
    u.dataset.value = 'ds1'
    u.onNewFile({ name: 'a.xlsx' })
    u.resetForNextUpload()
    expect(u.file.value).toBeNull()
    expect(u.dataset.value).toBe('ds1')
  })
})

describe('queuePosition 队位计算', () => {
  const mk = (id, status, created) => ({ task_id: id, status, created_at: created })

  it('排队中的任务返回正确位置', () => {
    const tasks = [mk('a', 'running', 1), mk('b', 'pending', 2), mk('c', 'pending', 3)]
    expect(queuePosition(tasks, 'b')).toBe(1)
    expect(queuePosition(tasks, 'c')).toBe(2)
  })

  it('无序列表按 created_at 计算', () => {
    const tasks = [mk('c', 'pending', 3), mk('a', 'pending', 1), mk('b', 'pending', 2)]
    expect(queuePosition(tasks, 'c')).toBe(3)
  })

  it('已完成任务不影响位置', () => {
    const tasks = [mk('a', 'success', 1), mk('b', 'pending', 2), mk('c', 'pending', 3)]
    expect(queuePosition(tasks, 'c')).toBe(2)
  })

  it('未知 task_id 返回 null', () => {
    expect(queuePosition([], 'nope')).toBeNull()
  })
})

describe('STATUS_LABELS', () => {
  it('覆盖四种状态', () => {
    expect(STATUS_LABELS.pending).toBe('排队中')
    expect(STATUS_LABELS.running).toBe('处理中')
    expect(STATUS_LABELS.success).toBe('完成')
    expect(STATUS_LABELS.error).toBe('失败')
  })
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run src/__tests__/useIngestUpload.test.js`
Expected: FAIL(`Cannot find module`)

- [ ] **Step 3: 实现**

创建 `docker/frontend/src/composables/useIngestUpload.js`:

```js
import { ref } from 'vue'

/**
 * 上传文件选择 + 任务状态机(纯状态,不含 SSE/HTTP)。
 * IngestPage 负责把 SSE 事件转成 onStage/onDone 等调用。
 * 核心需求: onNewFile 直接替换旧文件,无需先移除。
 */
export function useIngestUpload() {
  const file = ref(null)
  const dataset = ref('')
  const submitting = ref(false)
  const status = ref('idle') // idle | submitting | queued | running | success | error
  const stage = ref('')
  const error = ref('')
  const taskId = ref('')

  function resetTaskState() {
    submitting.value = false
    status.value = 'idle'
    stage.value = ''
    error.value = ''
    taskId.value = ''
  }

  function onNewFile(raw) {
    file.value = raw
    resetTaskState()
  }

  function removeFile() {
    file.value = null
    resetTaskState()
  }

  function onSubmitting() {
    submitting.value = true
  }

  function onSubmitted(tid) {
    submitting.value = false
    taskId.value = tid
    status.value = 'queued'
    stage.value = 'queued'
  }

  /** SSE stage 事件: { stage, status?, error? } */
  function onStage(d) {
    stage.value = d.stage
    if (d.status === 'running') status.value = 'running'
    if (d.error) error.value = d.error
  }

  /** 终态: { status, stage, error? } */
  function onDone(d) {
    submitting.value = false
    status.value = d.status === 'error' ? 'error' : 'success'
    stage.value = d.stage
    if (d.status === 'error' && d.error) error.value = d.error
  }

  /** 提交成功后: 清空文件(保留数据集名),准备继续排队下一个 */
  function resetForNextUpload() {
    file.value = null
  }

  return {
    file, dataset, submitting, status, stage, error, taskId,
    onNewFile, removeFile, onSubmitting, onSubmitted, onStage, onDone, resetForNextUpload,
  }
}

/** 排队位置: created_at 更早的 pending 任务数 + 1;任务不存在返回 null */
export function queuePosition(tasks, taskId) {
  const target = tasks.find((t) => t.task_id === taskId)
  if (!target) return null
  return tasks.filter((t) => t.status === 'pending' && t.created_at < target.created_at).length + 1
}
```

在 `docker/frontend/src/stages.js` 追加(保留原有 `STAGE_LABELS` 导出):

```js
export const STATUS_LABELS = {
  pending: '排队中',
  running: '处理中',
  success: '完成',
  error: '失败',
}
```

先读一下 `src/stages.js` 现有内容,把 `STATUS_LABELS` 追加到文件末尾。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run src/__tests__/useIngestUpload.test.js`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa/docker/frontend
git add src/composables/useIngestUpload.js src/stages.js src/__tests__/useIngestUpload.test.js
git commit -m "$(cat <<'EOF'
feat: useIngestUpload 文件替换/任务状态机 + queuePosition 队位计算

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 5: IngestPage 上传卡片改造(自绘 chip + 排队状态机 + 历史表标签)

**Files:**
- Modify: `docker/frontend/src/views/IngestPage.vue`
- Create: `docker/frontend/src/__tests__/IngestUploadFixture.vue`
- Create: `docker/frontend/src/__tests__/ingestUploadTemplate.test.js`

**Interfaces:**
- Consumes: Task 4 的 `useIngestUpload()`、`queuePosition`、`STATUS_LABELS`;现有 `useTaskListLive(loadHistory, ingestApi.listEvents)`、`IngestProgress`
- Produces: 改造后的 IngestPage(内部,无对外接口)

- [ ] **Step 1: 写失败 SSR 集成测试**

创建 `docker/frontend/src/__tests__/IngestUploadFixture.vue`(仿 ResizableFixture 模式,验证 composable 与模板集成):

```vue
<template>
  <div>
    <div v-if="file" class="fixture-chip" data-test="chip">{{ file.name }}</div>
    <div v-else class="fixture-empty">未选择文件</div>
  </div>
</template>

<script setup>
import { useIngestUpload } from '../composables/useIngestUpload'

const { file, onNewFile } = useIngestUpload()
// 模拟用户依次选择两个文件: 第二个应直接替换第一个
onNewFile({ name: 'a.xlsx', size: 10 })
onNewFile({ name: 'b.xlsx', size: 20 })
</script>
```

创建 `docker/frontend/src/__tests__/ingestUploadTemplate.test.js`:

```js
// 回归测试: useIngestUpload 的 file ref 必须渲染为最新选中文件
// (防止选择新文件后 chip 仍显示旧文件——即"必须先 X 掉旧文件"问题的回归)
import { describe, it, expect } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import Fixture from './IngestUploadFixture.vue'

describe('useIngestUpload 模板集成', () => {
  it('连续选择两个文件后 chip 渲染为新文件', async () => {
    const html = await renderToString(createSSRApp(Fixture))
    expect(html).toContain('b.xlsx')
    expect(html).not.toContain('a.xlsx')
  })
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run src/__tests__/ingestUploadTemplate.test.js`
Expected: PASS(composable 已在 Task 4 完成,该测试验证模板集成,属集成回归)。若 Task 4 未完成则 FAIL。

- [ ] **Step 3: 改造 IngestPage.vue**

`docker/frontend/src/views/IngestPage.vue` 改动清单:

**a. template — 上传区**: `el-upload` 改为:

```vue
<el-upload
  drag
  :auto-upload="false"
  :show-file-list="false"
  accept=".xlsx,.xls"
  :on-change="onFile"
  class="custom-upload"
>
  <!-- upload-zone 内容保持不变 -->
</el-upload>

<!-- 自绘文件 chip: 选择新文件自动替换,无需先 X 掉旧文件 -->
<div v-if="file" class="file-chip">
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
    <path d="M3 2.5h6l3 3v8H3z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
    <path d="M9 2.5v3h3" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
  </svg>
  <span class="file-chip-name">{{ file.name }}</span>
  <span class="file-chip-size">{{ fmtSize(file.size) }}</span>
  <button class="file-chip-remove" aria-label="移除文件" @click="removeFile">×</button>
</div>
```

**b. template — 提交按钮** 改为:

```vue
<el-button
  type="primary"
  size="large"
  :disabled="!file || !dataset || submitting"
  @click="start"
  :loading="submitting"
  class="custom-btn-primary"
>
  <span v-if="!submitting">开始入库</span>
  <span v-else>提交中…</span>
</el-button>
```

**c. template — 状态区** 改为:

```vue
<template v-if="taskId">
  <div style="margin-top: var(--sp-5)">
    <el-alert
      v-if="status === 'queued'"
      type="info"
      :title="queuePos ? `已提交，排队中（第 ${queuePos} 位）` : '已提交，排队中'"
      :closable="false"
      show-icon
    />
    <el-alert
      v-else-if="status === 'success'"
      type="success"
      title="入库完成"
      :closable="false"
      show-icon
    />
    <el-alert
      v-else-if="status === 'error'"
      type="error"
      :title="error || '入库过程中出现异常'"
      :closable="false"
      show-icon
    />
  </div>
  <IngestProgress
    v-if="status === 'running'"
    :stage="stage"
    :failed-stage="failedStage"
    style="margin-top: var(--sp-5)"
  />
</template>
```

**d. script — 状态与处理函数**: 删除 `fileList`/`running`/`taskId`/`stage`/`status`/`error` 独立 ref,改用 composable:

```js
import { onMounted, onUnmounted, computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { datasetApi, ingestApi } from '../api'
import { useTaskListLive } from '../composables/useTaskListLive'
import { useIngestUpload, queuePosition } from '../composables/useIngestUpload'
import { STAGE_LABELS, STATUS_LABELS } from '../stages'
import IngestProgress from '../components/IngestProgress.vue'

// SSE 实时刷新(不变)
const { refresh, start: startLive, stop } = useTaskListLive(loadHistory, ingestApi.listEvents)

const {
  file, dataset, submitting, status, stage, error, taskId,
  onNewFile, removeFile, onSubmitting, onSubmitted, onStage, onDone, resetForNextUpload,
} = useIngestUpload()

const history = ref([])
const failedStage = ref('')
const lastActiveStage = ref('')

const queuePos = computed(() =>
  status.value === 'queued' ? queuePosition(history.value, taskId.value) : null,
)

function onFile(uploadFile) {
  onNewFile(uploadFile.raw)
}

function fmtSize(bytes) {
  if (bytes == null) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}
```

**e. script — start()** 改为:

```js
async function start() {
  if (!file.value || !dataset.value || submitting.value) return
  onSubmitting()
  let pollTimer = null
  try {
    const { data } = await ingestApi.upload(file.value, dataset.value)
    onSubmitted(data.task_id)
    resetForNextUpload() // 清空文件,可继续选下一个排队
    const es = ingestApi.events(data.task_id)
    es.addEventListener('stage', (e) => {
      const d = JSON.parse(e.data)
      lastActiveStage.value = d.stage
      onStage({ stage: d.stage, status: d.status, error: d.error })
    })
    es.addEventListener('done', (e) => {
      finish(JSON.parse(e.data))
    })
    es.onerror = () => {
      console.warn('SSE 连接异常，启用轮询兜底')
    }
    pollTimer = setInterval(async () => {
      try {
        const { data: rec } = await ingestApi.get(data.task_id)
        if (rec) {
          onStage({ stage: rec.stage, status: rec.status })
          if (rec.stage === 'done' || rec.stage === 'failed') finish(rec)
        }
      } catch (e) { /* 忽略 */ }
    }, 5000)
    function finish(d) {
      if (d.status === 'error') {
        failedStage.value = d.stage === 'failed' ? lastActiveStage.value : d.stage
      }
      onDone({ status: d.status, stage: d.stage, error: d.error })
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
      es.close()
      loadHistory()
    }
  } catch (e) {
    ElMessage.error('上传失败: ' + e.message)
    onDone({ status: 'error', stage: '', error: e.message })
  }
}
```

**f. script — loadHistory / removeTask / rowClass / onExpand / viewTableData**: 除 `loadHistory` 内引用 `history.value`(保留)外,其余不变。`onMounted` 与 `onUnmounted` 不变。

**g. template — 历史表状态/阶段列** 改为:

```vue
<el-table-column label="阶段" width="110">
  <template #default="{ row }">
    <span v-if="row.status === 'running' && row.stage" class="stage-pill">{{ STAGE_LABELS[row.stage] || row.stage }}</span>
    <span v-else-if="row.status === 'pending'" class="stage-pill">排队中</span>
    <span v-else class="stage-idle">—</span>
  </template>
</el-table-column>
<el-table-column label="状态" width="110">
  <template #default="{ row }">
    <span
      class="tag-pill"
      :class="{
        'tag-pill--done': row.status === 'success',
        'tag-pill--error': row.status === 'error',
        'tag-pill--active': row.status === 'running',
        'tag-pill--wait': row.status && row.status !== 'success' && row.status !== 'error' && row.status !== 'running'
      }"
    >{{ STATUS_LABELS[row.status] || row.status }}</span>
  </template>
</el-table-column>
```

**h. style — 新增 chip 样式**(追加到 `<style scoped>`):

```css
/* ── File chip ─────────────────────────────────── */

.file-chip {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin-top: var(--sp-4);
  padding: 8px 12px;
  background: var(--stone);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  color: var(--ink-soft);
}

.file-chip-name {
  font-size: var(--text-sm);
  font-weight: var(--weight-medium);
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 280px;
}

.file-chip-size {
  font-size: var(--text-xs);
  font-family: var(--font-mono);
  color: var(--muted-light);
}

.file-chip-remove {
  margin-left: auto;
  border: none;
  background: transparent;
  color: var(--muted-light);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: var(--radius-xs);
  transition: color var(--duration-fast) var(--ease-out);
}

.file-chip-remove:hover {
  color: var(--danger);
  background: var(--danger-soft, rgba(220, 60, 60, 0.1));
}
```

注意: 若 `--danger-soft` 变量不存在,去掉该 background 声明,仅保留 color。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/frontend && npm test`
Expected: 全部 PASS(含既有 useResizable/resizableTemplate + 新测试)

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa/docker/frontend
git add src/views/IngestPage.vue src/__tests__/IngestUploadFixture.vue src/__tests__/ingestUploadTemplate.test.js
git commit -m "$(cat <<'EOF'
feat: 上传卡片自绘文件chip自动替换 + 排队状态机 + 历史表状态中文标签

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 6: 折叠侧边栏居中正方形按钮

**Files:**
- Modify: `docker/frontend/src/App.vue`
- Test: `docker/frontend/src/__tests__/sidebarTemplate.test.js`

**Interfaces:**
- Consumes: 无(纯 CSS + 现有模板结构)
- Produces: 折叠态 `.nav-item` 为 40×40 居中按钮(浏览器计算样式断言: width=40, height=40, x=8)

- [ ] **Step 1: 写失败 SSR 测试**

创建 `docker/frontend/src/__tests__/sidebarTemplate.test.js`:

```js
// 回归测试: 折叠态侧边栏渲染 nav-item 且隐藏文字标签。
// CSS 尺寸(40×40 居中)在 node 环境无法断言,由 Task 6 的浏览器计算样式验证兜底。
import { describe, it, expect, beforeAll } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import ElementPlus, { ID_INJECTION_KEY } from 'element-plus'
import App from '../App.vue'

beforeAll(() => {
  globalThis.localStorage = { getItem: () => '1', setItem: () => {} }
})

describe('侧边栏折叠渲染', () => {
  it('折叠态渲染 nav-item 且不含文字标签', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/ingest', component: { template: '<div/>' } }],
    })
    const app = createSSRApp(App)
    app.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
    app.use(router)
    app.use(ElementPlus)
    router.push('/ingest')
    await router.isReady()
    const html = await renderToString(app)
    expect(html).toContain('sidebar--collapsed')
    expect(html).toContain('nav-item')
    expect(html).not.toContain('nav-label')
  })
})
```

- [ ] **Step 2: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run src/__tests__/sidebarTemplate.test.js`
Expected: PASS(现有结构已满足;该测试防回归)

- [ ] **Step 3: 修改 CSS**

`docker/frontend/src/App.vue` 中 `.sidebar--collapsed .sidebar-nav` 与 `.sidebar--collapsed .nav-item` 两条规则改为:

```css
.sidebar--collapsed .sidebar-nav {
  align-items: center;
  padding: var(--sp-4) var(--sp-2);
}
.sidebar--collapsed .nav-item {
  width: 40px;
  height: 40px;
  padding: 0;
  justify-content: center;
  margin: 4px auto;
}
```

(其余折叠规则 `.sidebar--collapsed .nav-icon` 等保持不变;`--sp-2` 若不存在则用 8px。)

- [ ] **Step 4: 浏览器计算样式验证(视觉修复的关键验证)**

后端无需启动;仅需 vite dev + headless chrome:

```bash
cd /data/excel-smart-qa/docker/frontend
(npm run dev > /tmp/vite-dev.log 2>&1 &)
sleep 4
(google-chrome-stable --headless=new --no-sandbox --remote-debugging-port=9222 \
  --user-data-dir=/tmp/chrome-probe --no-first-run --disable-gpu about:blank > /tmp/chrome.log 2>&1 &)
sleep 4
```

创建 `/tmp/sidebar-check.mjs`:

```js
const CHROME_PORT = 9222
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const tabs = await (await fetch(`http://127.0.0.1:${CHROME_PORT}/json/list`)).json()
const tab = tabs.find((t) => t.url.includes('5173'))
const ws = new WebSocket(tab.webSocketDebuggerUrl)
const pending = new Map()
let mid = 0
ws.onmessage = (e) => {
  const m = JSON.parse(e.data)
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id) }
}
const call = (method, params = {}) => new Promise((res) => {
  const id = ++mid; pending.set(id, res); ws.send(JSON.stringify({ id, method, params }))
})
await new Promise((r) => (ws.onopen = r))
await call('Page.enable')
await call('Page.addScriptToEvaluateOnNewDocument', {
  source: `localStorage.setItem('qa.sidebar.collapsed','1');`,
})
await call('Page.navigate', { url: 'http://localhost:5173/ingest' })
await sleep(3000)
const r = await call('Runtime.evaluate', {
  expression: `[...document.querySelectorAll('.nav-item')].map((i) => { const r = i.getBoundingClientRect(); return { w: r.width, h: r.height, x: r.x } })`,
  returnByValue: true,
})
console.log(JSON.stringify(r.result.result.value, null, 1))
process.exit(0)
```

运行: `node /tmp/sidebar-check.mjs`
Expected:

```json
[
  { "w": 40, "h": 40, "x": 8 },
  { "w": 40, "h": 40, "x": 8 },
  { "w": 40, "h": 40, "x": 8 }
]
```

(56px 轨道 − 40px 按钮 = 两侧各 8px,即完全居中。)

验证后清理: `pkill -f "remote-debugging-port=9222"; pkill -f "vite"`

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa/docker/frontend
git add src/App.vue src/__tests__/sidebarTemplate.test.js
git commit -m "$(cat <<'EOF'
fix: 折叠侧边栏改为 40px 居中正方形图标按钮

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 7: 全量回归

**Files:** 无代码改动

- [ ] **Step 1: 后端全量测试**

Run: `cd /data/excel-smart-qa/docker/backend && PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/ -q`
Expected: 全部 PASS。若 `test_ingest_events_api.py` 失败,单独重跑一次确认非环境抖动,并如实记录输出(不许谎报)。

- [ ] **Step 2: 前端全量测试**

Run: `cd /data/excel-smart-qa/docker/frontend && npm test`
Expected: 全部 PASS。

- [ ] **Step 3: 前端构建冒烟**

Run: `cd /data/excel-smart-qa/docker/frontend && npm run build`
Expected: 构建成功,无报错。

- [ ] **Step 4: 汇总验证结论**

在任务完成报告中逐项列出: 每项需求对应的测试/验证结果(后端 pytest、前端 vitest、浏览器计算样式断言),失败项如实说明。

---

## Self-Review 记录

- **Spec 覆盖**: 
  - 排队(需求 1)→ Task 1-3; 串行/跳过/心跳 → Task 2 测试; 重启清扫兼容 → Task 3 回归
  - 文件自动替换(需求 2)→ Task 4-5; 排队状态+队位显示 → Task 5(c. queuePos)
  - 折叠侧边栏(需求 3)→ Task 6
- **占位符**: 无 TBD;所有代码步骤含完整代码
- **类型一致性**: `enqueue/dequeue/touch_pending` 签名在 Task 1-3 一致;`run_ingest` async 签名在 Task 2 的 `inspect.isawaitable` 处理一致;composable 返回字段在 Task 4/5 一致
