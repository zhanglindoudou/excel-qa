# 清理/删除/拖拽/统计 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现临时数据清理、任务级联删除、可拖拽布局、统计页面四项功能。

**Architecture:** 后端在 ingest 流程收尾清理临时数据、新增 DELETE 级联端点与 /api/stats 聚合端点；前端用 useResizable composable 支持三栏拖拽与菜单收缩，新增 StatsPage 页面。

**Tech Stack:** FastAPI + psycopg + minio + redis-py、Vue 3 + Vite 5 + vitest。

## Global Constraints

- 本仓库**不是 git 仓库**：所有 Commit 步骤替换为「检查点：测试通过即完成」
- 后端测试环境：`cd docker/backend && timeout 300 env SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search PYTHONPATH=/data/excel-smart-qa/docker/backend/.pylib ./.pylib/bin/pytest <tests> -v`
- 前端测试：`cd docker/frontend && npm test`
- Redis 真实实例 `redis://localhost:6379/1`（宿主）或 `redis://my_redis:6379/1`（容器内）
- 任务状态字段约定：status 值 `pending/running/success/error`，stage 值 `parsing/analyzing1/validating1/analyzing2/validating2/materializing/vectorizing/done/failed`
- asset 表清单（public）：`asset_datasets`(dataset_id, dataset_name, source_file)、`asset_tables`(dataset_id, table_name, row_count)、`asset_files`、`asset_chunks`、`asset_chunk_vectors`
- 数据集名已由上传接口校验（`^[\w一-鿿-]+$`，无路径字符），SQL 标识符一律用 `psycopg.sql.Identifier` 引用

---

### Task 1: TaskStore.delete

**Files:**
- Modify: `docker/backend/app/task_store.py`
- Test: `docker/backend/tests/test_task_store.py`（追加）

**Interfaces:**
- Consumes: 现有 `_find_key` 私有方法
- Produces: `TaskStore.delete(task_id: str) -> bool`（Task 3 的 DELETE 端点调用）；删除 data key + `task_index:{task_id}` key；不存在返回 False 且静默

- [ ] **Step 1: 写失败测试（追加到 test_task_store.py 末尾）**

```python
def test_delete(store):
    tid = store.create("ingest", dataset="demo")
    assert store.delete(tid) is True
    assert store.get(tid) is None
    # index key 也删除
    assert store._r.get(f"task_index:{tid}") is None


def test_delete_missing_returns_false(store):
    assert store.delete("no_such_task") is False
```

- [ ] **Step 2: 运行确认失败**

Run: 后端 pytest `tests/test_task_store.py::test_delete tests/test_task_store.py::test_delete_missing_returns_false -v`
Expected: FAIL（AttributeError: 'TaskStore' object has no attribute 'delete'）

- [ ] **Step 3: 实现**

在 `task_store.py` 的 `_find_key` 之前添加：

```python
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
```

- [ ] **Step 4: 运行确认通过**

Run: 后端 pytest `tests/test_task_store.py -v`
Expected: 全部 PASS（原有 5 + 新增 2）

- [ ] **Step 5: 检查点**

TaskStore.delete 可用。

---

### Task 2: run_ingest 临时数据清理

**Files:**
- Modify: `docker/backend/app/ingest_service.py`（顶部加 `import shutil`；run_ingest 加 success 标志与 finally；新增模块级 `_cleanup_ingest_temp`）
- Test: Create `docker/backend/tests/test_ingest_cleanup.py`

**Interfaces:**
- Consumes: run_ingest 现有参数 `(task_id, dataset, excel_path, upload_name, store)`、模块内 `settings`
- Produces: `_cleanup_ingest_temp(work: str, assets: str, excel_path: str, success: bool)`——成功删 work+excel；失败删 work+assets（保留 excel）

- [ ] **Step 1: 写失败测试（新建 test_ingest_cleanup.py）**

```python
# docker/backend/tests/test_ingest_cleanup.py
import os
import unittest.mock as mock

from app.ingest_service import _cleanup_ingest_temp


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_success_removes_work_and_excel(mock_remove, mock_rmtree):
    _cleanup_ingest_temp("/work/ds", "/assets/ds", "/work/uploads/t1.xlsx", success=True)
    # 成功：删 work 目录 + 原始 excel；不动 assets
    mock_rmtree.assert_any_call("/work/ds", ignore_errors=True)
    mock_remove.assert_called_once_with("/work/uploads/t1.xlsx")
    # assets 不应被删除
    assert not any(c.args[0] == "/assets/ds" for c in mock_rmtree.call_args_list)


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_failure_removes_work_and_assets_keeps_excel(mock_remove, mock_rmtree):
    _cleanup_ingest_temp("/work/ds", "/assets/ds", "/work/uploads/t1.xlsx", success=False)
    # 失败：删 work + assets 不完整资产；保留 excel（供重试）
    mock_rmtree.assert_any_call("/work/ds", ignore_errors=True)
    mock_rmtree.assert_any_call("/assets/ds", ignore_errors=True)
    mock_remove.assert_not_called()


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_excel_missing_is_silent(mock_remove, mock_rmtree):
    _cleanup_ingest_temp("/work/ds", "/assets/ds", "/work/uploads/none.xlsx", success=True)
    # os.remove 由 mock 接管，此处验证不抛异常即可
    mock_remove.assert_called_once_with("/work/uploads/none.xlsx")
```

