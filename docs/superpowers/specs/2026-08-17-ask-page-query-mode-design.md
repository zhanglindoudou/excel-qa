# AskPage 查数形态改造（对话窗口 → 单次查询结果式）设计

日期：2026-08-17
状态：已确认（用户批准后进入实施计划）

## 1. 背景与目标

问答页（AskPage.vue）目前是典型聊天窗口形态：中间气泡消息流（用户右对齐/助手左对齐/头像/打字动画）、底部「按回车发送」输入条。但产品定位已是**查数**——每次提问相互独立、无多轮对话（README 与页面副标题文案已于 434c54d 统一为「单次查询，无多轮对话」），UI 形态与产品定位不符。

目标：中间主区从「对话窗口」改为「单次查询结果式」：

- 顶部查询输入条，下方只展示**当前这一次查询**（问题 + 回答）
- 提交新查询即替换结果区，无消息堆积、无气泡、无上下文
- 结果卡片提供操作按钮：**重试 / 复制 / 存入知识库**

## 2. 现状

- 中间聊天区：`chat-msg` 气泡（user/assistant）、`msg-avatar` 头像、`typing-indicator` 打字动画、`chat-input-bar` 底部输入条
- 状态：`messages` ref（`{ role, text }` 数组）随每次提问累积；`scrollToBottom` + 两个 `watch` 保证滚到底
- 右栏 SQL 卡片头部已有「存入知识库」「复制」按钮（`canSaveKnowledge` 控制可用性）
- 左栏历史列表 header 有「+ 新建」按钮（`newChat` → `clearSession`）
- `createHistoryActions` 工厂（AskPage.vue 导出，供 vitest）：`deleteTask` / `newChat`，`clearSession` 清 `{ messages, current, stage, lastTaskId }` + localStorage
- 测试只覆盖纯函数工厂（askHistory / askHistoryWire / askKnowledge / askSourceArea / askStageTags），无组件级挂载

## 3. 设计决策（对话确认）

| 决策点 | 结论 |
|---|---|
| 中间主区形态 | 单次查询结果式：顶部输入条 + 下方当前查询卡片，新查询替换旧结果 |
| 左栏「+ 新建」 | 移除（无会话概念，提交新查询即替换；历史列表保留查看/删除） |
| 结果卡片操作按钮 | 重试 / 复制 / 存入知识库，放卡片右上角工具栏 |
| 复制内容 | 复制 LLM 回答的纯文本（去 Markdown 标记）；右栏 SQL「复制」保留 |
| 存入知识库入口 | 移到中间结果卡片；右栏 SQL 卡片头部原按钮移除（避免两处入口） |
| 重试语义 | 重新提交当前 `query.question`（查数无上下文，重试即重新跑一次） |
| 历史点击/刷新恢复 | 行为不变：中间区展示该记录「问题 + 回答」，右栏同步 SQL/结果/来源 |

## 4. 布局设计（中间查询区）

```
┌─────────────────────────────────────────────────┐
│  [用自然语言描述你想查的数据…           ] [查 询] │  ← 查询输入条（顶部）
├─────────────────────────────────────────────────┤
│  空状态：                                     │
│    ◯ 图标                                    │
│    输入问题，AI 自动生成 SQL 返回数据           │
│    例如："今年管输里程有多少公里？" …          │
│    提示：每次提问相互独立，系统不记忆上下文     │
│                                               │
│   ──── 或：查询结果卡片（替换式）────           │
│  Q: 今年管输里程有多少公里？     [重试][复制][存入知识库] │
│  2025年管输里程合计 1,284 公里，同比增长 12.3%… │
│   （MarkdownText 渲染回答）                    │
│                                               │
│   ──── 或：查询中 ────                        │
│  Q: 今年管输里程有多少公里？     [重试 禁用]     │
│  （骨架/「查询中…」，右侧流水线动画实时推进）    │
└─────────────────────────────────────────────────┘
```

三态：空状态 ↔ 查询中 ↔ 结果卡片。每次提交：`query.question = 新问题`、`query.answer = ''`（进查询中态），完成后写入 `answer`（结果态）。

## 5. 交互细节

### 5.1 查询提交（send）

- 输入条顶部：大号输入框（placeholder「用自然语言描述你想查的数据…」）+ 主按钮「查 询」，Enter 触发
- 提交条件/禁用逻辑与现状一致（`!question.trim() || busy`）
- 提交后：`query.question` 置为问题、`answer` 置空；输入框清空
- SSE 事件（stage/done）、轮询兜底、`rowsToObjects` 行转换、`no_data` 提示、错误提示 —— 全部原样保留

### 5.2 结果卡片操作

