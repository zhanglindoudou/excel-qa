# 人工问答知识入库（answer_sql chunk）设计

日期：2026-08-14
状态：已确认（用户批准后进入实施计划）

## 1. 背景与目标

历史问答结果中，人工认为回答得好（SQL 准确、答案正确）时，可将「问题 + SQL」保存为新 chunk 写入向量库。之后用户提出相似问题时，检索命中的 chunk 若带已验证 SQL（`answer_sql`），该 SQL 作为参考注入 SQL 生成 prompt，提升生成质量。

**目标：**
1. 问答页（AskPage）提供「存入知识库」入口，把当前问答的问题与最终 SQL 保存为向量库新行
2. 检索链路（向量 + 关键词）携带 `answer_sql`，SQL 生成时按有无两种情况适配 prompt
3. 人工 chunk 生命周期与数据集绑定（随数据集删除级联清理），且不受向量化全量重建影响
4. 入库页 chunk 查看改为读 PG，人工 chunk 可见，且不再依赖本地文件

## 2. 现状梳理

- **chunk 两处存放**：资产目录 `chunks/<topic>/chunk.json`（源产物，含 标题/内容/用途说明/可回答问题，入库页展示读它）；PG 表 `public.asset_chunk_vectors`（检索索引：content + embedding + tables/files/source_excel）。实测 chunk.json 约 0.8~1 KB/个。
- **pgvector 是 PostgreSQL 扩展**，`asset_chunk_vectors` 就在 excel_qa 库中，与数据集数据表同库。加 JSONB 列即"内容进库"，无跨系统关联问题。
- **说明书（database-spec.md）不在 PG**：MinIO 主路径 + 本地 skill 目录兜底（`rag_pipeline._locate_spec_from`），运行时按 `dataset_id` 拼路径读取。
- **向量化是全量重建**（`vectorize_chunks.py`）：`DELETE ... WHERE dataset_id = %s` 后全量 INSERT，保证与资产目录一致。
- **数据集删除**（`routers/ingest.py`）：级联删 PG schema、asset_* 表（含 `asset_chunk_vectors`）、MinIO 对象、目录。
- **重新上传 Excel 生成新 uuid**（`ingest.py:46`），人工 chunk 绑旧 dataset_id 不受新数据集影响；"先删后插"误删只发生在同一 dataset_id 上重复跑向量化（CLI 重跑/修复续跑）。

## 3. 设计决策（对话确认）

| 决策点 | 结论 |
|---|---|
| 保存入口 | AskPage 右侧 SQL 卡片附近（「存入知识库」按钮，有 SQL 即可点） |
| 存储位置 | 只写 PG 表 `asset_chunk_vectors`（INSERT 新行），不写资产目录、不进 MinIO |
| chunk 标识 | `topic` = 原始问题（用户原话）；`chunk_id` = 固定值 `manual-qa` |
| 撞键处理 | `ON CONFLICT (dataset_id, topic, chunk_id) DO UPDATE`（重复保存=更新 SQL 与向量） |
| 展示改造 | 入库页 chunks 接口改读 PG 表，Excel/人工 chunk 统一展示 |
| 向量化保护 | DELETE 加 `AND (answer_sql IS NULL OR answer_sql = '')` |
| 删除数据集 | 级联清理自动覆盖人工 chunk，零改动 |
| prompt 适配 | `answer_sql` 有→注入"已验证参考"段；无→现状零变化 |

## 4. 数据模型

`public.asset_chunk_vectors` 加两列（幂等迁移）：

```sql
ALTER TABLE public.asset_chunk_vectors
  ADD COLUMN IF NOT EXISTS answer_sql TEXT,   -- 人工验证过的 SQL；NULL/空 = Excel 解析 chunk
  ADD COLUMN IF NOT EXISTS raw JSONB;          -- chunk.json 原文（展示用，KB 级，不存大对象）
```