- [ ] **Step 2: 运行确认失败**

Run: 后端 pytest `tests/test_ingest_cleanup.py -v`
Expected: FAIL（ImportError: cannot import name '_cleanup_ingest_temp'）

- [ ] **Step 3: 实现**

`ingest_service.py` 顶部 import 区加 `import shutil`（放在 `import subprocess` 后）。

模块级新增（放在 run_ingest 定义之前）：

```python
def _cleanup_ingest_temp(work: str, assets: str, excel_path: str, success: bool) -> None:
    """入库临时数据清理。

    成功：删除 /work 中间产物与上传的原始 excel（数据已在 PG/MinIO）。
    失败：删除 /work 中间产物与 /assets 不完整资产，保留原始 excel（供重试）。
    """
    shutil.rmtree(work, ignore_errors=True)
    if success:
        if os.path.exists(excel_path):
            os.remove(excel_path)
    else:
        shutil.rmtree(assets, ignore_errors=True)
```

run_ingest 改造（三处）：
1. `try:` 之前加 `success = False`
2. 成功路径 `store.update(task_id, stage="done", status="success")` 之后加 `success = True`
3. except 块末尾（`store.update(task_id, stage="failed", ...)` 之后）追加 finally：

```python
    finally:
        # 临时数据清理（不影响任务状态，失败只记日志）
        try:
            _cleanup_ingest_temp(work, assets, excel_path, success=success)
        except Exception:
            logger.exception("临时数据清理失败 task=%s", task_id)
```

注意：`work`、`assets`、`excel_path` 变量在 try 之前已定义（run_ingest 开头 `work = os.path.join(settings.work_dir, dataset)`、`assets = os.path.join(settings.assets_dir, dataset)`）。

- [ ] **Step 4: 运行确认通过**

Run: 后端 pytest `tests/test_ingest_cleanup.py -v`
Expected: 3 PASS

- [ ] **Step 5: 回归**

Run: 后端 pytest `tests/test_task_store.py tests/test_api.py tests/test_health.py -v`
Expected: 全部 PASS

- [ ] **Step 6: 检查点**

清理逻辑实现；任务状态更新不受影响。

---

### Task 3: DELETE /api/ingest/{task_id} 级联删除

**Files:**
- Modify: `docker/backend/app/routers/ingest.py`
- Test: Create `docker/backend/tests/test_ingest_delete_api.py`

**Interfaces:**
- Consumes: `TaskStore.delete`（Task 1）、`db_utils.postgres_params/minio_params`（skill scripts，env 驱动）
- Produces: `DELETE /api/ingest/{task_id}` → 204 / 404；级联删 PG schema+asset 记录、MinIO 对象、/work 与 /assets 目录、任务记录

- [ ] **Step 1: 写失败测试（新建 test_ingest_delete_api.py）**

