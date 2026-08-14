# REST API 参考

后端为 FastAPI 服务（`docker/backend/app/main.py`），所有端点前缀 `/api`，统一挂 5 个路由：`ingest`、`ask`、`qa`、`datasets`、`stats`。Swagger 文档地址：`http://<host>:8082/docs`。

约定：
- 时间戳为 Unix epoch 秒（`created_at`/`updated_at`）
- 行数据为「数组的数组」（`rows: [[v1, v2], ...]`），前端自行按 `columns` 转对象数组
- 错误统一 `{"detail": "..."}`，HTTP 状态码见各端点

## 1. 健康检查

### `GET /api/health`

| | |
|---|---|
| 响应 | `{"status": "ok", "version": "0.1.0"}` |

## 2. 数据入库（`/api/ingest`）

### `POST /api/ingest` — 上传 Excel 并创建入库任务

multipart/form-data：

| 字段 | 类型 | 说明 |
|---|---|---|
| `file` | 文件 | 仅 `.xlsx` / `.xls`（按扩展名小写校验） |
| `dataset` | 字符串 | 数据集中文/英文名，正则 `^[\w一-鿿-]+$`，禁止 `..` `/` `\` |

校验失败：`400 {"detail": "数据集名非法，请使用字母开头，仅含字母/数字/下划线/连字符"}` 等。

成功流程（`docker/backend/app/routers/ingest.py`）：
1. 生成 `dataset_id = uuid.uuid4().hex[:16]`（16 位 hex，程序标识）
2. 创建任务记录（kind=`ingest`，status=`pending`，stage=`queued`）
3. 文件落盘 `{work_dir}/uploads/{task_id}{ext}`，`upload_path` 写入任务
4. 任务入队 `ingest:queue`（FIFO 串行）

响应 `200`：
```json
{"task_id": "a1b2c3d4e5f6", "dataset_id": "021b9c646a5b41ce"}
```

### `GET /api/ingest/tasks?limit=50` — 入库任务列表

按 `created_at` 倒序，`limit` 默认 50。每项：
```json
{
  "task_id": "a1b2c3d4e5f6",
  "kind": "ingest",
  "stage": "vectorizing",
  "status": "running",
  "error": null,
  "artifacts": {},
  "meta": {"fix_rounds": 2},
  "dataset": "地区用气需求预测",
  "dataset_id": "021b9c646a5b41ce",
  "filename": "01_地区用气需求预测.xlsx",
  "upload_path": "/work/uploads/a1b2c3d4e5f6.xlsx",
  "created_at": 1723620000.0,
  "updated_at": 1723620010.0
}
```

### `GET /api/ingest/{task_id}` — 任务详情

404：不存在或 `kind != "ingest"`。

### `GET /api/ingest/{task_id}/events` — 单任务 SSE 流

`text/event-stream`，事件类型：

```
event: stage
data: {"stage": "parsing", "error": null, "meta": {...}}