`CREATE TABLE IF NOT EXISTS` DDL 同步加两列；对已存在的表执行 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`（幂等迁移，vectorize 每次运行前执行）。

人工 chunk 行示例：
- `dataset_id`：原问答的 dataset_id（绑定数据集，随删除级联）
- `topic`：原始问题文本
- `chunk_id`：`manual-qa`
- `content`：问题文本（关键词检索/展示用）
- `answer_sql`：最终执行成功的 SQL
- `raw`：`{"标题": 问题, "内容": 问题, "可回答问题": [问题]}`（与 chunk.json 结构对齐，前端统一渲染）
- `tables/files/source_excel`：任务 artifacts 中的值（取不到时空值，检索回溯可兜底）
- `embedding`：问题文本向量化

## 5. 保存流程

### 5.1 API

新增 `POST /api/ask/{task_id}/knowledge`（`routers/ask.py`）：

1. `store.get(task_id)`，不存在或 kind != ask → 404
2. 取 `artifacts.sql`、`artifacts.dataset_id`，任一缺失/空 → 400（"该问答无可用 SQL"）
3. 防御校验：`rag_pipeline.validate_select_sql(sql)` 不通过 → 400（确保入库的是只读 SELECT）
4. 调 embedding 服务向量化问题文本（`db_utils.call_embedding`，`embedding_params` 配置）
5. INSERT：
   ```sql
   INSERT INTO public.asset_chunk_vectors
     (dataset_id, topic, chunk_id, content, embedding, tables, files, source_excel, answer_sql, raw)
   VALUES (%s, %s, 'manual-qa', %s, %s::vector, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb)
   ON CONFLICT (dataset_id, topic, chunk_id)
   DO UPDATE SET answer_sql = EXCLUDED.answer_sql,
                 embedding = EXCLUDED.embedding,
                 content = EXCLUDED.content,
                 raw = EXCLUDED.raw,
                 tables = EXCLUDED.tables,
                 files = EXCLUDED.files,
                 source_excel = EXCLUDED.source_excel
   ```
6. 成功返回 `{"saved": true, "dataset_id": ..., "topic": 问题}`

embedding 服务不可用 → 500（提示向量化服务不可用）；PG 异常 → 500。

### 5.2 前端（AskPage.vue）

- SQL 卡片 header 加「存入知识库」按钮（与「复制」并列），`disabled` 条件：无 `current.sql` 或 `busy` 或任务未完成
- 点击 → `askApi.saveKnowledge(taskId)` → 成功 `ElMessage.success('已存入知识库')`，失败提示错误信息
- `src/api.js` 加方法（带 last task id；保存当前完成的任务）

## 6. 检索/展示改造

### 6.1 检索链路携带 answer_sql

- `vector_search_core.py`：SELECT 加 `answer_sql, raw` 两列，结果 dict 加 `answer_sql`、`raw` 字段
- `rag_pipeline.keyword_retrieve`：SELECT 同步加 `answer_sql`（关键词路候选字段与向量路一致，否则 keyword 命中的 chunk 无 answer_sql）

### 6.2 入库页 chunks 接口改读 PG

`GET /api/datasets/{dataset_id}/chunks`（`routers/datasets.py`）：

```sql
SELECT topic, content, raw FROM public.asset_chunk_vectors
WHERE dataset_id = %s ORDER BY topic
```

返回 `{"chunks": [{"topic": ..., "标题": raw->'标题', "内容": raw->'内容' 或 content 兜底, "可回答问题": raw->'可回答问题' 或 []}]}`。raw 缺失（旧数据）时用 content 兜底。前端 IngestPage 字段兼容，无改动。

## 7. SQL 生成 prompt 适配

`generate_sql` 签名加参数 `answer_sql: str | None = None`。`answer_sql` 非空时，在 user_prompt 追加：

```
历史参考 SQL（人工验证过，仅供参考，禁止直接套用）：
<answer_sql>

使用规则：
1. 仅参考其查询结构/聚合口径（如完成率分子分母独立聚合的写法）；
2. 表名、列名必须以数据库说明书为准（当前 schema 为「<schema>」）；
3. WHERE 过滤条件必须按当前用户问题重新判断，禁止照抄旧过滤值。
```

调用点（`ask_service.py`）：
- 单数据集：`best.get("answer_sql")`（best 来自 rerank_top1 或直连构造，直连无该字段 → None）
- 多数据集循环：`best.get("answer_sql")`（best 来自 get_best_for_schema）

`schema` 为 None 时省略第 2 条中的 schema 名（仅提示以说明书为准）。

## 8. 生命周期

- **向量化全量重建**（`vectorize_chunks.py`）：DELETE 改为
  `DELETE FROM public.asset_chunk_vectors WHERE dataset_id = %s AND (answer_sql IS NULL OR answer_sql = '')`
- **重新上传 Excel**：新 uuid，与人工 chunk 无关
- **删除数据集**：现有级联清理（`ingest.py`）按 dataset_id 删整表，人工 chunk 自动删除，零改动
- **直连路径**（指定 dataset 跳过检索）：无检索即无 answer_sql，行为不变

## 9. 错误处理汇总

| 场景 | 处理 |
|---|---|
| task 不存在/非 ask | 404 |
| 无 sql / 无 dataset_id | 400「该问答无可用 SQL」 |
| SQL 校验不通过 | 400「SQL 未通过安全校验」 |
| embedding 服务不可用 | 500「向量化服务不可用」 |
| 入库页 raw 缺失（旧数据） | content 文本兜底展示 |
| answer_sql 空/NULL | prompt 维持现状 |

## 10. 测试计划（TDD）

后端 pytest：
1. `test_vectorize_chunks.py`：DDL 迁移（老表加列）、DELETE 排除 answer_sql 非空行、INSERT 写 raw
2. `test_vector_search_core.py`：SELECT 返回 answer_sql/raw 字段
3. `test_rag_pipeline.py`：keyword_retrieve 带 answer_sql；`generate_sql` 有/无 answer_sql 两种 prompt 分支
4. `test_ask_service.py`（或新 test_knowledge.py）：保存 API——成功插入、撞键更新、缺 sql 400、校验不过 400、embedding 失败 500
5. `test_api.py`/datasets 相关：chunks 接口读 PG 返回结构（raw 解析、content 兜底）

前端 vitest：
6. `AskPage`：按钮 disabled 条件、点击调 API、成功/失败提示
7. `askStageTags` 不动；`askApi.saveKnowledge` 方法存在性

## 11. 范围外（不做）

- 说明书进 PG（MinIO 链路正常，未来可选）
- 人工 chunk 删除/管理 UI（数据集删除已覆盖，后续迭代）
- 多轮对话/答案全文入库（raw 约定 KB 级）
- 保存后立即让新 chunk 参与当前会话（新问题才生效，符合预期）
