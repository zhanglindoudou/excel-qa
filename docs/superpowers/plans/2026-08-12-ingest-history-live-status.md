# 入库历史列表实时状态（SSE）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 入库历史表格通过 SSE（Redis Pub/Sub 广播）实时显示任务状态与阶段，切回页面/重连后自动补全量。

**Architecture:** 后台线程 `TaskStore.create/update` 状态落 Redis 后 publish 到 `qa:tasks` channel；新端点 `GET /api/ingest/events` 订阅转发为 SSE 事件流（含心跳）；前端 `useTaskListLive` composable 连接事件流触发列表刷新，onopen/visibilitychange 兜底。已有单任务 SSE 进度条不动。

**Tech Stack:** FastAPI + redis-py (5.0, sync publish / asyncio pubsub)、Vue 3 + Vite 5 + vitest 2、pytest 8 + pytest-asyncio。

## Global Constraints

- 后端 Redis 为真实实例（集成测试风格）：`redis://localhost:6379/1`（测试与运行同一连接参数）
- 广播 channel 名固定：`qa:tasks`（TaskStore 常量 `TASK_EVENT_CHANNEL`）
- 广播必须**不阻断**任务状态写入：publish 在 pipeline execute 成功后单独执行，异常捕获记日志
- 前端 vitest 版本 `^2.1.8`（与 vite 5 兼容），测试环境 `node`（不引入 jsdom）
- **本仓库不是 git 仓库**：所有"Commit"步骤替换为「检查点：测试通过即完成，无需 git 操作」
- 不改动：`sse.py` 单任务流、`/api/ingest/{id}/events`、AskPage、qa-opencode

---

### Task 1: TaskStore 事件广播

**Files:**
- Modify: `docker/backend/app/task_store.py`
- Test: `docker/backend/tests/test_task_store.py`（追加）

**Interfaces:**
- Consumes: 现有 `TaskStore.create(kind, **init) -> str`、`TaskStore.update(task_id, **fields)`（签名不变）
- Produces: 模块常量 `TASK_EVENT_CHANNEL = "qa:tasks"`；create/update 成功写入后向 channel publish 完整记录 JSON（Task 2 订阅它）

- [ ] **Step 1: 写失败测试（追加到 test_task_store.py 末尾）**

```python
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
```

- [ ] **Step 2: 运行确认失败**

Run: `cd docker/backend && python3 -m pytest tests/test_task_store.py::test_create_publishes_event tests/test_task_store.py::test_update_publishes_event -v`
Expected: FAIL（无 channel 发布，get_message 超时返回 None → AssertionError）

- [ ] **Step 3: 实现广播**

在 `task_store.py` 顶部加常量与 `_broadcast` 方法，并在 create/update 的 pipeline `execute()` 之后调用：

```python
import logging

logger = logging.getLogger(__name__)

TASK_EVENT_CHANNEL = "qa:tasks"
```

```python
    def _broadcast(self, rec: dict) -> None:
        """状态写入成功后广播到事件 channel。失败只记日志，不阻断任务状态。"""
        try:
            self._r.publish(TASK_EVENT_CHANNEL, json.dumps(rec, ensure_ascii=False))
        except Exception:
            logger.exception("task 事件广播失败 task=%s", rec.get("task_id"))

    def create(self, kind: str, **init) -> str:
        # ...现有逻辑不变...
        # pipeline.execute() 之后：
        self._broadcast(rec)
        return task_id

    def update(self, task_id: str, **fields):
        # ...现有逻辑不变（包括 rec.update(fields)、pipe.execute()）...
        self._broadcast(rec)
```

- [ ] **Step 4: 运行确认通过**

Run: `cd docker/backend && python3 -m pytest tests/test_task_store.py -v`
Expected: 全部 PASS（含原有测试）

- [ ] **Step 5: 检查点**

任务完成：TaskStore create/update 发布 `qa:tasks` 事件，广播失败不阻断状态写入。

---

### Task 2: `/api/ingest/events` SSE 端点

**Files:**
- Modify: `docker/backend/app/routers/ingest.py`
- Test: Create `docker/backend/tests/test_ingest_events_api.py`