- **重试**：取 `query.question` 重新走 send 流程（busy 时禁用；当前若为历史记录视图，重试即以该问题发起新查询并替换视图）
- **复制**：`navigator.clipboard.writeText(纯文本回答)`，成功/失败 ElMessage 提示；回答为空时禁用
- **存入知识库**：沿用 `askApi.saveKnowledge(lastTaskId)` + `canSaveKnowledge(current)` 可用性（有 SQL 且有 dataset_id）；成功/失败提示同现状
- 按钮可用性：重试（有 `query.question` 且非 busy）、复制（`query.answer` 非空）、存入知识库（`canSaveKnowledge(current)`）

### 5.3 历史 / 删除 / 恢复

- 历史点击 `viewHistory` → `applyRecord`：中间区显示该记录问题 + 回答，右栏同步 —— 渲染形式从气泡改为查询卡片，逻辑不变
- 删除当前查看任务（`lastTaskId` 匹配）→ `clearSession` 清空 `query/current/stage/lastTaskId` + localStorage（同现状语义）
- 刷新/切窗恢复 `restoreLastTask`：不变（`applyRecord` 同步新状态形状即可）

## 6. 代码改动（docker/frontend/src/views/AskPage.vue，单文件）

### 6.1 状态

- `messages` ref（数组）→ `query = ref({ question: '', answer: '' })`
- 删除 `scrollToBottom` 与 `watch(messages.length)` / `watch(busy)`（无堆积不再需要滚动）

### 6.2 函数

- `send()`：push user 消息 → `query.question = q; query.answer = ''`；`finish()` push assistant 消息 → `query.answer = ans`（`finish` 的 SSE/轮询/转换逻辑不动）
- 新增 `retry()`：`if (!query.value.question || busy.value) return; question.value = query.value.question; send()`
- 新增 `copyAnswer()`：`query.answer` 经 `markdown.js` 新增的 `stripMarkdown()` 剥离为纯文本 → clipboard
- `markdown.js` 新增 `stripMarkdown(text)` 纯函数：先 `renderMarkdown`（html:false，无 XSS），再剥 HTML 标签并解码常见实体（`&amp;`/`&lt;`/`&gt;`/`&quot;`/`&#39;`/`&#NN;`），代码块/表格内容保留为文本
- `applyRecord(rec)`：`messages.value = [user, assistant]` → `query.value = { question: rec.question || '', answer: arts.answer || '' }`
- `createHistoryActions` 工厂：`clearSession()` 清空对象改为 `{ query: { question: '', answer: '' }, current: {}, stage: '', lastTaskId: '' }`；**删除 `newChat`**（按钮已移除）；`deleteTask` 不变
- 右栏 SQL 卡片头部删除「存入知识库」按钮（保留「复制」）

### 6.3 模板与 CSS

- 删除：`chat-msg` 气泡、`msg-avatar`、`typing-indicator`、`chat-input-bar` 胶囊输入样式、`.hist-new` 按钮
- 新增：结果卡片（`.query-card`：问题标题行 + 工具栏 + MarkdownText 正文）、「查询中」加载态（骨架或文字 + 保留右栏流水线动画）、「查 询」按钮样式（常规圆角主按钮，非圆形）
- 空状态文案改为查数语境（见 §7）

### 6.4 文案

- 输入框 placeholder：`用自然语言描述你想查的数据…`
- 空状态：标题「输入问题，AI 自动生成 SQL 返回数据」；示例行保留；提示行保留（`每次提问相互独立，系统不记忆上下文，请完整描述问题。`）
- 按钮：查 询 / 重试 / 复制 / 存入知识库

## 7. 测试（src/__tests__/askHistory.test.js）

- `clearSession` 相关断言：`{ messages: [] ... }` → `{ query: { question: '', answer: '' }, current: {}, stage: '', lastTaskId: '' }`
- 删除 `newChat` describe 块（工厂不再导出）
- `markdown.test.js` 追加 `stripMarkdown` 用例：加粗/标题/链接/代码块/表格 → 纯文本；特殊字符实体正确解码
- 其余测试（askHistoryWire / askKnowledge / askSourceArea / askStageTags）不受影响

## 8. 错误处理

| 场景 | 处理 |
|---|---|
| 查询失败（SSE 错误/请求失败） | `query.answer` 置错误文案，结果卡片展示，可重试（现状消息区同理，仅改渲染位置） |
| 复制失败（clipboard 拒绝） | ElMessage.error('复制失败') |
| 保存知识库失败 | 同现状 ElMessage.error（含后端 detail） |
| 重试时仍 busy | 按钮禁用 |

## 9. 范围外

- 后端 API、SSE、轮询、任务存储 —— 不动
- 右栏流水线 / SQL / 查询结果 / 数据来源 —— 仅移除 SQL 卡片头部的「存入知识库」按钮
- 左栏数据集下拉 —— 不动
- IngestPage / StatsPage —— 不动
