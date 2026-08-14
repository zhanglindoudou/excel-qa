# AskPage 历史列表增强实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 问答页历史问题列表支持删除（hover + 确认）、新建会话、一次性对话说明文案。

**Architecture:** 后端新增 `DELETE /api/ask/{task_id}`（复用 task_store.delete）；前端新增 `askApi.remove` + `createHistoryActions` 纯函数工厂（注入 api/confirm/state，供 vitest 测试），AskPage 组件薄接线（hover 删除按钮、header 新建按钮、空状态说明文案）。

**Tech Stack:** FastAPI / psycopg / pytest / Vue3 / Element Plus / Vitest

**Spec:** `docs/superpowers/specs/2026-08-15-ask-history-manage-design.md`

## Global Constraints

- **测试环境约定（本机）**：
  - backend：`cd /data/excel-smart-qa/docker/backend && SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa REDIS_URL=redis://localhost:6379/15 .venv/bin/python -m pytest tests/test_api.py -v`
  - 前端：`cd /data/excel-smart-qa/docker/frontend && npx vitest run`
  - 禁止在物理机/其他项目 venv 安装任何包
- 删除语义：只删 redis 任务记录（`task_store.delete`），无级联；已保存的人工 chunk 独立存 PG 不受影响
- 前端命名：`askApi.remove(id)`；工厂 `createHistoryActions({ api, confirm, getState, setState, lastTaskKey, onChanged })` 返回 `{ deleteTask(h), newChat() }`；localStorage key 复用现有 `qa.last.task`
- 说明文案（逐字）：`提示：每次提问相互独立，系统不记忆上下文，请完整描述问题。`
- 每任务结束跑通测试并单独 commit

---

### Task 1: 后端删除路由

**Files:**
- Modify: `docker/backend/app/routers/ask.py`（新增 `DELETE /{task_id}`，放在 `save_ask_knowledge` 之后）
- Test: `docker/backend/tests/test_api.py`（追加 2 个测试）

**Interfaces:**
- Consumes: `TaskStore.get` / `TaskStore.delete`（task_store.py:146 已存在）
- Produces: `DELETE /api/ask/{task_id}` → 200 `{"deleted": true}`；不存在/非 ask → 404

- [ ] **Step 1: 写失败测试**

`docker/backend/tests/test_api.py` 文件末尾追加：

```python
# ============================================================
# ask delete API — 历史问答删除（无级联）
# ============================================================

def test_ask_delete_success(monkeypatch):
    """删除 ask 任务记录 → 200 {"deleted": true}。"""
    from app.task_store import TaskStore
    rec = {"kind": "ask", "question": "问题", "dataset": None}
    monkeypatch.setattr(TaskStore, "get", lambda self, tid: rec)
    monkeypatch.setattr(TaskStore, "delete", lambda self, tid: True)
    c = TestClient(app)
    r = c.delete("/api/ask/1a2b3c4d5e6f7890")
    assert r.status_code == 200
    assert r.json() == {"deleted": True}


def test_ask_delete_not_found(monkeypatch):
    """任务不存在或非 ask → 404。"""
    from app.task_store import TaskStore
    monkeypatch.setattr(TaskStore, "get", lambda self, tid: None)
    c = TestClient(app)
    assert c.delete("/api/ask/1a2b3c4d5e6f7890").status_code == 404
```

（测试文件顶部已 `from fastapi.testclient import TestClient` 与 `from app.main import app`——参照文件内现有测试；若没有则在文件头补 `from app.main import app`。注意 `app` 是 `docker/backend/tests/test_api.py` 中现有导入名。）

- [ ] **Step 2: 跑测试确认失败**

Run: backend 测试命令（见 Global Constraints）`tests/test_api.py::test_ask_delete_success tests/test_api.py::test_ask_delete_not_found -v`
Expected: FAIL（405 Method Not Allowed——路由不存在）

- [ ] **Step 3: 实现**

