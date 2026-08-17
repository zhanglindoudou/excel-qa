# AskPage 查数形态改造实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 AskPage 中间主区从对话窗口改为单次查询结果式（顶部查询输入条 + 当前查询卡片，替换式），并为结果卡片增加「重试 / 复制 / 存入知识库」操作。

**Architecture:** 单文件前端改造。`markdown.js` 新增 `stripMarkdown` 纯函数供复制按钮剥离回答 Markdown；`AskPage.vue` 的 `messages` 消息流状态整体替换为 `query = { question, answer }` 单查询对象；`createHistoryActions` 工厂同步新状态形状并移除 `newChat`；右栏 SQL 卡片头部的「存入知识库」移到结果卡片工具栏。后端 API / SSE / 轮询 / 右栏其余内容不动。

**Tech Stack:** Vue 3 (`<script setup>`) + Element Plus + markdown-it + Vitest。测试命令 `npm test`（vitest run），构建验证 `npm run build`（vite build 校验模板编译）。

## Global Constraints

- 全部改动限 `docker/frontend` 目录；后端 API、SSE、轮询、任务存储不动
- 测试运行：`cd docker/frontend && npm test`；构建验证：`cd docker/frontend && npm run build`。每个任务结束两者必须全绿
- 不引入新依赖；样式复用现有 CSS 变量（`var(--sp-*)`、`var(--accent)`、`var(--surface-raised)`、`var(--border-light)` 等）
- 提交信息沿用仓库中文 conventional 风格（`feat:` 前缀）
- 仓库无组件级挂载测试（纯函数工厂才单测），UI 改动靠 `npm test` + `npm run build` 验证，模板语法错误会在 import 编译期暴露

## File Structure

| 文件 | 职责 | 改动 |
|---|---|---|
| `docker/frontend/src/markdown.js` | Markdown 渲染（现状）→ 追加纯文本剥离 | Task 1 修改 |
| `docker/frontend/src/__tests__/markdown.test.js` | `renderMarkdown` 测试 → 追加 `stripMarkdown` 用例 | Task 1 修改 |
| `docker/frontend/src/__tests__/askHistory.test.js` | 工厂测试：`clearSession` 断言改 `query` 形状、删 `newChat` 块 | Task 2 修改 |
| `docker/frontend/src/__tests__/askHistoryWire.test.js` | 冒烟测试 state 形状同步 | Task 2 修改 |
| `docker/frontend/src/views/AskPage.vue` | 聊天区 → 查询区（状态/模板/样式） | Task 2、Task 3 修改 |

---

### Task 1: `stripMarkdown` 纯文本剥离函数

**Files:**
- Modify: `docker/frontend/src/markdown.js`
- Test: `docker/frontend/src/__tests__/markdown.test.js`

**Interfaces:**
- Produces: `stripMarkdown(text: string | null) => string` — 渲染为 HTML（html:false）后剥标签、解码实体；空/非字符串输入返回 `''`

- [ ] **Step 1: 在 markdown.test.js 追加 stripMarkdown 测试**

在 `import { renderMarkdown } from '../markdown'` 改为同时导入 stripMarkdown，并在文件末尾追加：

```js
describe('stripMarkdown', () => {
  it('标题/加粗/链接 → 纯文本', () => {
    expect(stripMarkdown('# 标题\n\n**加粗**文本')).toBe('标题\n加粗文本')
    expect(stripMarkdown('[链接](https://example.com)')).toBe('链接')
  })

  it('代码块内容保留为文本', () => {
    expect(stripMarkdown('```python\nprint(1)\n```')).toContain('print(1)')
  })

  it('表格内容保留为文本', () => {
    const out = stripMarkdown('| a | b |\n| - | - |\n| 1 | 2 |')
    expect(out).toContain('a')
    expect(out).toContain('1')
  })

  it('特殊字符实体正确解码', () => {
    expect(stripMarkdown('a < b & c')).toBe('a < b & c')
  })

  it('空/非法输入返回空串', () => {
    expect(stripMarkdown('')).toBe('')
    expect(stripMarkdown(null)).toBe('')
  })
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd docker/frontend && npx vitest run src/__tests__/markdown.test.js`
Expected: FAIL — `stripMarkdown is not a function`（markdown.js 尚未导出）

- [ ] **Step 3: 在 markdown.js 实现 stripMarkdown**

在 `renderMarkdown` 之后追加：