**Interfaces:**
- Consumes: `TASK_EVENT_CHANNEL`（Task 1）、`settings.redis_url`（app.config）
- Produces: `GET /api/ingest/events` → `text/event-stream`，`event: task` + 完整记录 JSON，空闲 20s 发 `: ping` 心跳
- 路由注册顺序要求：`/events` 必须放在 `/{task_id}` 路由**之前**（否则被路径参数捕获）

- [ ] **Step 1: 写失败测试（新建 test_ingest_events_api.py）**

```python
# docker/backend/tests/test_ingest_events_api.py
import json
import threading
import time

from fastapi.testclient import TestClient

from app.main import app
from app.task_store import TaskStore


def test_events_stream_pushes_task_event():
    c = TestClient(app)
    store = TaskStore("redis://localhost:6379/1")
    got = {}

    def read_stream():
        with c.stream("GET", "/api/ingest/events") as r:
            lines = r.iter_lines()
            for line in lines:
                if line.startswith("event: task"):
                    # 事件行下一行是 data:
                    data_line = next((l for l in lines if l.startswith("data: ")), None)
                    got["rec"] = json.loads(data_line[6:])
                    return
                if line.startswith("event: error"):
                    got["error"] = line
                    return

    t = threading.Thread(target=read_stream)
    t.start()
    time.sleep(1.0)  # 等待连接建立并订阅
    tid = store.create("ingest", dataset="sse-demo")
    store.update(tid, stage="parsing")
    t.join(6)
    assert not t.is_alive(), "SSE 流未在 6s 内返回事件"
    assert got.get("rec"), f"未收到 task 事件: {got}"
    assert got["rec"]["task_id"] == tid
    assert got["rec"]["stage"] == "parsing"
```

- [ ] **Step 2: 运行确认失败**

Run: `cd docker/backend && python3 -m pytest tests/test_ingest_events_api.py -v`
Expected: FAIL（404，`/events` 路由不存在）

- [ ] **Step 3: 实现端点**

在 `routers/ingest.py` 中，**`@router.get("/{task_id}")` 之前**添加：

```python
import redis.asyncio as redis_async
from app.task_store import TASK_EVENT_CHANNEL


@router.get("/events")
async def ingest_events():
    """全局任务事件流（SSE）：订阅 Redis 广播 channel，转发任务状态变化。"""

    async def gen():
        r = redis_async.from_url(settings.redis_url, decode_responses=True)
        pubsub = r.pubsub()
        await pubsub.subscribe(TASK_EVENT_CHANNEL)
        try:
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=20)
                if msg and msg["type"] == "message":
                    yield f"event: task\ndata: {msg['data']}\n\n"
                else:
                    yield ": ping\n\n"  # 空闲心跳，防代理断连
        finally:
            await pubsub.unsubscribe(TASK_EVENT_CHANNEL)
            await pubsub.aclose()
            await r.aclose()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
```

- [ ] **Step 4: 运行确认通过**

Run: `cd docker/backend && python3 -m pytest tests/test_ingest_events_api.py -v`
Expected: PASS

- [ ] **Step 5: 回归确认（路由不被遮蔽）**

Run: `cd docker/backend && python3 -m pytest tests/test_api.py -v`
Expected: 全部 PASS（`/api/ingest/tasks` 等路由不受影响）

- [ ] **Step 6: 检查点**

任务完成：`/api/ingest/events` 流式推送 task 事件与心跳；`/{task_id}` 路由正常。

---

### Task 3: 前端 vitest 基础设施

**Files:**
- Modify: `docker/frontend/package.json`
- Modify: `docker/frontend/vite.config.js`
- Test: Create `docker/frontend/src/__tests__/smoke.test.js`

**Interfaces:**
- Produces: `npm test` 命令（vitest run）；Task 4/5 的测试在此环境运行

- [ ] **Step 1: 写冒烟测试（先建目录与文件）**

```js
// docker/frontend/src/__tests__/smoke.test.js
import { describe, it, expect } from 'vitest'

describe('vitest 基础设施', () => {
  it('测试框架可运行', () => {
    expect(1 + 1).toBe(2)
  })
})
```

- [ ] **Step 2: 配置依赖与脚本**

`package.json` 的 `devDependencies` 加 `"vitest": "^2.1.8"`，`scripts` 加：

```json
"test": "vitest run"
```

`vite.config.js` 改为从 `vitest/config` 导入（兼容 test 字段），并加 test 配置：