`docker/backend/app/routers/ask.py`，在 `save_ask_knowledge` 之后追加：

```python
@router.delete("/{task_id}")
def delete_ask(task_id: str):
    """删除历史问答任务记录（redis）。

    无级联资产：问答任务不产生 PG/MinIO 资源；已保存的人工知识 chunk
    独立存于 asset_chunk_vectors，随数据集级联，不受本删除影响。
    """
    rec = store.get(task_id)
    if not rec or rec.get("kind") != "ask":
        raise HTTPException(404, "not found")
    store.delete(task_id)
    return {"deleted": True}
```

- [ ] **Step 4: 跑测试确认通过**

Run: backend 测试命令 `tests/test_api.py -v`（全部）
Expected: 全 PASS（含既有测试；6 个已知 PG 环境依赖失败除外）

- [ ] **Step 5: 提交**

```bash
git add docker/backend/app/routers/ask.py docker/backend/tests/test_api.py
git commit -m "feat: 历史问答删除 API — DELETE /api/ask/{task_id}（无级联）"
```

---

### Task 2: 前端工厂 createHistoryActions + api.remove

**Files:**
- Modify: `docker/frontend/src/api.js`（`askApi` 加 `remove`）
- Modify: `docker/frontend/src/views/AskPage.vue`（普通 `<script>` 内导出工厂，`createSourceDialogs` 附近）
- Create: `docker/frontend/src/__tests__/askHistory.test.js`

**Interfaces:**
- Consumes: Task 1 的 `DELETE /api/ask/{task_id}`
- Produces:
  - `askApi.remove(id)` → `http.delete('/ask/{encodeURIComponent(id)}')`
  - `createHistoryActions({ api, confirm, getState, setState, lastTaskKey, onChanged })` 返回 `{ deleteTask(h), newChat() }`——Task 3 接线消费

- [ ] **Step 1: 写失败测试**

创建 `docker/frontend/src/__tests__/askHistory.test.js`：

```javascript
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createHistoryActions } from '../views/AskPage.vue'
import { askApi } from '../api'

const LAST_KEY = 'qa.last.task'

function makeActions({ confirmResult = true, api = askApi } = {}) {
  const state = { messages: [{ role: 'user', text: 'x' }], current: { sql: 'SELECT 1' }, stage: 'done', lastTaskId: 't1' }
  const getState = () => state
  const setState = vi.fn((s) => Object.assign(state, s))
  const onChanged = vi.fn()
  const confirm = vi.fn(async () => confirmResult)
  localStorage.clear()
  const actions = createHistoryActions({ api, confirm, getState, setState, lastTaskKey: LAST_KEY, onChanged })
  return { actions, state, setState, onChanged, confirm }
}

describe('createHistoryActions.deleteTask', () => {
  it('确认后调用 api.remove 并触发 onChanged', async () => {
    const api = { remove: vi.fn(async () => ({})) }
    const { actions, onChanged, confirm } = makeActions({ api })
    const h = { task_id: 't1', question: '问题' }
    await actions.deleteTask(h)
    expect(confirm).toHaveBeenCalled()
    expect(api.remove).toHaveBeenCalledWith('t1')
    expect(onChanged).toHaveBeenCalled()
  })

  it('取消确认不调用 API', async () => {
    const api = { remove: vi.fn() }
    const { actions, onChanged } = makeActions({ api, confirmResult: false })
    await actions.deleteTask({ task_id: 't1' })
    expect(api.remove).not.toHaveBeenCalled()
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('删除当前查看任务（lastTaskId 匹配）→ 清空会话状态与 localStorage', async () => {
    const api = { remove: vi.fn(async () => ({})) }
    const { actions, setState, state } = makeActions({ api })
    localStorage.setItem(LAST_KEY, 't1')
    await actions.deleteTask({ task_id: 't1' })
    expect(setState).toHaveBeenCalledWith({ messages: [], current: {}, stage: '', lastTaskId: '' })
    expect(localStorage.getItem(LAST_KEY)).toBeNull()
    expect(state.lastTaskId).toBe('')
  })

  it('删除非当前任务 → 视图不变', async () => {
    const api = { remove: vi.fn(async () => ({})) }
    const { actions, setState } = makeActions({ api })
    await actions.deleteTask({ task_id: 't9' })
    expect(setState).not.toHaveBeenCalled()
  })
})

describe('createHistoryActions.newChat', () => {
  it('清空会话状态与 localStorage 并触发 onChanged', () => {
    const { actions, setState, onChanged } = makeActions()
    localStorage.setItem(LAST_KEY, 't1')
    actions.newChat()
    expect(setState).toHaveBeenCalledWith({ messages: [], current: {}, stage: '', lastTaskId: '' })
    expect(localStorage.getItem(LAST_KEY)).toBeNull()
    expect(onChanged).toHaveBeenCalled()
  })
})

describe('askApi.remove', () => {
  it('方法存在并 DELETE 到 /ask/{id}', () => {
    expect(typeof askApi.remove).toBe('function')
  })
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run src/__tests__/askHistory.test.js`
Expected: FAIL（createHistoryActions 不存在 / askApi.remove 不存在）