```python
# docker/backend/tests/test_ingest_delete_api.py
import os
import shutil

from fastapi.testclient import TestClient
from minio import Minio

from app.main import app  # 必须先 import（触发 routers/ask → ask_service 的 sys.path.insert(skill_search)）
from app.task_store import TaskStore
import psycopg
from psycopg.sql import Identifier

# 依赖 skill scripts 路径（app.main import 后 sys.path 已含 SKILL_SEARCH），故放 app.main 之后
from scripts.db_utils import postgres_params, minio_params


def _setup_test_dataset(dataset: str, work_dir: str, assets_dir: str) -> str:
    """造一个最小数据集（schema+1表+MinIO 对象+目录+任务记录），返回 task_id。"""
    store = TaskStore("redis://localhost:6379/1")
    tid = store.create("ingest", dataset=dataset, filename="test.xlsx", stage="done", status="success")
    # 目录
    for d in (os.path.join(work_dir, dataset), os.path.join(assets_dir, dataset)):
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "probe.txt"), "w") as f:
            f.write("x")
    # PG schema + asset 记录
    pg = postgres_params({})
    with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                         user=pg["user"], password=pg["password"], autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f'CREATE SCHEMA IF NOT EXISTS {Identifier(dataset).as_string(conn)}')
            cur.execute(f'CREATE TABLE IF NOT EXISTS {Identifier(dataset).as_string(conn)}.t1 (id int)')
            cur.execute("INSERT INTO public.asset_datasets (dataset_id, dataset_name, source_file) VALUES (%s, %s, %s)", (dataset, dataset, "test.xlsx"))
            cur.execute("INSERT INTO public.asset_tables (dataset_id, table_name, row_count) VALUES (%s, %s, %s)", (dataset, "t1", 3))
    # MinIO 对象
    mc_cfg = minio_params({})
    mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
               secret_key=mc_cfg["secret_key"], secure=False)
    if not mc.bucket_exists(mc_cfg["bucket"]):
        mc.make_bucket(mc_cfg["bucket"])
    mc.put_object(mc_cfg["bucket"], f"{dataset}/probe.txt", b"x", 1)
    return tid


def _teardown(dataset: str, work_dir: str, assets_dir: str):
    shutil.rmtree(os.path.join(work_dir, dataset), ignore_errors=True)
    shutil.rmtree(os.path.join(assets_dir, dataset), ignore_errors=True)
    pg = postgres_params({})
    with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                         user=pg["user"], password=pg["password"], autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS {Identifier(dataset).as_string(conn)} CASCADE')
            for t in ("asset_chunk_vectors", "asset_chunks", "asset_files", "asset_tables", "asset_datasets"):
                cur.execute(f"DELETE FROM public.{t} WHERE dataset_id = %s", (dataset,))
    mc_cfg = minio_params({})
    mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
               secret_key=mc_cfg["secret_key"], secure=False)
    for o in mc.list_objects(mc_cfg["bucket"], prefix=dataset + "/", recursive=True):
        mc.remove_object(mc_cfg["bucket"], o.object_name)


def test_delete_ingest_cascades():
    dataset = "del_test_001"
    work_dir = "/tmp/qa_work"
    assets_dir = "/tmp/qa_assets"
    tid = _setup_test_dataset(dataset, work_dir, assets_dir)
    try:
        c = TestClient(app)
        # 先验证 GET 存在
        r = c.get(f"/api/ingest/{tid}")
        assert r.status_code == 200
        # 删除
        r = c.delete(f"/api/ingest/{tid}")
        assert r.status_code == 204
        # 任务记录消失
        assert c.get(f"/api/ingest/{tid}").status_code == 404
        # PG schema 与 asset 记录消失
        pg = postgres_params({})
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"]) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (dataset,))
                assert cur.fetchone() is None, "schema 未删除"
                cur.execute("SELECT count(*) FROM public.asset_datasets WHERE dataset_id = %s", (dataset,))
                assert cur.fetchone()[0] == 0
                cur.execute("SELECT count(*) FROM public.asset_tables WHERE dataset_id = %s", (dataset,))
                assert cur.fetchone()[0] == 0
        # 目录消失
        assert not os.path.exists(os.path.join(work_dir, dataset))
        assert not os.path.exists(os.path.join(assets_dir, dataset))
        # MinIO 对象消失
        mc_cfg = minio_params({})
        mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
                   secret_key=mc_cfg["secret_key"], secure=False)
        objs = list(mc.list_objects(mc_cfg["bucket"], prefix=dataset + "/", recursive=True))
        assert len(objs) == 0, f"MinIO 对象未删除: {objs}"
    finally:
        _teardown(dataset, work_dir, assets_dir)


def test_delete_ingest_404():
    c = TestClient(app)
    assert c.delete("/api/ingest/no_such_task").status_code == 404
```

注意：该测试的级联删除目标是 `/tmp/qa_work` 与 `/tmp/qa_assets`——**端点的 work/assets 路径来自 settings（WORK_DIR/ASSETS_DIR env）**，跑测试时需设置 `WORK_DIR=/tmp/qa_work ASSETS_DIR=/tmp/qa_assets`（见 Step 2 命令）。

- [ ] **Step 2: 运行确认失败**

Run: `cd docker/backend && timeout 300 env SKILL_OLD=... SKILL_SEARCH=... WORK_DIR=/tmp/qa_work ASSETS_DIR=/tmp/qa_assets PYTHONPATH=... ./.pylib/bin/pytest tests/test_ingest_delete_api.py -v`
Expected: FAIL（405 Method Not Allowed——DELETE 路由不存在）

- [ ] **Step 3: 实现**

`routers/ingest.py` 顶部 import 区追加：

```python
import shutil
import psycopg
from fastapi import Response
from minio import Minio
from psycopg.sql import Identifier
from scripts.db_utils import postgres_params, minio_params
```

在 `@router.get("/{task_id}")` 之后添加：

```python
@router.delete("/{task_id}")
def delete_ingest(task_id: str):
    """级联删除数据集：PG schema+向量、asset 记录、MinIO 对象、目录、任务记录。"""
    rec = store.get(task_id)
    if not rec or rec["kind"] != "ingest":
        raise HTTPException(404, "not found")
    dataset = rec.get("dataset", "")
    if not dataset:
        raise HTTPException(400, "任务缺少 dataset 字段")
    # 1. PostgreSQL：DROP schema + 清理 asset 记录
    try:
        pg = postgres_params({})
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"], autocommit=True,
                             connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("DROP SCHEMA IF EXISTS " + Identifier(dataset).as_string(conn) + " CASCADE")
                for t in ("asset_chunk_vectors", "asset_chunks", "asset_files",
                          "asset_tables", "asset_datasets"):
                    cur.execute(f"DELETE FROM public.{t} WHERE dataset_id = %s", (dataset,))
    except Exception:
        logger.exception("级联删除 PG 失败 dataset=%s", dataset)
    # 2. MinIO：删除数据集前缀对象
    try:
        mc_cfg = minio_params({})
        mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
                   secret_key=mc_cfg["secret_key"], secure=False)
        for o in mc.list_objects(mc_cfg["bucket"], prefix=dataset + "/", recursive=True):
            mc.remove_object(mc_cfg["bucket"], o.object_name)
    except Exception:
        logger.exception("级联删除 MinIO 失败 dataset=%s", dataset)
    # 3. 本地目录
    shutil.rmtree(os.path.join(settings.work_dir, dataset), ignore_errors=True)
    shutil.rmtree(os.path.join(settings.assets_dir, dataset), ignore_errors=True)
    # 4. 任务记录
    store.delete(task_id)
    return Response(status_code=204)
```