```js
// 纯文本剥离：渲染为 HTML(html:false) 后剥标签 + 解码实体，供「复制回答」用。
// 解码顺序注意：&amp; 必须最后解（否则 &amp;lt; 会被误解为 '<'）。
export function stripMarkdown(text) {
  if (!text) return ''
  const html = renderMarkdown(text)
  return html
    .replace(/<[^>]*>/g, '')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(Number(n)))
    .replace(/&amp;/g, '&')
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd docker/frontend && npx vitest run src/__tests__/markdown.test.js`
Expected: PASS（含原 renderMarkdown 全部用例）

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa && git add docker/frontend/src/markdown.js docker/frontend/src/__tests__/markdown.test.js
git commit -m "feat: markdown 新增 stripMarkdown 纯文本剥离 — 复制回答用

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 2: AskPage 聊天区 → 单次查询结果式

**Files:**
- Modify: `docker/frontend/src/views/AskPage.vue`（template + 两个 script 块 + style）
- Modify: `docker/frontend/src/__tests__/askHistory.test.js`
- Modify: `docker/frontend/src/__tests__/askHistoryWire.test.js`

**Interfaces:**
- Consumes: `stripMarkdown` 非本任务使用（Task 3 用），无依赖
- Produces: `createHistoryActions({ api, confirm, getState, setState, lastTaskKey, onChanged })` 返回 `{ deleteTask }`（**不再返回 `newChat`**）；`clearSession` 清空 `{ query: { question: '', answer: '' }, current: {}, stage: '', lastTaskId: '' }`
- Produces: 组件内状态 `query = ref({ question: '', answer: '' })`、函数 `send() / retry() / copyAnswer() / applyRecord(rec)`（retry/copyAnswer 在 Task 3 接线）

- [ ] **Step 1: 更新工厂测试（先红）**

`src/__tests__/askHistory.test.js` 两处修改：

1. `makeActions` 内的初始 state 改为：
```js
const state = { query: { question: 'x', answer: '' }, current: { sql: 'SELECT 1' }, stage: 'done', lastTaskId: 't1' }
```

2. 删除 `describe('createHistoryActions.newChat', ...)` 整个块（第 67-76 行），并把 `deleteTask` 里两处 `expect(setState).toHaveBeenCalledWith({ messages: [], current: {}, stage: '', lastTaskId: '' })` 改为：
```js
expect(setState).toHaveBeenCalledWith({ query: { question: '', answer: '' }, current: {}, stage: '', lastTaskId: '' })
```

`src/__tests__/askHistoryWire.test.js` 第 7 行 state 改为：
```js
const state = { query: { question: '', answer: '' }, current: {}, stage: '', lastTaskId: '' }
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd docker/frontend && npx vitest run src/__tests__/askHistory.test.js src/__tests__/askHistoryWire.test.js`
Expected: FAIL — `expect(setState).toHaveBeenCalledWith({ query: ... })` 断言不匹配（工厂仍产出 `messages` 形状）

- [ ] **Step 3: 改 createHistoryActions 工厂（AskPage.vue 第一个 script 块）**

`clearSession` 改为：
```js
function clearSession() {
  setState({ query: { question: '', answer: '' }, current: {}, stage: '', lastTaskId: '' })
  if (lastTaskKey) localStorage.removeItem(lastTaskKey)
}
```
删除 `newChat` 函数（整个 `function newChat() {...}`）与返回值里的 `newChat`：`return { deleteTask, newChat }` → `return { deleteTask }`

- [ ] **Step 4: 跑测试确认通过**

Run: `cd docker/frontend && npx vitest run src/__tests__/askHistory.test.js src/__tests__/askHistoryWire.test.js`
Expected: PASS

- [ ] **Step 5: 页面主区改造（script setup）**

`src/views/AskPage.vue` 第二个 script 块（`<script setup>`）：