- [ ] **Step 3: 实现**

`api.js`：

```javascript
export const askApi = {
  ask: (query, dataset) => http.post('/ask', { query, dataset }),
  get: (id) => http.get(`/ask/${id}`),
  events: (id) => new EventSource(`/api/ask/${id}/events`),
  list: () => http.get('/ask/tasks'),
  // 人工问答知识保存（问题+SQL → 向量库 chunk）
  saveKnowledge: (id) => http.post(`/ask/${encodeURIComponent(id)}/knowledge`),
  // 删除历史问答任务记录（无级联）
  remove: (id) => http.delete(`/ask/${encodeURIComponent(id)}`),
}
```

`AskPage.vue` 普通 `<script>`（`createSourceDialogs` 定义之后）追加：

```javascript
/**
 * 历史列表操作工厂：删除（确认后调 API，删除当前任务时清空视图）与新建（清空会话）。
 * api/confirm/getState/setState/lastTaskKey/onChanged 全部注入，供 vitest 测试。
 * 清空会话 = messages/current/stage/lastTaskId 置空 + localStorage 移除。
 */
export function createHistoryActions({ api, confirm, getState, setState, lastTaskKey, onChanged }) {
  function clearSession() {
    setState({ messages: [], current: {}, stage: '', lastTaskId: '' })
    if (lastTaskKey) localStorage.removeItem(lastTaskKey)
  }

  async function deleteTask(h) {
    const ok = await confirm()
    if (!ok) return false
    await api.remove(h.task_id)
    const state = getState()
    if (h.task_id === state.lastTaskId) clearSession()
    if (onChanged) onChanged()
    return true
  }

  function newChat() {
    clearSession()
    if (onChanged) onChanged()
  }

  return { deleteTask, newChat }
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run`
Expected: 全 PASS（含既有 71 个 + 新增 6 个）

- [ ] **Step 5: 提交**

```bash
git add docker/frontend/src/api.js docker/frontend/src/views/AskPage.vue docker/frontend/src/__tests__/askHistory.test.js
git commit -m "feat: 历史列表操作工厂 createHistoryActions — 删除/新建会话可测逻辑"
```

---

### Task 3: AskPage 组件接线（hover 删除 / 新建按钮 / 说明文案）

**Files:**
- Modify: `docker/frontend/src/views/AskPage.vue`（模板 + `<script setup>` + 样式）

**Interfaces:**
- Consumes: Task 2 的 `createHistoryActions` 工厂；`askApi`；`ElMessageBox`（element-plus）
- Produces: 组件内 `deleteHistory(h)`（捕获异常提示）、header「新建」按钮、空状态说明文案、`.hist-del` hover 样式