- [ ] **Step 4: 运行确认通过**

Run: 同上（WORK_DIR/ASSETS_DIR env）
Expected: 2 PASS

- [ ] **Step 5: 回归**

Run: 后端 pytest `tests/test_api.py tests/test_task_store.py -v`
Expected: 全部 PASS

- [ ] **Step 6: 检查点**

DELETE 级联可用（PG/MinIO/目录/任务记录全删）。

---

### Task 4: GET /api/stats 聚合端点

**Files:**
- Create: `docker/backend/app/routers/stats.py`
- Modify: `docker/backend/app/main.py`（注册 router）
- Test: Create `docker/backend/tests/test_stats_api.py`

**Interfaces:**
- Produces: `GET /api/stats` → `{"overview": {"datasets", "tables", "rows", "ingest_success", "ingest_failed", "ask_count"}, "datasets": [{"dataset_id", "dataset_name", "source_file", "table_count", "row_count"}], "tasks": {"ingest": [{"stage", "status", "dataset", "created_at"}...], "ask": [...]}}`（Task 6 前端页面消费）

- [ ] **Step 1: 写失败测试（新建 test_stats_api.py）**

```python
# docker/backend/tests/test_stats_api.py
from fastapi.testclient import TestClient

from app.main import app
from app.task_store import TaskStore


def test_stats_empty_ok():
    c = TestClient(app)
    r = c.get("/api/stats")
    assert r.status_code == 200
    data = r.json()
    assert "overview" in data and "datasets" in data
    assert data["overview"]["datasets"] >= 0


def test_stats_aggregates():
    store = TaskStore("redis://localhost:6379/1")
    tid = store.create("ingest", dataset="stats_demo", stage="done", status="success")
    tid2 = store.create("ingest", dataset="stats_demo2", stage="failed", status="error")
    tid3 = store.create("ask", question="测试问题", stage="done", status="success")
    try:
        c = TestClient(app)
        data = c.get("/api/stats").json()
        assert data["overview"]["ingest_success"] >= 1
        assert data["overview"]["ingest_failed"] >= 1
        assert data["overview"]["ask_count"] >= 1
        assert any(d["dataset_id"] == "stats_demo" for d in data["datasets"])
    finally:
        store.delete(tid)
        store.delete(tid2)
        store.delete(tid3)
```

- [ ] **Step 2: 运行确认失败**

Run: 后端 pytest `tests/test_stats_api.py -v`
Expected: FAIL（404——路由不存在）

- [ ] **Step 3: 实现**

新建 `app/routers/stats.py`：

```python
# docker/backend/app/routers/stats.py
import sys

from fastapi import APIRouter

import psycopg
from scripts.db_utils import postgres_params
from app.config import settings
from app.task_store import TaskStore

sys.path.insert(0, settings.skill_search)

router = APIRouter(prefix="/api/stats")
store = TaskStore(settings.redis_url)


@router.get("")
def get_stats():
    """统计：数据集/表/行数概览 + 数据集明细 + 任务统计（Redis 近 7 天记录）。"""
    pg = postgres_params({})
    datasets = []
    overview = {"datasets": 0, "tables": 0, "rows": 0,
                "ingest_success": 0, "ingest_failed": 0, "ask_count": 0}
    try:
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"], connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT d.dataset_id, d.dataset_name, d.source_file,
                           COUNT(t.table_name) AS table_count,
                           COALESCE(SUM(t.row_count), 0) AS row_count
                    FROM public.asset_datasets d
                    LEFT JOIN public.asset_tables t ON t.dataset_id = d.dataset_id
                    GROUP BY d.dataset_id, d.dataset_name, d.source_file
                    ORDER BY d.dataset_id
                """)
                cols = [c[0] for c in cur.description]
                for row in cur.fetchall():
                    rec = dict(zip(cols, row))
                    datasets.append(rec)
                    overview["datasets"] += 1
                    overview["tables"] += rec["table_count"]
                    overview["rows"] += rec["row_count"]
    except Exception:
        pass  # PG 不可用时数据集统计为空，任务统计仍返回

    ingests = store.list("ingest")
    asks = store.list("ask")
    overview["ingest_success"] = sum(1 for r in ingests if r.get("status") == "success")
    overview["ingest_failed"] = sum(1 for r in ingests if r.get("status") == "error")
    overview["ask_count"] = len(asks)
    return {
        "overview": overview,
        "datasets": datasets,
        "tasks": {"ingest": ingests[:50], "ask": asks[:50]},
    }
```