```js
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: { host: true, port: 5173, proxy: { '/api': 'http://qa-backend:8000' } },
  build: { outDir: 'dist' },
  test: { environment: 'node' },
})
```

- [ ] **Step 3: 安装依赖并运行**

Run: `cd docker/frontend && npm install && npm test`
Expected: 1 test PASS（smoke）

- [ ] **Step 4: 检查点**

任务完成：vitest 可运行，`npm test` 通过。

---

### Task 4: stages.js 共享阶段映射

**Files:**
- Create: `docker/frontend/src/stages.js`
- Modify: `docker/frontend/src/components/IngestProgress.vue`（引用共享映射，渲染行为不变）
- Test: Create `docker/frontend/src/__tests__/stages.test.js`

**Interfaces:**
- Produces: `STAGE_LABELS`（`{parsing:'结构解析', analyzing1:'业务分析', validating1:'逻辑校验', analyzing2:'深度建模', validating2:'一致性校验', materializing:'落地入库', vectorizing:'向量化', done:'就绪', failed:'失败'}`）、`STAGES`（含 desc 的数组，供 IngestProgress）；Task 6 用 `STAGE_LABELS` 渲染阶段列

- [ ] **Step 1: 写失败测试**

```js
// docker/frontend/src/__tests__/stages.test.js
import { describe, it, expect } from 'vitest'
import { STAGE_LABELS, STAGES } from '../stages'

const EXPECTED_KEYS = ['parsing', 'analyzing1', 'validating1', 'analyzing2',
  'validating2', 'materializing', 'vectorizing', 'done', 'failed']

describe('STAGE_LABELS', () => {
  it('覆盖全部阶段 key', () => {
    for (const k of EXPECTED_KEYS) {
      expect(STAGE_LABELS[k], `缺少阶段 ${k}`).toBeTruthy()
    }
  })
  it('就绪阶段映射正确', () => {
    expect(STAGE_LABELS.done).toBe('就绪')
  })
})

describe('STAGES', () => {
  it('每个节点有 key/label/desc', () => {
    for (const s of STAGES) {
      expect(s.key).toBeTruthy()
      expect(s.label).toBeTruthy()
      expect(s.desc).toBeTruthy()
    }
  })
  it('首节点是结构解析', () => {
    expect(STAGES[0].key).toBe('parsing')
  })
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd docker/frontend && npm test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 stages.js**

```js
// docker/frontend/src/stages.js
// 入库流水线阶段定义（IngestProgress 进度条与入库历史列表共用）
export const STAGE_LABELS = {
  parsing: '结构解析',
  analyzing1: '业务分析',
  validating1: '逻辑校验',
  analyzing2: '深度建模',
  validating2: '一致性校验',
  materializing: '落地入库',
  vectorizing: '向量化',
  done: '就绪',
  failed: '失败',
}

export const STAGES = [
  { key: 'parsing', label: '结构解析', desc: '读取 Excel 表结构与字段' },
  { key: 'analyzing1', label: '业务分析', desc: '识别指标、实体与关系' },
  { key: 'validating1', label: '逻辑校验', desc: '验证分析结果的一致性' },
  { key: 'analyzing2', label: '深度建模', desc: '生成说明书、Schema 与 Chunk' },
  { key: 'validating2', label: '一致性校验', desc: '复核模型与原始数据' },
  { key: 'materializing', label: '落地入库', desc: '写入数据库与索引' },
  { key: 'vectorizing', label: '向量化', desc: '构建语义检索向量' },
  { key: 'done', label: '就绪', desc: '数据集可查询' },
]
```

- [ ] **Step 4: 改造 IngestProgress.vue 引用共享映射**

`IngestProgress.vue` script 中删除本地 `stages` 数组定义，改为：

```js
import { STAGES } from '../stages'
// ...
const stages = STAGES
```

（模板与 nodeState 逻辑不动；`failed` 不显示为独立节点，与原行为一致。）

- [ ] **Step 5: 运行确认通过**

Run: `cd docker/frontend && npm test`
Expected: PASS

- [ ] **Step 6: 检查点**

任务完成：STAGE_LABELS/STAGES 共享，IngestProgress 行为不变（构建验证：`npm run build` 无报错）。

---

### Task 5: useTaskListLive composable

**Files:**
- Create: `docker/frontend/src/composables/useTaskListLive.js`
- Test: Create `docker/frontend/src/__tests__/useTaskListLive.test.js`

**Interfaces:**
- Consumes: `listFn: () => Promise<Array>`（拉取列表）、`eventsFn: () => EventSource`（创建事件源，含 addEventListener/onopen/close）
- Produces: `{ refresh, start, stop }`：
  - `start()`：立即 `refresh()` + 建立事件源（`task` 事件与 `onopen` 都触发 `refresh`）
  - `stop()`：关闭事件源（幂等）
  - 组件卸载时自动 `stop()`（onUnmounted）
- Task 6 用它在 IngestPage 接线

- [ ] **Step 1: 写失败测试**

```js
// docker/frontend/src/__tests__/useTaskListLive.test.js
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { useTaskListLive } from '../composables/useTaskListLive'

