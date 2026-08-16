# 数据模型

## 1. 数据集双字段标识（贯穿全系统）

| 标识 | 形态 | 用途 |
|---|---|---|
| `dataset_id` | `uuid.uuid4().hex[:16]`（16 位小写 hex） | **程序标识**：PG schema 名、MinIO 对象前缀、work/assets 目录名、`asset_*` 元数据外键、chunk 的 dataset_id |
| `dataset`（中文名） | 用户上传时填写 | **展示名**：前端下拉 label、统计页、删除提示 |

规则：
- 一一对应由系统维护（上传时生成，任务记录 + `asset_datasets` 双落）
- 注入所有 LLM prompt（`build_dataset_identity_context`）：数据库/SQL/schema/目录相关一律用 uuid；「数据集名称」等展示字段用中文名；**LLM 禁止从文件路径推断映射**
- **uuid 不做 normalize**：数字开头 uuid 若 normalize 会加 `ds_` 前缀导致 schema 对不上、删除/检索 0 命中（`datasets.py`/`vector_search.py` 注释明确记载）

## 2. PostgreSQL（excel_qa 库）

### 2.1 数据集 schema（`"{dataset_id}"`）

每个数据集一个独立 schema，表名 = analysis2 候选逻辑模型英文小写下划线表名（单 Sheet 单表）。建表由 `database_schema.json` 的 `create_sql` 直接执行，约束降级（数据不唯一的主键/UNIQUE 自动回退）。

### 2.2 公共元数据表（public schema）

| 表 | 字段 | 主键 | 写入方 |
|---|---|---|---|
| `asset_datasets` | dataset_id, dataset_name, source_file, created_at(TIMESTAMPTZ DEFAULT now()) | dataset_id | save_relationships / 上传流程 |
| `asset_tables` | dataset_id, table_name, row_count | (dataset_id, table_name) | save_relationships（行数来自 load-stats counted） |
| `asset_files` | dataset_id, rel_path, object_key, file_type | (dataset_id, rel_path) | save_relationships（来自 minio-objects.json） |
| `asset_chunks` | dataset_id, topic, chunk_file, chunk_count(DEFAULT 1) | (dataset_id, topic) | save_relationships |
| `asset_chunk_vectors` | id BIGSERIAL PK, dataset_id, topic, chunk_id, content, embedding vector({dim}), tables JSONB, files JSONB, source_excel, answer_sql, raw JSONB, is_active BOOLEAN DEFAULT TRUE | UNIQUE(dataset_id, topic, chunk_id) | vectorize_chunks（Excel 行）/ save_knowledge（人工行） |

`asset_chunk_vectors` 关键语义：
- **行内快照**（tables/files/source_excel）：检索命中时优先用快照回溯，为空才 JOIN 元数据表（快照优先策略，容忍元数据被删）
- `answer_sql`：Excel chunk 恒 NULL；人工知识 chunk 存验证过的 SQL，检索命中后注入 SQL 生成参考
- `raw`：chunk.json 原文（前端 chunks API 从 raw 解析 标题/内容/可回答问题）
- 重建向量时先删后插**仅删 answer_sql 为空的行**，保留人工行
- `is_active`：**同名失效**——上传同名文件（source_file 相同）入库成功后，旧数据集 chunk 标记 `is_active=FALSE`（最新上传生效）；向量检索与关键词召回均过滤 `is_active=TRUE`。老表迁移 `ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE`（存量默认有效）。**注意**：检索侧为 backend 进程内 import 的模块，改 search skill 代码后需重启 qa-backend 生效（入库侧 subprocess 调用即时生效）

### 2.3 向量检索 SQL（vector_search_core）

```sql
SELECT dataset_id, topic, chunk_id, content, tables, files, source_excel,
       1 - (embedding <=> %s::vector) AS similarity, answer_sql, raw
FROM public.asset_chunk_vectors
WHERE dataset_id = COALESCE(%s, dataset_id)
ORDER BY embedding <=> %s::vector
LIMIT %s
```

阈值过滤在应用层（`similarity < threshold` 丢弃，默认 0.45–0.6）。

### 2.4 关键词检索 SQL（keyword_retrieve）

```sql
SELECT ..., ({'+'.join(['(CASE WHEN content ILIKE %s THEN 1 ELSE 0 END)'] * N)}) AS hit_count
FROM public.asset_chunk_vectors
WHERE content ILIKE %s OR ...   -- 或 dataset_id = %s AND (...)
ORDER BY hit_count DESC, length(content)
LIMIT %s
```