`app/main.py` 注册：

```python
from app.routers import ask, datasets, ingest, qa, stats
# ...
app.include_router(stats.router)
```

- [ ] **Step 4: 运行确认通过**

Run: 后端 pytest `tests/test_stats_api.py -v`
Expected: 2 PASS

- [ ] **Step 5: 检查点**

/api/stats 可用。

---

### Task 5: useResizable composable

**Files:**
- Create: `docker/frontend/src/composables/useResizable.js`
- Test: Create `docker/frontend/src/__tests__/useResizable.test.js`

**Interfaces:**
- Consumes: 无
- Produces: `useResizable({ initial, min, max, onPersist })` → `{ width: Ref<number>, startDrag: (e: MouseEvent) => void }`
  - 拖拽模型：mousedown 记录起点（startX/startWidth），mousemove 时 `width = clamp(startWidth + (e.clientX - startX), min, max)`；mouseup 解除监听并调 `onPersist(width)`（Task 7/8 使用）

- [ ] **Step 1: 写失败测试（新建 useResizable.test.js）**

```js
// docker/frontend/src/__tests__/useResizable.test.js
import { describe, it, expect, vi } from 'vitest'
import { nextTick } from 'vue'
import { useResizable } from '../composables/useResizable'

function fire(el, type, clientX) {
  el.dispatchEvent(new MouseEvent(type, { clientX, bubbles: true }))
}

describe('useResizable', () => {
  it('拖动时按 delta 更新宽度', async () => {
    const { width, startDrag } = useResizable({ initial: 200, min: 100, max: 400 })
    const doc = document
    startDrag({ clientX: 100, preventDefault() {} })
    fire(doc, 'mousemove', 140) // +40
    await nextTick()
    expect(width.value).toBe(240)
    fire(doc, 'mousemove', 200) // +100 → 300
    await nextTick()
    expect(width.value).toBe(300)
  })

  it('宽度限制在 min/max 内', async () => {
    const { width, startDrag } = useResizable({ initial: 200, min: 100, max: 400 })
    startDrag({ clientX: 100, preventDefault() {} })
    fire(document, 'mousemove', 30)  // -70 → 130 ok
    await nextTick()
    expect(width.value).toBe(130)
    fire(document, 'mousemove', 10)  // -90 → 110
    await nextTick()
    expect(width.value).toBe(110)
    fire(document, 'mousemove', 0)   // -100 → 100（下限）
    await nextTick()
    expect(width.value).toBe(100)
    fire(document, 'mousemove', 600) // +500 → clamp 400
    await nextTick()
    expect(width.value).toBe(400)
  })

  it('mouseup 解除监听并持久化', () => {
    const persist = vi.fn()
    const { width, startDrag } = useResizable({ initial: 200, min: 100, max: 400, onPersist: persist })
    startDrag({ clientX: 100, preventDefault() {} })
    fire(document, 'mousemove', 160)
    expect(width.value).toBe(260)
    fire(document, 'mouseup', 160)
    // 解除后不再更新
    fire(document, 'mousemove', 200)
    expect(width.value).toBe(260)
    expect(persist).toHaveBeenCalledWith(260)
  })

  it('未拖动时 mousemove 不影响宽度', () => {
    const { width } = useResizable({ initial: 200, min: 100, max: 400 })
    fire(document, 'mousemove', 500)
    expect(width.value).toBe(200)
  })
})
```

注意：测试在 vitest node 环境——`document` 与 `MouseEvent` 需要全局存在。Node 20+ 有全局 Event/EventTarget 但无 document/MouseEvent。**测试需 stub**：在测试文件顶部加：

```js
// node 环境无 document/MouseEvent，提供最小 stub
import { vi } from 'vitest'
class FakeMouseEvent extends Event {
  constructor(type, init = {}) { super(type); this.clientX = init.clientX ?? 0 }
}
globalThis.MouseEvent = globalThis.MouseEvent || FakeMouseEvent
globalThis.document = globalThis.document || {
  addEventListener: (t, cb) => { (document._listeners ||= {})[t] = cb },
  removeEventListener: (t, cb) => { delete (document._listeners ||= {})[t] },
  dispatchEvent: (e) => { document._listeners?.[e.type]?.(e) },
}
```

（composable 用 `document.addEventListener('mousemove', ...)` 绑定——stub 的 dispatchEvent 触发监听器。）

- [ ] **Step 2: 运行确认失败**

Run: `cd docker/frontend && npm test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 composable**

```js
// docker/frontend/src/composables/useResizable.js
import { ref } from 'vue'

/**
 * 面板宽度拖拽调整。
 * @param {{initial: number, min: number, max: number, onPersist?: (w:number)=>void}} opts
 * @returns {{ width: import('vue').Ref<number>, startDrag: (e: MouseEvent) => void }}
 */