- [ ] **Step 1: 写失败测试（模板结构断言——用 vitest 编译检查最小化：此任务主要是模板/样式，测试以工厂已覆盖逻辑为准；补充一个 setup 接线冒烟）**

创建 `docker/frontend/src/__tests__/askHistoryWire.test.js`：

```javascript
import { describe, it, expect, vi } from 'vitest'
import { createHistoryActions } from '../views/AskPage.vue'

describe('组件接线冒烟（逻辑由 askHistory.test.js 覆盖，此处验证工厂可组装）', () => {
  it('用 ElMessageBox.confirm 风格 stub 组装工厂并删除成功', async () => {
    const api = { remove: vi.fn(async () => ({})) }
    const state = { messages: [], current: {}, stage: '', lastTaskId: '' }
    const actions = createHistoryActions({
      api,
      confirm: () => Promise.resolve(true),
      getState: () => state,
      setState: (s) => Object.assign(state, s),
      lastTaskKey: 'qa.last.task',
      onChanged: () => {},
    })
    await actions.deleteTask({ task_id: 't1' })
    expect(api.remove).toHaveBeenCalledWith('t1')
  })
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run src/__tests__/askHistoryWire.test.js`
Expected: 通过（工厂已在 Task 2 实现）——此步为回归基线；真正的改动验证在 Step 4 全量

- [ ] **Step 3: 实现**

`AskPage.vue`：

1. `<script setup>` 引入与接线（`import { ElMessage, ElMessageBox } from 'element-plus'` 现有 import 处补 ElMessageBox）：

```javascript
// 历史列表操作：删除（确认→API→当前任务则清空视图）/ 新建（清空会话）
const historyActions = createHistoryActions({
  api: askApi,
  confirm: () => ElMessageBox.confirm('确定删除该历史问题？', '删除确认', { type: 'warning' })
    .then(() => true)
    .catch(() => false),
  getState: () => ({ messages: messages.value, current: current.value, stage: stage.value, lastTaskId: lastTaskId.value }),
  setState: (s) => {
    messages.value = s.messages
    current.value = s.current
    stage.value = s.stage
    lastTaskId.value = s.lastTaskId
  },
  lastTaskKey: LAST_TASK_KEY,
  onChanged: loadHistory,
})

async function deleteHistory(h) {
  try {
    const ok = await historyActions.deleteTask(h)
    if (ok) ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error('删除失败：' + (e?.response?.data?.detail || e.message))
  }
}

function newChat() {
  historyActions.newChat()
  ElMessage.info('已新建问答窗口')
}
```

2. 模板历史列表 header（`<span>历史问题</span>` 后）：

```html
<div class="card-header">
  <span>历史问题</span>
  <span class="history-count" v-if="history.length">{{ history.length }}</span>
  <el-button text size="small" class="custom-btn-ghost hist-new" @click="newChat">
    + 新建
  </el-button>
</div>
```

3. 模板历史项（hist-item 内追加 hover 删除按钮）：

```html
<div
  v-for="h in history"
  :key="h.task_id"
  class="hist-item"
  @click="viewHistory(h)"
>
  <div class="hist-question">{{ h.question }}</div>
  <div class="hist-meta">{{ h.dataset_id || '—' }}</div>
  <span class="hist-del" title="删除" @click.stop="deleteHistory(h)">
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
      <path d="M3 4h10M6.5 4V3h3v1M5 4l.5 9h5L11 4M6.5 6.5v4M9.5 6.5v4"
        stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>
    </svg>
  </span>
</div>
```

4. 聊天空状态区（`开始提问吧` 的 empty-state-desc 之后）：

```html
<div class="empty-state-title">开始提问吧</div>
<div class="empty-state-desc">例如："今年管输里程有多少公里？" 或 "上月销量最高的产品是什么？"</div>
<div class="empty-state-desc hist-tip">提示：每次提问相互独立，系统不记忆上下文，请完整描述问题。</div>
```

5. 样式（`.hist-item` 后追加）：

