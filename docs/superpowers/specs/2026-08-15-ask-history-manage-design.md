# AskPage 历史列表增强（删除/新建/一次性说明）设计

日期：2026-08-15
状态：已确认（用户批准后进入实施计划）

## 1. 背景与目标

问答页左侧历史问题列表目前只能查看。增加三个能力：
1. **删除历史问题**（hover 删除按钮 + 二次确认）
2. **新建会话**（清空当前问答窗口）
3. **一次性对话说明**（系统无上下文记忆的提示文案）

## 2. 现状

- `task_store.py:146` 已有 `delete(task_id)`（删 data key + index key，不存在返回 False）
- `ask.py` 无删除路由（`ingest.py:101` 有 `DELETE /{task_id}` 先例，但语义不同——ingest 是级联删数据集）
- 问答任务无 PG/MinIO 资产，删除只清 redis 记录；已保存的人工 chunk 独立存 PG，不受影响
- AskPage 历史列表：`hist-item`（hist-question + hist-meta），header 有「历史问题」+ 数量徽标
- 前端已有纯函数工厂模式（`createSourceDialogs`/`createAskSourceDialogs`）供 vitest 测试

## 3. 设计决策（对话确认）

| 决策点 | 结论 |
|---|---|
| 删除交互 | hover 显示删除按钮 + `ElMessageBox.confirm` 二次确认 |
| 新建行为 | 清空 messages/current/stage/lastTaskId + localStorage(`qa.last.task`) |
| 说明文案位置 | 聊天空状态区「开始提问吧」下方 |
| 删除当前查看任务 | 同步清空视图（lastTaskId 匹配时） |

## 4. 后端

`ask.py` 新增：

```
DELETE /api/ask/{task_id}
```

- 预检：`store.get(task_id)`，不存在或 kind != ask → 404（与 get_ask 同模式）
- 执行 `store.delete(task_id)` → 返回 `{"deleted": true}`
- 无级联、无额外清理

## 5. 前端

### 5.1 api.js

`askApi.remove(id)` = `http.delete('/ask/{encodeURIComponent(id)}')`

### 5.2 AskPage.vue

- **历史项删除**：每个 hist-item 增加 hover 删除按钮（小图标，`.hist-del`）；点击 → `ElMessageBox.confirm('确定删除该历史问题？', '删除确认', {type:'warning'})` → `askApi.remove(h.task_id)` → 成功 `ElMessage.success` + `loadHistory()`；若 `h.task_id === lastTaskId.value` → 清空视图（messages/current/stage/lastTaskId + localStorage.removeItem(LAST_TASK_KEY)）
- **新建按钮**：历史列表 header 加「新建」text 按钮（+ icon）→ 清空会话（同上清空逻辑）→ `ElMessage.info('已新建问答窗口')`
- **说明文案**：聊天空状态区「开始提问吧」下方追加一行（empty-state-desc 第二行）：
  `提示：每次提问相互独立，系统不记忆上下文，请完整描述问题。`
- 逻辑抽取：导出 `createHistoryActions({ api, store, lastTaskKey, onChanged })` 纯函数工厂，返回 `{ deleteTask(h), newChat() }`（注入 api 与 localStorage 存根，供 vitest 测试，与 createSourceDialogs 模式一致）

### 5.3 测试（前端）

`src/__tests__/askHistory.test.js`：
- `deleteTask`：确认后调 api.remove、成功触发 onChanged；取消确认不调 API
- `deleteTask` 删除当前任务（lastTaskId 匹配）→ 清空 store 与 localStorage
- `newChat`：清空 store 与 localStorage、触发 onChanged
- `askApi.remove` 方法存在

### 5.4 测试（后端）

`docker/backend/tests/test_api.py`（或 test_ask_service.py）追加：
- `DELETE /api/ask/{task_id}` 成功（mock store.get 返回 ask 记录 + store.delete）→ 200 `{"deleted": true}`
- 不存在/非 ask → 404

## 6. 错误处理

| 场景 | 处理 |
|---|---|
| 删除失败（redis 异常） | 500（FastAPI 默认），前端 catch 提示删除失败 |
| 删除不存在任务 | 404，前端提示 |
| 删除当前查看任务 | 视图同步清空（见 §5.2） |
| 新建 | 无网络请求，纯前端清空 |

## 7. 范围外

- 删除撤销、批量删除、任务归档
- 删除确认的文案自定义（用默认文案）