export function useResizable({ initial, min, max, onPersist }) {
  const width = ref(initial)
  let dragging = false
  let startX = 0
  let startWidth = 0

  function onMove(e) {
    if (!dragging) return
    const next = Math.min(max, Math.max(min, startWidth + (e.clientX - startX)))
    width.value = next
  }

  function onUp(e) {
    if (!dragging) return
    dragging = false
    document.removeEventListener('mousemove', onMove)
    document.removeEventListener('mouseup', onUp)
    if (onPersist) onPersist(width.value)
  }

  function startDrag(e) {
    dragging = true
    startX = e.clientX
    startWidth = width.value
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
    if (e.preventDefault) e.preventDefault()
  }

  return { width, startDrag }
}
```

- [ ] **Step 4: 运行确认通过**

Run: `cd docker/frontend && npm test`
Expected: 全部 PASS（含新 4 个）

- [ ] **Step 5: 检查点**

useResizable 拖拽逻辑有测试覆盖。

---

### Task 6: api.js + IngestPage 删除按钮

**Files:**
- Modify: `docker/frontend/src/api.js`
- Modify: `docker/frontend/src/views/IngestPage.vue`

**Interfaces:**
- Consumes: `ingestApi`（现有）、`useTaskListLive` 的 `refresh`（IngestPage 已接入）
- Produces: `ingestApi.remove(task_id)`；历史表格"操作"列（删除 + el-popconfirm 二次确认）

- [ ] **Step 1: api.js 加 remove**

在 `ingestApi` 对象中追加：

```js
  remove: (id) => http.delete(`/ingest/${id}`),
```

- [ ] **Step 2: IngestPage.vue 加操作列与删除逻辑**

模板——历史表格"时间"列之后加操作列：

```html
<el-table-column label="操作" width="80">
  <template #default="{ row }">
    <el-popconfirm
      title="删除该数据集全部数据（PG 向量、MinIO、文件）？"
      confirm-button-text="删除"
      cancel-button-text="取消"
      @confirm="removeTask(row)"
    >
      <template #reference>
        <el-button text type="danger" size="small">删除</el-button>
      </template>
    </el-popconfirm>
  </template>
</el-table-column>
```

script 追加（放在 `loadHistory` 之后）：

```js
async function removeTask(row) {
  try {
    await ingestApi.remove(row.task_id)
    ElMessage.success(`已删除数据集「${row.dataset}」`)
    refresh()
  } catch (e) {
    ElMessage.error('删除失败: ' + (e.response?.data?.detail || e.message))
  }
}
```

（`refresh` 来自现有 `const { refresh, start, stop } = useTaskListLive(...)` 解构，无需新增。）

- [ ] **Step 3: 构建验证**

Run: `cd docker/frontend && npm test && npm run build`
Expected: 测试 PASS、构建成功

- [ ] **Step 4: 检查点**

删除按钮与级联删除 API 接线完成。

---

### Task 7: App.vue 菜单收缩 + 统计导航 + StatsPage

**Files:**
- Modify: `docker/frontend/src/router.js`
- Modify: `docker/frontend/src/App.vue`
- Modify: `docker/frontend/src/api.js`
- Create: `docker/frontend/src/views/StatsPage.vue`

**Interfaces:**
- Consumes: `/api/stats`（Task 4）
- Produces: `/stats` 路由；App 菜单含"统计"项；sidebar `collapsed` 状态（localStorage `qa.sidebar.collapsed`），收缩态渲染 icon-only 按钮组

- [ ] **Step 1: api.js 加 statsApi**

```js
export const statsApi = {
  get: () => http.get('/stats'),
}
```

- [ ] **Step 2: router.js 加路由**

```js
import StatsPage from './views/StatsPage.vue'
// routes 中追加：
{ path: '/stats', name: 'stats', component: StatsPage },
```

- [ ] **Step 3: App.vue 改造**

script 部分（替换空的 `<script setup>`）：

```js
<script setup>
import { ref } from 'vue'

const collapsed = ref(localStorage.getItem('qa.sidebar.collapsed') === '1')

function toggleCollapsed() {
  collapsed.value = !collapsed.value
  localStorage.setItem('qa.sidebar.collapsed', collapsed.value ? '1' : '0')
}
</script>
```

模板——sidebar 加 `:class="{ 'sidebar--collapsed': collapsed }"`，导航区改为 v-for 渲染三个导航项（数据入库/智能问答/统计），并在 sidebar 顶部加收缩按钮：

```html
<aside class="sidebar" :class="{ 'sidebar--collapsed': collapsed }">
  <div class="sidebar-toggle" @click="toggleCollapsed" :title="collapsed ? '展开菜单' : '收起菜单'">
    <svg v-if="collapsed" width="18" height="18" viewBox="0 0 18 18" fill="none">
      <path d="M7 4l5 5-5 5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>
    <svg v-else width="18" height="18" viewBox="0 0 18 18" fill="none">
      <path d="M11 4l-5 5 5 5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>
  </div>

  <template v-if="!collapsed">
    <div class="sidebar-brand">…（原品牌区不变）…</div>
  </template>

  <nav class="sidebar-nav">
    <router-link v-for="item in navItems" :key="item.to" :to="item.to"
                 class="nav-item" active-class="nav-item--active"
                 :title="collapsed ? item.label : undefined">
      <span class="nav-icon" v-html="item.icon"></span>
      <template v-if="!collapsed">
        <span class="nav-label">{{ item.label }}</span>
        <span class="nav-badge">{{ item.badge }}</span>
      </template>
    </router-link>
  </nav>

  <template v-if="!collapsed">
    <div class="sidebar-footer">…（原 footer 不变）…</div>
  </template>