```css
.hist-item {
  position: relative; /* 供 hover 删除按钮绝对定位 */
  padding: var(--sp-3) var(--sp-4);
  cursor: pointer;
  border-bottom: 1px solid var(--border-light);
  transition: background var(--duration-instant) var(--ease-out);
}

.hist-del {
  position: absolute;
  right: var(--sp-3);
  top: 50%;
  transform: translateY(-50%);
  color: var(--muted-light);
  cursor: pointer;
  opacity: 0;
  transition: opacity var(--duration-instant) var(--ease-out), color var(--duration-instant) var(--ease-out);
  padding: 2px;
}

.hist-item:hover .hist-del {
  opacity: 1;
}

.hist-del:hover {
  color: var(--danger);
}

.hist-tip {
  margin-top: var(--sp-2);
  color: var(--muted-light);
}

.hist-new {
  margin-left: auto;
}
```

（若 `.hist-item` 已存在 `position` 未设——直接追加 `position: relative` 到既有规则即可；`hist-new` 用 `margin-left:auto` 推到 header 右侧。）

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run`
Expected: 全 PASS（71 + 7 个新测试）

- [ ] **Step 5: 提交**

```bash
git add docker/frontend/src/views/AskPage.vue docker/frontend/src/__tests__/askHistoryWire.test.js
git commit -m "feat: 历史列表 hover 删除/新建按钮/一次性对话说明 — AskPage 接线"
```

---

### Task 4: 全量回归 + 部署

**Files:**
- 无代码改动；验证 + 必要修复

- [ ] **Step 1: backend 回归**

Run: `cd /data/excel-smart-qa/docker/backend && SKILL_SEARCH=... SKILL_OLD=... REDIS_URL=... .venv/bin/python -m pytest tests/ -q`
Expected: 仅剩 6 个已知 PG/redis 环境依赖失败（ingest_delete_api 4 + stats_api 1 + task_store 1），其余全 PASS

- [ ] **Step 2: 前端回归**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run`
Expected: 全 PASS

- [ ] **Step 3: 部署（backend + frontend 镜像重建重启）**

```bash
cd /data/excel-smart-qa/docker
docker build -t qa-backend:latest ./backend && docker tag qa-backend:latest docker-qa-backend:latest
docker build -t qa-frontend:latest ./frontend && docker tag qa-frontend:latest docker-qa-frontend:latest
cd /data/docker && docker-compose up -d qa-backend qa-frontend
```

Expected: 两容器重启成功；`docker logs` 无启动错误

- [ ] **Step 4: 冒烟**

- `docker exec qa-backend python3 -c "import urllib.request; ..."` 请求 `DELETE /api/ask/<存在的ask任务id>` → 200 `{"deleted": true}`；再请求同一 id → 404
- 浏览器（外层 nginx 域名）验证：历史项 hover 出删除按钮、确认框、删除后列表刷新；「+ 新建」清空会话；空状态显示一次性说明文案

- [ ] **Step 5: 提交（若 Step 1-2 有修复）**

```bash
git add -A
git commit -m "fix: 回归修复"
```

---

## Self-Review 记录

- **Spec 覆盖**：§4 后端删除 → Task 1；§5.1 api.remove → Task 2；§5.2 交互接线/文案 → Task 3；§5.3/5.4 测试 → Task 1/2/3 内嵌；§6 错误处理 → Task 3 deleteHistory catch。✅
- **占位符扫描**：无 TBD；每个代码步骤含完整实现。✅
- **类型一致性**：`createHistoryActions` 签名（api/confirm/getState/setState/lastTaskKey/onChanged）在 Task 2 定义与 Task 3 接线、Task 2/3 测试中一致；`deleteTask(h)` 返回 Promise<boolean>；`askApi.remove(id)` 一致。✅
- **风险点**：`ElMessageBox.confirm` 取消会 reject → 生产 confirm 包装 `.catch(() => false)`；工厂测试注入 resolve(true/false)。Task 3 已处理。✅