## 3. Redis（默认 db 1）

| Key | 类型 | TTL | 说明 |
|---|---|---|---|
| `{kind}:{task_id}` | string(JSON) | 7 天 | 任务记录（ingest/ask/qa 共用结构） |
| `task_index:{task_id}` | string | 7 天 | task_id → kind 反查索引 |
| `ingest:queue` | list | — | 入库 FIFO 队列（rpush/blpop） |
| channel `qa:tasks` | pubsub | — | 任务状态变更广播（全局 SSE 流） |

任务记录结构见 [backend-internals.md](backend-internals.md) §2.2。**测试约定**：测试套件用 db 15（`TEST_REDIS_URL`），避免污染生产 db 1。

## 4. MinIO（默认 bucket `excel-assets`）

对象布局 = 资产目录镜像：

```
excel-assets/
  {dataset_id}/
    database-spec.md          # 说明书（人读）
    database_metadata.json    # 说明书（LLM 版）
    database_schema.json      # 建表 schema
    assets-index.json         # 对应关系索引
    chunks/{topic}/chunk.json # 检索 Chunk
    ...（其他资产文件）
```

`minio-objects.json`（资产目录内）记录 `{"数据集": uuid, "bucket", "objects": {rel_path: "s3://excel-assets/{uuid}/{rel_path}"}}`，作为元数据回溯数据源。上传失败/未配置时，说明书定位回退本地 `data/{uuid}/`。

## 5. 磁盘目录布局

```
docker/backend（容器内）
  /work/
    uploads/{task_id}{ext}      # 上传的原始 Excel（成功后删除）
    {dataset_id}/               # 入库中间产物（结构描述.json / analysis1.json / analysis2-*-part.json / analysis2.json）
  /assets/                      # = 宿主机 data/（compose 挂载）
    {dataset_id}/               # 知识资产成品（渲染 + 清理后保留）
      database-spec.md  database_metadata.json  database_schema.json
      assets-index.json  load-stats.json  minio-objects.json
      chunks/{topic}/chunk.json  校验报告.md  处理报告.md  校验报告-N.log
    datasets-mapping.json       # 中文名 → {en, description_cn, description_en} 映射
.opencode/skills（只读挂载）
  excel-smart-qa/               # 入库 skill（scripts/ prompts/ templates/）
  excel-smart-qa-search/        # 问答 skill（scripts/rag_pipeline.py 等）
```

清理语义：
- 入库成功：删 `/work/{uuid}` + 原始 excel，保留 `/assets/{uuid}`
- 入库失败：删 `/work/{uuid}` + `/assets/{uuid}`（不完整资产），保留 excel 供重试
- 级联删除：work/assets 目录 + PG + MinIO 全部按 uuid 清除

## 6. 知识资产文件格式

### 6.1 database-spec.md（说明书，13 章节双语）

```
# 数据库说明书 / Database Specification
## 数据集 / Dataset            ← 中文名、数据集ID（schema=uuid）、English、Description
## 整体说明 / Overview
## 表清单与粒度 / Table Inventory
## 字段说明与用户说法映射 / Field Descriptions & User Terminology   ← 核心表格，字段按枚举判定加标注
## 表关系
## 指标计算规则
## 字段分类
## 统计口径
## 特殊数据处理
## 时间字段
## 业务词映射
## SQL生成规则
```

字段标注形态（`_field_annotation`）：
- 枚举列 → `（取值：C0001、…、C0050，共50个[，含空值NULL][，无效值：已取消、退货，统计默认排除]，用 = / IN）`
- 自由文本 → `（自由文本：示例SO20250100006、…，用 LIKE）`
- 日期 → `（日期格式：YYYY-MM-DD / 未识别格式）`

### 6.2 database_schema.json

```json
{
  "database_name": "中文展示名",
  "tables": [{
    "表名": "gas_demand_forecast", "表说明": "...",
    "create_sql": "CREATE TABLE IF NOT EXISTS ... (id INT NOT NULL PRIMARY KEY, region_name VARCHAR(100) NOT NULL, y2023 DECIMAL(18,2), ...)",
    "columns": [{"字段名", "字段类型", "是否可空", "主键", "默认值", "说明", "源列", "来源Sheet", "索引", "长度/精度/标度"}],
    "表关系": []
  }],
  "清洗规则": [{"表名", "字段名", "规则", "说明"}],
  "导入说明": "...",
  "索引语句": ["CREATE INDEX IF NOT EXISTS idx_... ;"],
  "schema约束回退警告": ["..."]
}
```