class MockEventSource {
  constructor(url) {
    this.url = url
    this.listeners = {}
    this.onopen = null
    this.closed = false
    MockEventSource.instances.push(this)
  }
  addEventListener(type, cb) { this.listeners[type] = cb }
  emit(type, data) { if (this.listeners[type]) this.listeners[type]({ data }) }
  close() { this.closed = true }
}
MockEventSource.instances = []

beforeEach(() => { MockEventSource.instances = [] })

describe('useTaskListLive', () => {
  it('start 时立即刷新一次并建立连接', async () => {
    const listFn = vi.fn().mockResolvedValue([])
    const eventsFn = vi.fn(() => new MockEventSource('/api/ingest/events'))
    const { start, stop } = useTaskListLive(listFn, eventsFn)
    start()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(1))
    expect(eventsFn).toHaveBeenCalledTimes(1)
    stop()
  })

  it('task 事件触发刷新', async () => {
    const listFn = vi.fn().mockResolvedValue([])
    const { start, stop } = useTaskListLive(listFn, () => new MockEventSource('/e'))
    start()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(1))
    const es = MockEventSource.instances[0]
    es.emit('task', '{"task_id":"x","stage":"parsing"}')
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(2))
    stop()
  })

  it('onopen 触发刷新（重连兜底）', async () => {
    const listFn = vi.fn().mockResolvedValue([])
    const { start, stop } = useTaskListLive(listFn, () => new MockEventSource('/e'))
    start()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(1))
    const es = MockEventSource.instances[0]
    es.onopen()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(2))
    stop()
  })

  it('stop 关闭事件源且幂等', () => {
    const { start, stop } = useTaskListLive(() => [], () => new MockEventSource('/e'))
    start()
    const es = MockEventSource.instances[0]
    stop()
    expect(es.closed).toBe(true)
    stop() // 幂等，不抛错
  })

  it('列表拉取失败保留旧数据不抛错', async () => {
    const listFn = vi.fn().mockRejectedValue(new Error('net'))
    const { start, stop, refresh } = useTaskListLive(listFn, () => new MockEventSource('/e'))
    await expect(refresh()).resolves.toBeUndefined()
    start()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalled())
    stop()
  })
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd docker/frontend && npm test`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 composable**

```js
// docker/frontend/src/composables/useTaskListLive.js
import { onUnmounted } from 'vue'

/**
 * 任务列表实时刷新：连接 SSE 事件流，事件/重连时刷新列表。
 * @param {() => Promise<Array>} listFn 拉取列表
 * @param {() => EventSource} eventsFn 创建事件源（addEventListener('task') / onopen / close）
 * @returns {{ refresh: Function, start: Function, stop: Function }}
 */
export function useTaskListLive(listFn, eventsFn) {
  let es = null

  async function refresh() {
    try {
      await listFn()
    } catch (e) {
      // 拉取失败保留旧数据（SSE 连接不受影响）
    }
  }

  function start() {
    refresh()
    if (es) stop()
    es = eventsFn()
    es.addEventListener('task', refresh)
    es.onopen = refresh
  }

  function stop() {
    if (es) {
      es.close()
      es = null
    }
  }

  onUnmounted(stop)
  return { refresh, start, stop }
}
```

- [ ] **Step 4: 运行确认通过**

Run: `cd docker/frontend && npm test`
Expected: 全部 PASS

- [ ] **Step 5: 检查点**

任务完成：composable 行为有测试覆盖（首次加载/事件刷新/onopen 兜底/清理/容错）。

---

### Task 6: api.js + IngestPage 接线（阶段列、高亮、SSE、兜底）

**Files:**
- Modify: `docker/frontend/src/api.js`
- Modify: `docker/frontend/src/views/IngestPage.vue`

**Interfaces:**
- Consumes: `useTaskListLive`（Task 5）、`STAGE_LABELS`（Task 4）
- Produces: 入库历史表格带"阶段"列、running 行高亮、SSE 实时刷新、visibilitychange 兜底

- [ ] **Step 1: api.js 加事件流**

在 `ingestApi` 中追加：

```js
  listEvents: () => new EventSource('/api/ingest/events'),