event: done
data: {完整任务记录 JSON}     ← stage 为 done/failed 时发送终态后关闭
```

空闲轮询间隔 0.5s，超时 600s。另有 `event: error`（任务不存在）。

### `GET /api/ingest/events` — 全局任务事件流（广播）

订阅 Redis channel `qa:tasks`，所有任务的每次状态变更都实时推送：

```
event: task
data: {任务记录 JSON}
```

空闲时每 20s 发送 `: ping` 注释行防代理断连（Nginx `proxy_buffering off` + 响应头 `X-Accel-Buffering: no`）。

### `DELETE /api/ingest/{task_id}` — 级联删除数据集

**非 running 才可删**（running → `409 {"detail": "任务正在运行，无法删除"}`）。

级联范围（全部按 `dataset_id` uuid）：
1. PG：`DROP SCHEMA IF EXISTS "{dataset_id}" CASCADE` + 清 `asset_chunk_vectors / asset_chunks / asset_files / asset_tables / asset_datasets` 中该 dataset_id 记录
2. MinIO：删除 `{bucket}/{dataset_id}/` 前缀下全部对象
3. 本地目录：`{work_dir}/{dataset_id}`、`{assets_dir}/{dataset_id}`（`ignore_errors`）

任一 PG/MinIO 清理失败 → `500 {"detail": "级联删除部分失败，任务记录已保留，请重试: ..."}`（任务记录保留以便重试）。全部成功 → `204` 并删除任务记录。

> 旧记录无 `dataset_id` 时按 `dataset` 名回退级联（兼容）；同名任务各有独立 dataset_id，删除互不误伤。

## 3. 智能问答（`/api/ask`）

### `POST /api/ask` — 发起问答

```json
{"query": "上月销量最高的产品是什么？", "dataset": "021b9c646a5b41ce"}   // dataset 可选
```

- `query` 空白 → `400`
- 成功 → 创建 kind=`ask` 任务，daemon 线程执行 `run_ask`，返回 `{"task_id": "..."}`

### `GET /api/ask/tasks?limit=50` — 历史问答列表（问答页「历史问题」数据源）

### `GET /api/ask/{task_id}` — 任务详情

`artifacts` 字段（前端数据来源区/SQL/结果表渲染依据）：

```json
{
  "answer": "上月销量最高的产品是智能网关，销售额 763,808.75 元。",
  "sql": "SELECT ...",
  "columns": ["product_name", "total_revenue"],
  "rows": [["智能网关", 763808.75]],
  "source_excel": "销售明细.xlsx",
  "topic": "销售订单明细分析",
  "dataset_id": "021b9c646a5b41ce",
  "tables": ["sales_orders"]
}
```

`meta` 标记（排障用）：`no_data`（未找到）、`no_data_reason`（查询未能执行原因）、`sql_retried_empty`（空结果证据闸门重试发生）、`sql_retried_error`（执行失败重试发生）、`multi_schema` 语义由 `artifacts.multi_schema=true` + `all_schemas` 表达（多数据集路径）。

### `GET /api/ask/{task_id}/events` — 单任务 SSE（同 ingest 模式）

事件 `stage` 的 stage 值：`rewriting → retrieving → reranking → generating_sql → executing_sql → summarizing → done/failed`。

### `POST /api/ask/{task_id}/knowledge` — 保存人工问答知识

将「问题 + SQL」写入 `public.asset_chunk_vectors` 作为新 chunk（`chunk_id='manual-qa'`，`answer_sql=SQL`，embedding=问题向量，`ON CONFLICT (dataset_id, topic, chunk_id) DO UPDATE` 撞键更新）。

| 错误 | 状态码 |
|---|---|
| 任务不存在 / 非 ask | 404 |
| 无 SQL / 无 dataset_id / 问题为空 / SQL 未通过 `validate_select_sql` | 400（附原因） |
| embedding 或数据库异常 | 500 |

### `DELETE /api/ask/{task_id}` — 删除历史问答

仅删 Redis 任务记录，**无级联**（问答不产生 PG/MinIO 资产；已保存的人工知识 chunk 随数据集级联，不受本删除影响）。成功 `{"deleted": true}`，不存在 404。

## 4. 简洁问答（`/api/qa`）

为外部集成提供的极简接口，只暴露答案不含技术细节。

### `POST /api/qa` — 提问

```json
{"question": "哪个地区销售额最高？", "dataset": null}
```

创建 kind=`qa` 任务（与 ask 同一执行路径 `run_ask`），返回 `{"task_id": "..."}`。

### `GET /api/qa/{task_id}` — 取答案（轮询）

```json
{"status": "done", "answer": "华东地区销售额最高，为 1234.56 万元。"}
```

仅返回 `status` + `answer` 两个字段；kind 为 `qa` 或 `ask` 均可查。

## 5. 数据集（`/api/datasets`）

### `GET /api/datasets` — 数据集列表

查 PG `asset_datasets` 按 `created_at` 倒序，`name_en` 从 `datasets-mapping.json` 按中文名映射：

```json
[
  {"dataset_id": "021b9c646a5b41ce", "name": "地区用气需求预测", "name_en": "gas_demand", "source_file": "01_地区用气需求预测.xlsx"}
]
```

DB 异常时返回 `[]`（不 500）。

### `GET /api/datasets/{dataset_id}/spec` — 数据库说明书全文

读取顺序：本地 `{assets_dir}/{dataset_id}/database-spec.md` → MinIO `{bucket}/{dataset_id}/database-spec.md` → `404 {"detail": "说明书不存在"}`。

```json
{"dataset_id": "021b9c646a5b41ce", "name": "地区用气需求预测", "spec": "# 数据库说明书 / Database Specification\n..."}
```

**路径穿越防护**：`dataset_id` 必须匹配 `^[\w一-鿿-]+$` 且不含 `..`/`/`/`\`（与上传校验一致）。

### `GET /api/datasets/{dataset_id}/chunks` — 检索 Chunk 列表

读 PG `asset_chunk_vectors`（Excel 与人工 chunk 统一可见），`raw` JSONB 解析展示字段，raw 缺失（旧数据）回退 `content`/`topic`：

```json
{
  "dataset_id": "021b9c646a5b41ce",
  "name": "地区用气需求预测",
  "chunks": [
    {"topic": "数据集总览", "标题": "...", "内容": "...", "用途说明": "...", "可回答问题": ["..."]}
  ]
}
```

### `GET /api/datasets/{dataset}/tables` — 表列表

`dataset` 即 PG schema 名（uuid 直接使用，不做 normalize）。查 `information_schema.tables`：

```json
{"dataset": "021b9c646a5b41ce", "name_en": "gas_demand", "schema": "021b9c646a5b41ce", "tables": ["gas_demand_forecast"]}
```

### `GET /api/datasets/{dataset}/tables/{table}/rows?limit=500&offset=0` — 表数据分页

列名经 `information_schema.columns` 白名单读取后安全拼接（双引号包裹），`ORDER BY ctid` 稳定排序：

```json
{
  "dataset": "...", "schema": "...", "table": "gas_demand_forecast",
  "columns": ["region_name", "y2023"],
  "rows": [["华北", 1234.5]],
  "total": 384
}
```

`limit` 约束 1–5000。异常返回 `{"columns": [], "rows": [], "total": 0, "error": "..."}`。

## 6. 统计（`/api/stats`）

### `GET /api/stats` — 数据统计页数据源

```json
{
  "overview": {"datasets": 3, "tables": 7, "rows": 12345,
               "ingest_success": 2, "ingest_failed": 1, "ask_count": 5},
  "datasets": [{"dataset_id": "...", "dataset_name": "...", "source_file": "...",
                "table_count": 2, "row_count": 1000}],
  "tasks": {"ingest": [...], "ask": [...]}
}
```

- PG 部分：`asset_datasets LEFT JOIN asset_tables` 聚合；PG 不可用时数据集统计为空但任务统计仍返回（`pass` 降级）
- 任务部分：Redis 近 7 天（TTL）的 ingest/ask 记录各取 50

## 7. SSE 协议速查

| 端点 | 事件名 | 语义 |
|---|---|---|
| `/api/ingest/{id}/events`、`/api/ask/{id}/events` | `stage` | 阶段流转，`data` 含 `{stage, error, meta}`；相同 stage 不重复推送 |
| 同上 | `done` | 终态，`data` 为完整任务记录，推送后连接关闭 |
| 同上 | `error` | 任务不存在 |
| `/api/ingest/events` | `task` | 任意任务任意变更广播，`data` 为任务记录 JSON |
| 同上 | `: ping` | 空闲心跳（20s） |

前端行为：收到 `done` 后关闭连接；SSE 异常时启用 5s 轮询兜底（`askApi.get` / `ingestApi.get`）。

## 8. CORS 与代理

- 后端 CORS 全放开（`allow_origins=["*"]`，生产由 Nginx 反代收敛）
- Nginx（`docker/frontend/nginx.conf`）：`/api/` → `qa-backend:8000`，`proxy_buffering off`（SSE 必需）、`proxy_read_timeout 600s`；其余 → SPA `index.html`（hash 路由，无需 try_files 回退也安全）
