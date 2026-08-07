---
comet_change: excel-smart-qa-vector-retrieval
role: technical-design
canonical_spec: openspec
archived-with: 2026-08-08-excel-smart-qa-vector-retrieval
status: final
---

# excel-smart-qa 向量化与检索（vector-retrieval）技术设计

## 1. 背景与目标

`excel-smart-qa` Skill 的 materialize change 已将知识资产落地：结构化数据入 PostgreSQL 独立库 excel_qa（每数据集独立 schema）、资产文件上传 MinIO、关联关系存公共 schema `asset_*` 元数据表。本 change 补齐**检索消费能力**：将 Chunk 资产向量化入 pgvector，提供 CLI 与 HTTP 双入口检索，命中结果**直接携带关联信息（业务表名 + MinIO 对象路径 + 来源 Excel）**，无需二次查询。

本设计深化 open 阶段 design.md 的 D1-D6 决策，补充用户确认的关键方案：**关联快照随向量同行冗余存储**（向量表每行 = 向量 + chunk 内容 + 关联表名 + 关联 MinIO 路径）。

## 2. 现状与约束

- 现状代码：materialize change 提供 `scripts/db_utils.py`（`postgres_params`/`minio_params`/`connect`/`normalize_dataset_id`）、`scripts/common.py`（`load_json`/`save_json`）、4 张 `asset_*` 元数据表（asset_datasets/asset_tables/asset_files/asset_chunks）
- 资产结构：`data/knowledge-assets/<数据集名>/` 下含 `database_schema.json`（表名清单）、`assets-index.json`（来源Excel + chunks 清单）、`minio-objects.json`（上传后生成的 rel→s3:// 映射）、`chunks/<topic>/chunk.json`（topic/标题/内容）
- 环境：flm-embed :8006（OpenAI 兼容 `/v1/embeddings`，gemma3:4b 实测 **768 维**）；PostgreSQL excel_qa 库（用户决策：向量表与业务数据同库，避开 wenshu 业务系统库）；psycopg3（无 `psycopg.extras.execute_values`，批量插入用 `executemany`）
- **硬约束**：不创建 `asset_*` 元数据表（属 materialize change，缺失时降级）；不修改现有脚本与既有测试；SQLite 路径与流水线解析逻辑不受影响

## 3. 设计方案

### 3.1 向量表结构（D1：自带关联快照）

**决策**（用户方案）：`public.asset_chunk_vectors` 单表，每行冗余关联快照列：

| 列 | 类型 | 说明 |
|---|---|---|
| id | BIGSERIAL PK | 自增主键 |
| dataset_id | TEXT | 规范化数据集 ID |
| topic | TEXT | chunk 主题 |
| chunk_id | TEXT | 以 topic 充当（唯一约束支撑幂等） |
| content | TEXT | chunk 内容 |
| embedding | vector(768) | 维度建表时探测固定，`--dim` 可覆盖 |
| tables | JSONB | 关联业务表名列表（来自 database_schema.json） |
| files | JSONB | 关联 MinIO 对象路径列表（来自 minio-objects.json） |
| source_excel | TEXT | 来源 Excel 文件名（来自 assets-index.json） |

- 唯一约束 `(dataset_id, topic, chunk_id)`；建表前 `CREATE EXTENSION IF NOT EXISTS vector`；`IF NOT EXISTS` 幂等
- 任一快照来源文件缺失 → 对应列为空 JSON 数组/空字符串，**不报错**（降级由检索侧处理）

### 3.2 向量化导入（D2/D3）

`scripts/vectorize_chunks.py`：
- 收集 `chunks/<topic>/chunk.json` → 文本 = 主题 + 内容拼接 → POST `{embed-url}/v1/embeddings`（body `{"model": model, "input": text}`，取 `data[0].embedding`）
- 快照就地取材：tables ← `database_schema.json.tables[].表名`；files ← `minio-objects.json.objects` 键；source_excel ← `assets-index.json.来源Excel`
- 幂等：按 dataset_id 先 `DELETE` 再批量插入（`executemany`），单事务，失败回滚
- 服务不可用 → 显式报错非零退出，不吞异常

### 3.3 检索核心（D4/D6：快照优先）

`scripts/vector_search_core.py` 提供共享 `search()`：
- 查询文本 → embedding → `SELECT ... ORDER BY embedding <=> %s LIMIT k`（余弦距离）→ `similarity = 1 - 距离` 阈值过滤
- **回溯组装（快照优先）**：命中行 tables/files/source_excel 非空直接使用（零二次查询）；为空回退 JOIN `asset_tables`/`asset_files`；元数据表不存在或该数据集无记录 → trace 字段置空 + `trace_available: false`，不中断检索
- 结果字段：`{dataset_id, topic, chunk_id, content, similarity, tables, files, source_excel, trace_available}`

### 3.4 双入口（D5）

- CLI `scripts/vector_search.py`：`--query` 必填，`--dataset/--top-k(5)/--threshold(0.6)`，复用 `db_utils.postgres_params`，命中列表或"无命中"，异常非零退出
- HTTP `scripts/vector_search_server.py`：FastAPI + uvicorn（`--host 0.0.0.0 --port 8010`），`GET /search?q=&k=&threshold=&dataset=` → `{"query":..., "results":[...]}`，复用检索核心，异常 500 JSON
- 选型：FastAPI（类型化校验 pydantic、自带 /docs、轻量结构化）；服务只读无状态可随时重启

## 4. 测试策略

- 22 个单测，全 mock（FakeConn/FakeCursor + mock embedding 服务），不依赖真实 PG/embedding：
  - 向量化：成功写入 / 表不存在自动建表 / 重复执行幂等 / 服务不可用非零退出 / 资产缺失快照为空
  - 检索核心：中文查询命中 / 阈值过滤 / 无命中 / 快照优先 / JOIN 回退 / 全缺失 trace_available false
  - CLI：命中输出 / 无命中 / 异常非零退出
  - HTTP：/search 正确 JSON / 参数透传 / 错误 500
- 真实端到端（已执行）：pipeline_mileage 5 chunk 向量化入 excel_qa → CLI + HTTP 双入口中文检索命中含完整关联快照 → 幂等重跑行数不变
- 全量回归：161 测试通过（test_quality_regression.py 为历史基线问题，按既有约定排除）

## 5. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 快照过期（重处理后再向量化前） | 先删后插幂等；重跑向量化即对齐 |
| 维度与模型绑定 | `--dim` 参数化；换模型重跑向量化 |
| embedding 服务不可用 | 显式报错非零退出 |
| pgvector 未启用 | 建表 SQL 含 `CREATE EXTENSION IF NOT EXISTS vector` |
| 大数据量检索慢 | 预留 HNSW 索引（`vector_cosine_ops`）作为可选优化 |

## 6. 部署与回滚

- 部署：requirements.txt 增加 fastapi/uvicorn；4 个新脚本随 skill 分发；SKILL.md 增加"向量检索阶段"说明
- 回滚：删除新脚本与 SKILL.md 章节；`DROP TABLE asset_chunk_vectors` 即无残留；materialize 侧元数据不受影响
- 依赖顺序：materialize 归档后使用回溯能力（无依赖阻塞，缺失降级）