```

- [ ] **Step 2: IngestPage.vue 接线实时刷新**

script 部分修改：

```js
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { datasetApi, ingestApi } from '../api'
import { useTaskListLive } from '../composables/useTaskListLive'
import { STAGE_LABELS } from '../stages'
// ...

const { refresh, start, stop } = useTaskListLive(loadHistory, ingestApi.listEvents)

function onVisibility() {
  if (document.visibilityState === 'visible') refresh()
}

onMounted(() => {
  start()  // start() 内部已调用 refresh()（即 loadHistory），不要重复调用
  document.addEventListener('visibilitychange', onVisibility)
})
onUnmounted(() => {
  stop()  // composable 内 onUnmounted 已调 stop，此处幂等可留可不留；组件负责移除 visibility 监听
  document.removeEventListener('visibilitychange', onVisibility)
})
```

（删除原 `onMounted(loadHistory)` 行——`start()` 的 `refresh()` 就是 `loadHistory`；手动"刷新"按钮继续调用 `loadHistory()`。）

- [ ] **Step 3: 表格加"阶段"列与行高亮**

历史表格在"状态"列前加一列：

```html
<el-table-column label="阶段" width="110">
  <template #default="{ row }">
    <span v-if="row.status === 'running' && row.stage" class="stage-pill">{{ STAGE_LABELS[row.stage] || row.stage }}</span>
    <span v-else class="stage-idle">—</span>
  </template>
</el-table-column>
```

表格组件加 `:row-class-name` 并定义方法：

```js
function rowClass({ row }) {
  return row.status === 'running' ? 'row--running' : ''
}
```

模板 `<el-table ... :row-class-name="rowClass">`；style 追加：

```css
.row--running {
  background: var(--accent-soft) !important;
}
.stage-pill {
  font-size: var(--text-xs);
  font-weight: var(--weight-semibold);
  color: var(--accent);
  background: var(--accent-soft);
  padding: 2px 8px;
  border-radius: var(--radius-xs);
}
.stage-idle {
  color: var(--muted-light);
}
```

- [ ] **Step 4: 构建验证**

Run: `cd docker/frontend && npm test && npm run build`
Expected: 测试 PASS，构建成功

- [ ] **Step 5: 检查点**

任务完成：历史列表接 SSE 实时刷新、阶段列、running 行高亮、visibilitychange 兜底。

---

### Task 7: 全量验证与部署

**Files:**
- 无代码改动（验证任务）

- [ ] **Step 1: 后端全部测试**

Run: `cd docker/backend && python3 -m pytest tests/ -v`
Expected: 全部 PASS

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

- [ ] **Step 4: 容器内验证 SSE 事件流**

Run: `docker run --rm --network docker_backend alpine/curl -sN --max-time 15 http://qa-frontend:80/api/ingest/events`（观察心跳 `: ping` 每 20s）
再开一个终端用 `docker exec qa-backend python3 -c "from app.task_store import TaskStore; s=TaskStore('redis://my_redis:6379/1'); print(s.create('ingest', dataset='sse-verify'))"` 触发事件，SSE 流中应出现 `event: task` 行。
Expected: 心跳与 task 事件均出现

- [ ] **Step 5: 端到端人工验证**

浏览器打开 `https://excel-qa.local`（basic auth），上传一个 Excel：
1. 进度条实时推进（原有功能不变）
2. 入库历史表格状态/阶段列自动推进（running 高亮 → 自动变 success）
3. 任务进行中切到问答页再切回，列表显示最新状态（无需手动刷新）
4. 刷新浏览器页面，列表数据完整（onopen 兜底）

Expected: ①②③④ 全部符合

- [ ] **Step 6: 检查点**

任务完成：全链路验证通过，交付。
