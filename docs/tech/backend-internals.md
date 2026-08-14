# 后端内部机制

覆盖 `docker/backend/app/` 各模块的机制细节：任务存储、SSE、串行队列、清扫、LLM 客户端、配置、启动流程。

## 1. 配置体系（config.py）

`Settings`（pydantic BaseModel）由 `Settings.from_env()` 在**模块导入时**构建为单例 `settings`。优先级：

```
环境变量 > config.json（skill 的）> 内置默认值
空串一律视为未配置，自动 fallback
```

要点：
- `model_config = {"extra": "ignore"}` 容忍多余环境变量
- 布尔读取：`1/true/yes/on`（大小写不敏感），空串回默认
- `LLM_NO_THINK` 默认 `true`（DeepSeek 等思考模型关闭 thinking 省 token）
- 全部环境变量清单见 [deployment.md](deployment.md) §3

## 2. 任务存储（task_store.py）

### 2.1 Redis key 布局

| Key | 类型 | 说明 |
|---|---|---|
| `{kind}:{task_id}` | string(JSON) | 任务记录，TTL 7 天 |
| `task_index:{task_id}` | string | 值 = kind，用于按 task_id 反查（`_find_key`），TTL 7 天 |
| `{kind}:queue` | list(FIFO) | 串行队列（当前仅 ingest 使用），`rpush`/`blpop` |
| channel `qa:tasks` | pubsub | 状态变更广播（SSE 全局流数据源） |

kind 取值：`ingest` / `ask` / `qa`（qa 是 ask 的极简外壳，任务记录 kind 为 `qa`，但 `/api/qa/{id}` 允许查 `ask`）。

### 2.2 任务记录结构

```json
{
  "task_id": "12位hex", "kind": "ingest", "stage": "queued",
  "status": "pending",          // pending | running | success | error
  "error": null,
  "artifacts": {}, "meta": {},
  "dataset": "中文名", "dataset_id": "16位hex",   // ingest 专属；ask 为 question/dataset
  "filename": "...", "upload_path": "...",        // ingest 专属
  "created_at": 1723620000.0, "updated_at": 1723620010.0
}
```

- `create`：`uuid.uuid4().hex[:12]`，pipeline 双写 data + index，然后 `_broadcast`
- `update`：读-改-写全量 JSON，刷新 `updated_at`，广播；**`meta` 为整体替换语义**（调用方需一次合并全部标记，见 ask_service 注释）
- `list`：`scan_iter(kind:*)` 过滤 string 类型（排除 queue list），按 `created_at` 倒序取 limit
- `delete`：双 key 删除；`get`/`list` 前置 `sweep_stale()`

### 2.3 僵尸任务清扫（双保险）

任务在 **daemon 线程**中执行，进程被杀/重启后 Redis 记录永远停在 `running/pending`——既无法删除（running 409）也不流转。两种清扫兜底：

1. **`sweep_after_restart`（启动清扫）**：`main.py` startup 调用，把全部在途任务标记为失败「服务重启，任务进程中断，已标记为失败，可删除」
2. **`sweep_stale`（节流扫描）**：`get`/`list` 触发，`running/pending` 超过 `task_stale_seconds`（默认 1800s）无更新 → 标记失败「任务进程已中断…」。进程内节流：`min_interval=30s` 内最多扫一次（`_sweep_lock` + 全局时间戳）

**心跳反误杀**：worker 在长任务（单阶段可 >30min，大文件 + LLM 修正循环）期间无法更新任务，独立心跳线程每 60s：
- `touch_pending("ingest")`：静默刷新全部 pending 任务 `updated_at`（不广播）
- `touch(current)`：刷新正在执行任务的 `updated_at`

### 2.4 广播与幂等

`_broadcast` 发布到 `qa:tasks`，失败只记日志不阻断任务状态写入——状态记录与推送解耦，SSE 断线由前端轮询兜底。

## 3. 入库串行队列（ingest_queue.py）

`IngestWorker`：单 daemon 线程从 `ingest:queue` BLPOP 逐个执行，严格 FIFO，一次一个。

- `_loop`：dequeue（1s 超时）→ `get` 校验仍 `pending`（已删/已失败跳过）→ `run_ingest`（可 await 则 asyncio.run）
- **Redis 瞬时故障防护**：dequeue 抛 `ConnectionError` 时兜住，记录日志 1s 后重试——否则 worker 线程死亡、队列永久停摆
- **心跳独立线程**：`_heartbeat_loop` 每 60s 执行 `_heartbeat_if_due`（分段 sleep 0.5s，stop() 最快 0.5s 内退出）
- `ensure_started()`：全局单例，幂等（app 启动调用，失败不阻断启动，任务停留 pending 等 worker 就绪）

## 4. SSE（sse.py + routers）

两种模式：

**任务级轮询（sse.py::sse_stream）**：`/api/{kind}/{id}/events`
- 每 0.5s 调 `get_state()`（可调用对象或 dict），`stage` 变化才推送 `stage` 事件
- `done`/`failed` 推 `done` 事件（完整记录）后 return 关闭
- 600s 超时兜底；state 为 None（任务被删）推 `event: error`

**全局广播（routers/ingest.py::ingest_events）**：`/api/ingest/events`
- `redis.asyncio` pubsub 订阅 `qa:tasks`，消息即任务 JSON 转发为 `event: task`
- 20s 无消息推 `: ping`；客户端断开时 finally 取消订阅并关闭连接

> 实测注意（测试代码记载）：TestClient 会挂在无限流上、ASGITransport 会缓冲整个响应，SSE 测试用真实 uvicorn 子进程。