</aside>
```

script 中定义 navItems（图标用现有两个 svg + 统计图标）：

```js
const navItems = [
  {
    to: '/ingest', label: '数据入库', badge: 'Ingest',
    icon: '<svg width="20" height="20" viewBox="0 0 20 20" fill="none"><path d="M10.5 3.5v5h5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M4.5 12.5v4h4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M4.5 7.5V5a.5.5 0 01.5-.5h5l3.5 3.5v8a.5.5 0 01-.5.5h-4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  },
  {
    to: '/ask', label: '智能问答', badge: 'Ask',
    icon: '<svg width="20" height="20" viewBox="0 0 20 20" fill="none"><circle cx="10" cy="10" r="7" stroke="currentColor" stroke-width="1.6"/><path d="M7.5 8.5a2.5 2.5 0 114 1.8c-.5.3-.9.7-1 1.2" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><circle cx="10" cy="13.5" r="0.75" fill="currentColor"/></svg>',
  },
  {
    to: '/stats', label: '统计', badge: 'Stats',
    icon: '<svg width="20" height="20" viewBox="0 0 20 20" fill="none"><path d="M4 16V9M10 16V4M16 16v-5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><path d="M3 16h14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
  },
]
```

样式追加（style 块末尾）：

```css
.sidebar-toggle {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  padding: var(--sp-3) var(--sp-4);
  color: rgba(255, 255, 255, 0.4);
  cursor: pointer;
  transition: color var(--duration-fast) var(--ease-out);
}
.sidebar-toggle:hover {
  color: rgba(255, 255, 255, 0.85);
}
.sidebar--collapsed {
  width: 56px;
  min-width: 56px;
}
.sidebar--collapsed .sidebar-nav {
  align-items: center;
}
.sidebar--collapsed .nav-item {
  justify-content: center;
  padding: 10px 0;
}
```

（收缩态下 brand/footer 用 v-if 隐藏，见模板。）

- [ ] **Step 4: 新建 StatsPage.vue**

```vue
<template>
  <div class="page-root">
    <header class="page-header">
      <h1 class="page-title">数据统计</h1>
      <p class="page-subtitle">数据集与任务概览</p>
    </header>
    <div class="page-body">
      <div class="stats-cards">
        <div class="card stat-card" v-for="c in cards" :key="c.label">
          <div class="stat-value">{{ c.value }}</div>
          <div class="stat-label">{{ c.label }}</div>
        </div>
      </div>

      <div class="card" style="margin-top: var(--sp-6)">
        <div class="card-header">数据集明细</div>
        <div class="card-body" style="padding: 0">
          <el-table :data="datasets" stripe empty-text="暂无数据集">
            <el-table-column prop="dataset_id" label="数据集" min-width="140" />
            <el-table-column prop="source_file" label="源文件" min-width="160" />
            <el-table-column prop="table_count" label="表数" width="80" />
            <el-table-column prop="row_count" label="总行数" width="100" />
          </el-table>
        </div>
      </div>

      <div class="card" style="margin-top: var(--sp-6)">
        <div class="card-header">任务统计</div>
        <div class="card-body" style="padding: 0">
          <el-table :data="taskRows" stripe empty-text="暂无任务记录">
            <el-table-column prop="kind" label="类型" width="100" />
            <el-table-column prop="status" label="状态" width="100" />
            <el-table-column prop="dataset" label="数据集/问题" min-width="160" />
            <el-table-column prop="stage" label="阶段" width="110" />
          </el-table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { statsApi } from '../api'

const data = ref({ overview: {}, datasets: [], tasks: { ingest: [], ask: [] } })

const cards = computed(() => [
  { label: '数据集', value: data.value.overview.datasets ?? 0 },
  { label: '总表数', value: data.value.overview.tables ?? 0 },
  { label: '总行数', value: data.value.overview.rows ?? 0 },
  { label: '入库成功', value: data.value.overview.ingest_success ?? 0 },
  { label: '入库失败', value: data.value.overview.ingest_failed ?? 0 },
  { label: '问答次数', value: data.value.overview.ask_count ?? 0 },
])

const taskRows = computed(() => [
  ...data.value.tasks.ingest.map(r => ({ ...r, kind: '入库' })),
  ...data.value.tasks.ask.map(r => ({ ...r, kind: '问答', dataset: r.question })),
])

onMounted(async () => {
  try {
    const { data: d } = await statsApi.get()
    data.value = d
  } catch (e) {
    /* 接口失败时保持空统计 */
  }
})
</script>

<style scoped>
.stats-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: var(--sp-4);
}
.stat-card {
  padding: var(--sp-5);
  text-align: center;
}
.stat-value {
  font-size: 26px;
  font-weight: var(--weight-bold);
  color: var(--accent);
  font-family: var(--font-mono);
}
.stat-label {
  font-size: var(--text-xs);
  color: var(--muted);
  margin-top: var(--sp-1);
}
</style>
```

（`page-root/page-header/page-title/page-subtitle/page-body/card` 等类与现有页面共用全局样式。）

- [ ] **Step 5: 构建验证**

Run: `cd docker/frontend && npm test && npm run build`
Expected: 测试 PASS、构建成功

- [ ] **Step 6: 检查点**

统计页可访问（/stats）、菜单含三项且可收缩。

---

### Task 8: AskPage 三栏拖拽

**Files:**
- Modify: `docker/frontend/src/views/AskPage.vue`

**Interfaces:**
- Consumes: `useResizable`（Task 5）
- Produces: 历史列表（初始 240px，180-380）与附属信息（初始 310px，260-480）两栏可拖拽；宽度 localStorage `qa.pane.history`/`qa.pane.detail`

- [ ] **Step 1: 模板改造**

`qa-layout` 内三栏结构：

```html
<section class="qa-chat">
```
前后各插一个拖拽条。模板关键改动（保留原有内容结构）：

```html
<div class="qa-layout">
  <aside class="qa-sidebar" :style="{ width: historyResize.width + 'px' }">
    …（原历史列表内容不变）…
  </aside>

  <div class="pane-resizer" @mousedown="historyResize.startDrag"></div>

  <section class="qa-chat">…（原对话内容不变）…</section>

  <div class="pane-resizer" @mousedown="detailResize.startDrag"></div>

  <aside class="qa-detail" :style="{ width: detailResize.width + 'px' }">
    …（原附属信息内容不变）…
  </aside>