1. 状态：`const messages = ref([])` → `const query = ref({ question: '', answer: '' })`
2. 删除 `const chatRef = ref(null)`、`scrollToBottom()`、两个 `watch(...)`（messages.length / busy）——无消息堆积不再需要滚动
3. `send()`：开头两行改为
```js
busy.value = true
query.value = { question: question.value.trim(), answer: '' }
const q = question.value
question.value = ''
```
`finish(d)` 内删除 `messages.value.push(msg)`，改为 `query.value.answer = ans`（`ans` 变量本身保留）；`catch` 块内 `messages.value.push({ role: 'assistant', text: '请求失败：' + e.message })` 改为 `query.value.answer = '请求失败：' + e.message`
4. `applyRecord(rec)`：末尾两行改为
```js
query.value = { question: rec.question || '', answer: arts.answer || '' }
```
5. `getState`/`setState` 接线（createHistoryActions 调用处）改为：
```js
getState: () => ({ query: query.value, current: current.value, stage: stage.value, lastTaskId: lastTaskId.value }),
setState: (s) => {
  query.value = s.query
  current.value = s.current
  stage.value = s.stage
  lastTaskId.value = s.lastTaskId
},
```
6. 删除页面级 `newChat()` 函数定义（`function newChat() { historyActions.newChat(); ElMessage.info('已新建查数窗口') }`，其模板按钮已在 Step 6 删除；`deleteHistory` 不动）
7. `import { rowsToObjects } from '../tableRows'` 等其余导入不变

- [ ] **Step 6: 页面主区改造（template + style）**

**template**：`<!-- Center: Chat -->` 的 `<section class="qa-chat">` 整块替换为：

```html
      <!-- Center: Query -->
      <section class="qa-chat">
        <div class="card" style="flex:1; display:flex; flex-direction:column; overflow:hidden;">
          <!-- 查询输入条（顶部） -->
          <div class="query-input-bar">
            <el-input
              v-model="question"
              placeholder="用自然语言描述你想查的数据…"
              size="large"
              @keyup.enter="send"
              :disabled="busy"
              class="query-input"
            >
              <template #append>
                <el-button type="primary" :disabled="!question.trim() || busy" @click="send">查 询</el-button>
              </template>
            </el-input>
          </div>

          <div class="card-body query-body">
            <!-- 空状态 -->
            <div v-if="!query.question" class="empty-state" style="height:100%">
              <div class="empty-state-icon">
                <svg width="56" height="56" viewBox="0 0 56 56" fill="none">
                  <circle cx="28" cy="22" r="12" stroke="currentColor" stroke-width="1.6"/>
                  <path d="M14 44c0-7.7 6.3-14 14-14s14 6.3 14 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
                  <path d="M28 10v5M16 16l4 3M40 16l-4 3" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
                </svg>
              </div>
              <div class="empty-state-title">输入问题，AI 自动生成 SQL 返回数据</div>
              <div class="empty-state-desc">例如："今年管输里程有多少公里？" 或 "上月销量最高的产品是什么？"</div>
              <div class="empty-state-desc hist-tip">提示：每次提问相互独立，系统不记忆上下文，请完整描述问题。</div>
            </div>

            <!-- 当前查询结果卡片（替换式）；操作按钮工具栏在 Task 3 接入 -->
            <div v-else class="query-card">
              <div class="query-card-header">
                <span class="query-q">{{ query.question }}</span>
              </div>
              <div v-if="busy" class="query-loading">
                <div class="shimmer" style="width:100%; height:16px;"></div>
                <div class="query-loading-text">查询中…（右栏流水线实时推进）</div>
              </div>
              <MarkdownText v-else-if="query.answer" :text="query.answer" class="query-answer" />
            </div>
          </div>
        </div>
      </section>
```

（本任务卡片头部只有问题标题；重试/复制/存入知识库工具栏由 Task 3 加入——`retry`/`copyAnswer` 那时才定义。）

左栏历史列表 header 删除「+ 新建」按钮（`<el-button ... class="custom-btn-ghost hist-new">+ 新建</el-button>` 整行）。

**style**：删除 `.chat-msg*`、`.msg-avatar*`、`.msg-bubble*`、`.typing-indicator*`、`@keyframes typing-bounce`、`.chat-input*`、`.send-btn*`、`.hist-new` 全部样式；新增：

