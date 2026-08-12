# 入库历史列表实时状态（SSE）设计文档

- 日期：2026-08-12
- 状态：已批准
- 技术选型：**SSE（Redis Pub/Sub 广播）**，用户明确选定（曾考虑轮询，SSE 方案经工作量对比后拍板）

## 1. 背景与问题

入库历史列表（IngestPage 表格）当前**只在页面加载时拉取一次** + 手动刷新按钮。任务进行中切换到其他页面再切回时，列表直接显示最终状态（success），看不到任务实时推进过程。

现状事实（已核实）：
- 后台线程（`run_ingest`/`run_ask`）每阶段实时 `store.update()` 写入 Redis——**实时写入已存在**，`/api/ingest/tasks` 返回的就是实时 stage/status
- 当前任务进度条是"单任务 SSE（0.5s 后端轮询 Redis + stage 变化推送）+ 5s 轮询兜底"，工作正常，**不动**
- 缺的是历史列表的实时通道

## 2. 目标

入库历史表格实时自动刷新：任务进行中时行状态/阶段自动推进，完成后自动变 success/error，无需手动刷新；切回页面时立即拿到最新状态。

## 3. 架构

```
后台线程 store.update()/create() ──publish──▶ Redis channel `qa:tasks`
                                                  │ (redis.asyncio 订阅)
                                  GET /api/ingest/events (SSE 流)
                                                  │
                                    前端 EventSource → 收到事件 → 刷新列表
```

## 4. 后端改动

### 4.1 `app/task_store.py` — 事件广播（一处改动全局生效）

`create()` 与 `update()` 中，状态写入 pipeline `execute()` **成功后**，单独 `publish("qa:tasks", 完整记录JSON)`：
- 广播放在 pipeline 之外（pipeline 是 MULTI/EXEC 原子块，publish 失败会连坐状态写入——**广播失败不得阻断状态推进**，这是可用性底线）
- 顺序保证：状态先可见，广播后至；客户端按 task_id 幂等处理（重复/乱序事件无害，最终以列表全量刷新为准）
- publish 异常捕获记日志，**不影响** create/update 正常返回
- 所有状态变更点（ingest 8 阶段、ask 6 阶段、创建任务、完成/失败）都走这两个方法，自动全覆盖
- 事件负载 = 完整记录 JSON（含 task_id/kind/stage/status/error/meta/时间戳，即 `store.get()` 的返回值）
- 保持现有方法签名与行为不变，**所有现有调用方零改动**

### 4.2 `app/routers/ingest.py` — 新端点 `GET /api/ingest/events`

- `StreamingResponse` + 事件流，`media_type: text/event-stream`，`X-Accel-Buffering: no`（与现有单任务 SSE 一致）
- 用 `redis.asyncio` 订阅 `qa:tasks`，收到消息 → `event: task` + JSON 完整记录
- **心跳**：每 20 秒推送注释行（`: ping`），防代理/nginx 空闲断连
- **客户端断开清理**：生成器 finally 中取消订阅、关闭连接
- 事件不过滤 kind（ask/ingest 都广播，事件含 kind 字段，前端按需处理）
- 消息负载本身已是完整记录，直接解码转发，**不再回查 Redis**

### 4.3 不动

- 单任务 SSE `/api/ingest/{id}/events`、`/api/ask/{id}/events`
- `sse.py` 的 `sse_stream`（单任务轮询式 SSE 保留）

## 5. 前端改动

### 5.1 `src/api.js`

```js
listEvents: () => new EventSource('/api/ingest/events')
```

### 5.2 `src/stages.js`（新增）— 共享阶段映射

从 `IngestProgress.vue` 提取阶段中文映射，供进度条组件与历史列表复用：
- 导出 `STAGE_LABELS`（`{parsing: '结构解析', ..., done: '就绪', failed: '失败'}`）
- `IngestProgress.vue` 改为引用共享映射（**渲染行为不变**）

### 5.3 `src/views/IngestPage.vue` — 历史列表实时化

通过 `useTaskListLive` composable 接线（组件只负责渲染与事件绑定，逻辑在 composable 内可测）：

- mounted：建立 `listEvents()` 连接，监听 `task` 事件 → `loadHistory()`（全量刷新；列表 ≤50 条，简单可靠）
- **可靠性兜底（SSE 丢事件不可避免，三重兜底）**：
  1. `onopen` → `loadHistory()`（EventSource 自动重连成功后补全量，覆盖断连期间丢失事件）
  2. `visibilitychange` 变为 visible → `loadHistory()`（浏览器后台标签节流 EventSource 的兜底）
  3. 手动"刷新"按钮保留
- onUnmounted → `es.close()`
- 新增"**阶段**"列：进行中（status=running）显示 `STAGE_LABELS[stage]`，已完成显示 `—`
- 进行中任务行高亮（与现有 tag-pill running 样式一致：`tag-pill--active` + 行背景）

## 6. 测试（TDD，先写测试后实现）

### 6.1 后端（pytest，沿用真实 Redis 集成测试风格）

`tests/test_task_store.py` 扩展：
- `test_create_publishes_event`：create 后订阅 `qa:tasks` 收到完整记录
- `test_update_publishes_event`：update 后收到含最新 stage 的记录
- 清理：订阅后 close；测试 key 用现有 tracked_keys 机制清理

新增 `tests/test_ingest_events_api.py`：
- `test_events_stream_pushes_task_event`：连接 `/api/ingest/events`，对某任务 `store.update()` → 流中读到 `event: task` 且负载含该 task_id/stage（用 TestClient stream 读，后台发布线程）
- 超时保护，避免挂死

### 6.2 前端（引入 vitest）

历史列表实时逻辑抽为 **`src/composables/useTaskListLive.js`**（注入 `listFn`/`eventsFn` 依赖，纯逻辑可测），组件只做接线——**明确采用 composable 方案**，不写组件级测试（避免 @vue/test-utils 依赖）。

- `package.json` 加 `vitest` devDependency；`vite.config.js` 加 `test` 配置（node 环境）
- `src/__tests__/stages.test.js`：STAGE_LABELS 映射完整性（与 IngestProgress 阶段列表一致）
- `src/__tests__/useTaskListLive.test.js`（mock EventSource + fake 调用记录）：
  - `task` 事件触发 → 调用 `listFn`（刷新）
  - `onopen` 触发 → 调用 `listFn`（重连兜底）
  - `es.close()` 在 stop/卸载时被调用

## 7. 错误处理

- SSE 断连：EventSource 内置自动重连 + `onopen` 全量刷新兜底；`onerror` 静默（不弹错）
- 列表接口失败：保留旧数据，不打断 SSE 连接（与现有轮询兜底行为一致）
- 后端广播失败（Redis 不可用）：publish 异常**不阻断**任务状态写入（pipeline 异常时任务存储仍完成——按异常安全处理：publish 失败记日志、状态照常推进）

## 8. 明确不做（YAGNI）

- ask 问答历史列表不改（用户确认现状可接受）
- 任务进度条（单任务 SSE）不动
- 不做全局广播鉴权/持久化重放（事件丢失由 onopen 全量刷新兜底）
- 不引入 WebSocket（当前单向推送 SSE 足够）

## 9. 验收标准

1. 上传任务进行中，入库历史表格状态/阶段列自动推进，完成后自动变 success/error
2. 任务进行中切走页面再切回，列表立即显示最新状态（无需手动刷新）
3. 刷新页面/断网重连后，列表数据完整（onopen 兜底）
4. 进度条（单任务 SSE）行为不变
5. 后端全部 pytest 通过；前端 vitest 通过
6. 镜像重建后（含新端点），容器内全链路验证