</div>
```

- [ ] **Step 2: script 改造**

```js
import { useResizable } from '../composables/useResizable'

const historyResize = useResizable({
  initial: Number(localStorage.getItem('qa.pane.history')) || 240,
  min: 180,
  max: 380,
  onPersist: (w) => localStorage.setItem('qa.pane.history', String(w)),
})
const detailResize = useResizable({
  initial: Number(localStorage.getItem('qa.pane.detail')) || 310,
  min: 260,
  max: 480,
  onPersist: (w) => localStorage.setItem('qa.pane.detail', String(w)),
})
```

- [ ] **Step 3: 样式**

删除 `.qa-sidebar { width: 230px; min-width: 230px; }` 中的固定宽度（保留 min-width: 0 或移除），`.qa-detail { width: 310px; min-width: 310px; }` 同样处理；追加：

```css
.pane-resizer {
  width: 6px;
  cursor: col-resize;
  flex-shrink: 0;
  transition: background var(--duration-instant) var(--ease-out);
}
.pane-resizer:hover,
.pane-resizer:active {
  background: var(--accent-soft);
}
```

（qa-sidebar/qa-detail 保留 min-width 由 useResizable 的 min 参数控制；css 中 min-width 改为不设置或与 JS min 一致。）

- [ ] **Step 4: 构建验证**

Run: `cd docker/frontend && npm test && npm run build`
Expected: 测试 PASS、构建成功

- [ ] **Step 5: 检查点**

三栏可拖拽（宽度限制 + localStorage 记忆）。

---

### Task 9: 全量验证与部署

**Files:**
- 无代码改动（验证任务）

- [ ] **Step 1: 后端全部测试**

Run: `cd docker/backend && timeout 300 env SKILL_OLD=... SKILL_SEARCH=... PYTHONPATH=... ./.pylib/bin/pytest tests/ -v`
Expected: 全部 PASS（除既有 2 个 dim_hotel 无关失败外）

- [ ] **Step 2: 前端全部测试**

Run: `cd docker/frontend && npm test`
Expected: 全部 PASS

- [ ] **Step 3: 重建镜像并更新容器**

Run:
```bash
cd /data/excel-smart-qa/docker
docker build -t docker-qa-backend:latest ./backend
docker build -t docker-qa-frontend:latest ./frontend
cd /data/docker
docker-compose up -d qa-backend qa-frontend
```

- [ ] **Step 4: 容器内验证四项功能**

1. 上传一个样例文件（`/skills/excel-smart-qa/samples/宽表_合并单元格.xlsx`）走完整入库 → 成功后检查 `/work` 无 `宽表测试` 目录、uploads 无残留文件（清理生效）
2. `DELETE /api/ingest/{task_id}` 级联删除 → 检查 PG schema/asset 记录、MinIO 对象、目录全消失
3. `GET /api/stats` 返回结构与库内一致
4. 浏览器人工验证：菜单收缩、三栏拖拽（用户验证）

- [ ] **Step 5: 检查点**

四项功能部署完成、自动验证通过，人工项交付用户。