```css
/* ── Query ──────────────────────────────────── */

.query-input-bar {
  padding: var(--sp-4);
  border-bottom: 1px solid var(--border-light);
  background: var(--surface);
}

.query-input :deep(.el-input__wrapper) {
  border-radius: var(--radius-sm);
  box-shadow: none;
  border: 1px solid var(--border);
  background: var(--stone);
}

.query-input :deep(.el-input__wrapper:hover) {
  border-color: var(--muted-light);
}

.query-input :deep(.el-input__wrapper.is-focus) {
  border-color: var(--accent);
  box-shadow: var(--shadow-glow);
  background: var(--surface);
}

.query-body {
  flex: 1;
  overflow-y: auto;
  padding: var(--sp-5);
}

.query-card {
  background: var(--surface-raised);
  border: 1px solid var(--border-light);
  border-radius: var(--radius-md);
  padding: var(--sp-4) var(--sp-5);
}

.query-card-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--sp-3);
  margin-bottom: var(--sp-3);
}

.query-q {
  font-size: var(--text-sm);
  font-weight: var(--weight-semibold);
  color: var(--ink);
  line-height: var(--leading-normal);
}

.query-actions {
  display: flex;
  gap: var(--sp-1);
  flex-shrink: 0;
}

.query-loading {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-2) 0;
}

.query-loading-text {
  font-size: var(--text-xs);
  color: var(--muted-light);
}

.query-answer {
  font-size: var(--text-sm);
  line-height: var(--leading-relaxed);
  color: var(--ink);
}
```

- [ ] **Step 7: 全量测试 + 构建验证**

Run: `cd docker/frontend && npm test && npm run build`
Expected: 全部测试 PASS；vite build 成功（模板编译通过）

- [ ] **Step 8: 提交**

```bash
cd /data/excel-smart-qa && git add docker/frontend/src/views/AskPage.vue docker/frontend/src/__tests__/askHistory.test.js docker/frontend/src/__tests__/askHistoryWire.test.js
git commit -m "feat: AskPage 对话窗口改单次查询结果式 — 查询卡片替换消息流

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 3: 结果卡片操作按钮（重试 / 复制 / 存入知识库）

**Files:**
- Modify: `docker/frontend/src/views/AskPage.vue`（template + script setup + style）

**Interfaces:**
- Consumes: `stripMarkdown`（Task 1）、`query`/`busy`/`current`/`canSaveKnowledge`/`saveKnowledge`（Task 2）
- Produces: 组件内函数 `retry()`、`copyAnswer()`；右栏 SQL 卡片头部移除「存入知识库」

- [ ] **Step 1: 实现 retry / copyAnswer（script setup）**

在 `send()` 函数之后追加：

```js
// 重试：重新提交当前问题（查数无上下文，重试即重新跑一次）
function retry() {
  if (!query.value.question || busy.value) return
  question.value = query.value.question
  send()
}

// 复制回答：Markdown → 纯文本 → clipboard
function copyAnswer() {
  const text = stripMarkdown(query.value.answer)
  navigator.clipboard.writeText(text).then(() => {
    ElMessage.success('回答已复制')
  }).catch(() => {
    ElMessage.error('复制失败')
  })
}
```

`import { rowsToObjects } from '../tableRows'` 附近补一行：`import { stripMarkdown } from '../markdown'`

- [ ] **Step 2: 模板接线（三个按钮加回 + 右栏移除）**

1. 结果卡片头部（`<span class="query-q">` 同一行）加入操作工具栏，`retry`/`copyAnswer` 已有定义、`saveKnowledge` 已存在：
```html
<span class="query-actions">
  <el-button text size="small" class="custom-btn-ghost" :disabled="busy" @click="retry">重试</el-button>
  <el-button text size="small" class="custom-btn-ghost" :disabled="!query.answer" @click="copyAnswer">复制</el-button>
  <el-button v-if="canSaveKnowledge(current)" text size="small" class="custom-btn-ghost" @click="saveKnowledge">存入知识库</el-button>
</span>
```
2. 右栏 SQL 卡片 header 删除「存入知识库」按钮，只留「复制」：
```html
<div class="card-header">
  <span>SQL</span>
  <el-button
    v-if="current.sql"
    text
    size="small"
    class="custom-btn-ghost"
    @click="copySQL"
  >复制</el-button>
</div>
```
（`saveKnowledge`/`canSaveKnowledge`/`lastTaskId` 逻辑不动，入口只是搬家）

- [ ] **Step 3: 全量测试 + 构建验证**

Run: `cd docker/frontend && npm test && npm run build`
Expected: 全部测试 PASS；vite build 成功

- [ ] **Step 4: 提交**

```bash
cd /data/excel-smart-qa && git add docker/frontend/src/views/AskPage.vue
git commit -m "feat: 查询结果卡片增加重试/复制/存入知识库操作 — 知识库入口自右栏移入

Co-Authored-By: Claude <noreply@anthropic.com>"
```