#### 层级序号表（hierarchy 段）

层级文件（序号列编码上下级关系的报表式 Excel，见 [ingest-pipeline.md](ingest-pipeline.md) §6 与 [层级入库 spec](../superpowers/specs/2026-08-15-hierarchy-excel-ingest-design.md)）的 schema 顶层嵌入 `hierarchy` 段——**列表**，每含层级结构的 sheet 一个元素（多层级 Sheet 完整支持，2026-08-15 最终审查 I3 起），无层级 sheet 不输出该键；每个元素对应两张表（表名/字段名/类型由程序草案 `hierarchy.draft` 固定，分析2 不得改动）。源自原始列名的字段名经确定性清洗为 SQL 合法标识符（空格/全角括号等非法字符 → `_`、连续下划线折叠、重名追加 `_2`、全非法字符回退 `列N`）；**源列保持原始列名**（装载按源列映射单元格），`sum_check` 的键亦为原始列名：

```json
{
  "database_name": "12_支线管道建设库",
  "tables": [
    {"表名": "12_支线管道建设库_groups", "表说明": "层级表", "create_sql": "CREATE TABLE IF NOT EXISTS ...", "columns": [...], "表关系": []},
    {"表名": "12_支线管道建设库", "表说明": "明细表", "create_sql": "CREATE TABLE IF NOT EXISTS ...", "columns": [...], "表关系": []}
  ],
  "hierarchy": [
    {
      "seq_col": "序号",
      "sheet": "12_支线管道建设库",
      "groups_table": "12_支线管道建设库_groups",
      "detail_table": "12_支线管道建设库",
      "rows": [{"row": 2, "level": 1, "name": "建设库", "path": "建设库", "parent_path": null, "is_detail": false}],
      "sum_check": {"2": {"长度 （公里）": "total"}},
      "data_start_row": 5
    }
  ]
}
```

两表语义：

| 表 | 行内容 | 派生列 |
|---|---|---|
| `{sheet}_groups`（层级表） | 每个上级行一行 | `id`（程序自增主键）、`层级级别`（1=最高级）、`父级名称`（根级为空）、`路径`（完整路径，`/` 分隔，如 `建设库/支线管道`） |
| `{sheet}`（明细表） | 叶子行全部数据（含上级行非空列并集） | `id`、`父级名称`、`路径`（**完整路径含自身名**，如 `建设库/支线管道/中俄东线南段`——两种序号形态统一；「某组下明细」查询一律 `LIKE '组/%'`） |

- **路径列**：编码父子关系的完整路径，`/` 分隔；重名组（如两个「支线管道」）由完整路径区分
- **派生列**：`id`/`层级级别`/`父级名称`/`路径` 由装载程序按 `hierarchy.rows` 填充，不取 Excel 值
- **合计校验**：`hierarchy.sum_check` 行级标注 `total`（上级行数值列 ≈ 全部叶子后代之和，容差 1%）与 `attribute`；说明书「层级结构」章节与问答口径据此标注
- **装载**：`load_postgres` 按 `hierarchy` 列表逐 sheet 两表分流（层级表 = 非叶子行，明细表 = 叶子行；sheet 按名取，找不到明确报错）；序号列为数字单元格时强转字符串（VARCHAR 列）
- **表头定位**：装载按元素 `data_start_row`（= 结构描述 `data_range.start_row`）定位表头（其上一行），表头与首条层级行间可能有不入树的空白行/合计行（2026-08-15 最终审查 I2）

### 6.3 chunk.json

```json
{
  "topic": "数据集总览",
  "标题": "...",
  "内容": "纯业务描述（禁止表名/字段名/SQL/schema 细节）",
  "用途说明": "...",
  "来源Excel": "01_地区用气需求预测.xlsx",
  "关联说明书": "database-spec.md",
  "可回答问题": ["2026年哪个地区的用气需求预测值最高？"]
}
```

「可回答问题」会拼接进 embedding 文本（最多 3 条）提升检索命中。

### 6.4 load-stats.json / 校验报告 / 处理报告

- `load-stats.json`：`{"数据集": 中文名, "tables": {表名: {"inserted": N, "counted": N}}}`（写入 vs 回读比对）
- `校验报告.md`：`# 校验报告（第 N 轮）` + 错误/警告计数 + `- [ERROR] CODE: message（位置: path）` 逐条
- `处理报告.md`：输入/阶段/修正轮次/资产清单（行数 = 表头修正后有效行数）