## 5. LLM 客户端（llm_client.py）

`chat(system, user, ...)`：OpenAI 兼容 `POST {base}/v1/chat/completions`。

- **URL 规范化**：base 不以 `/v1` 结尾时自动补 `/v1`（DeepSeek 官方 base `https://api.deepseek.com` 即如此）
- **认证**：`api_key` 非空 → `Authorization: Bearer`
- **json_mode**：`response_format: {"type": "json_object"}` + 自动剥离 markdown 代码围栏（`_strip_markdown_fence`：完整围栏、仅开围栏、仅尾围栏三种截断形态）
- **no_think**：默认 `settings.llm_no_think`，True 时加 `"thinking": {"type": "disabled"}`
- **重试**：瞬时网络/DNS 故障最多 3 次，退避 2s/4s；最终失败抛 `LLMError`
- 超时默认 180s（LLM_TIMEOUT），`max_tokens` 默认 16000

### skill LLM monkeypatch（ask_service.patch_skill_llm）

skill 的 `db_utils.call_chat` 用 urllib 且**不支持 API key 认证**。`patch_skill_llm()` 在 `run_ask` 首次调用时把 `scripts.db_utils.call_chat` 替换为带认证的封装（`_chat(messages, ...)` 拆分 system/user 后透传 `llm_client.chat`）：
- 惰性：skill 目录可导入才执行（测试环境无 skill 不报错）
- 幂等：`_skill_llm_patched` 全局标记只替换一次
- 不改 skill 任何文件

## 6. 问答编排（ask_service.py）

`run_ask(task_id, question, dataset, store)` 在 daemon 线程执行，细节见 [qa-pipeline.md](qa-pipeline.md)。此处补充编排机制：

- **`_mirror_loop`**：起一个镜像线程每 0.5s 读取 skill 内存任务（`rag_task_store.get_task`），把 stage/meta/artifacts 写入 Redis TaskStore；stage 达 `done/failed` 退出；`run_ask` finally 中 `stop.set()`
- **`json_safe`**：把 Decimal/date 等非 JSON 类型转 float/isoformat，保证 Redis JSON 序列化安全
- **直连路径**（dataset 指定）：跳过检索/rerank，`_fetch_dataset_meta` 从 `asset_datasets` 构造 best（topic/source_excel），`_tables_from_schema_json` 从 `database_schema.json` 读表清单
- **多数据集判定**：`_has_multi_topic_signal` 检测并列连接词（和/与/及/以及/各是多少/分别）或多问号
- **无数据规则**：0 行或执行失败不调 `summarize_answer`，直接「未找到相关数据」（meta 标记 `no_data` / `no_data_reason` / `sql_retried_*`）
- **执行失败重试**：注入 PG 错误让 LLM 修复语法一次（`regenerate_sql_with_error`），避免「查询未能执行」死路
- **空结果重试**：证据闸门 `gate_empty_result` 有证据才 `regenerate_sql_with_values`（注入真实取值，只放宽文本匹配）

### 保存人工知识（save_knowledge）

1. 校验：任务存在且 kind=ask → `artifacts.sql` 与 `dataset_id` 非空 → `validate_select_sql(sql)` 通过 → 问题非空
2. embedding 问题文本（`db_utils.call_embedding`）
3. `INSERT INTO public.asset_chunk_vectors (dataset_id, topic, chunk_id, content, embedding, tables, files, source_excel, answer_sql, raw) VALUES (...) ON CONFLICT (dataset_id, topic, chunk_id) DO UPDATE`，`chunk_id='manual-qa'`
4. `raw` = `{"标题": 问题, "内容": 问题, "可回答问题": [问题]}`；`tables` 取自 artifacts.tables；embedding 以 `::vector` 类型传入

## 7. 启动流程（main.py）

```
FastAPI 创建 + CORS + 5 路由注册
  │
  ├─ startup ① OPENCODE_URL 检查（未配置 → warning 提示 opencode 兜底不可用）
  ├─ startup ② sweep_after_restart：重启清扫在途任务（warning 记录数量）
  ├─ startup ③ ensure_started()：启动入库队列 worker（幂等）
  └─ 任何一步异常只记日志，不阻断服务启动
```

## 8. 日志（logging_config.py）

- 模块导入即 `_configure()`（与 settings 同生命周期）
- 输出到 **stdout**（docker logs 采集），格式 `%(asctime)s %(levelname)s [%(name)s] %(message)s`
- `LOG_LEVEL=debug`：子进程命令/校验输出/修正轮次/检索候选/LLM prompt 全量可见（排障主线）
- `LOG_LEVEL=error`：uvicorn.access 降为 WARNING（降噪）
- 子进程脚本（`run_script`）stdout/stderr 由调用方记录，失败时截取 stderr 后 2000 字符

## 9. 关键可观测日志锚点（LOG_LEVEL=debug/info）

| 日志 | 级别 | 含义 |
|---|---|---|
| `候选[N] ... answer_sql=True` | debug | 检索候选含人工知识 chunk |
| `命中人工知识 chunk（answer_sql 参考已注入 SQL 生成）` | info | 人工 chunk 命中 |
| `SQL 生成 prompt:` | debug | 完整 SQL 生成提示词 |
| `执行 SQL:` / `查询返回 rows=N` | debug | 执行明细 |
| `证据闸门: should_retry=... evidence_cols=...` | info | 空结果判定 |
| `僵尸任务标记失败 ... 已运行/排队 Xs` | warning | 清扫命中 |
| `入库 worker 循环异常(1s 后重试)` | error | 队列自愈 |
