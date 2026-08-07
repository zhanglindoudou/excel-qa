---
change: excel-smart-qa-vector-retrieval
design-doc: docs/superpowers/specs/2026-08-08-excel-smart-qa-vector-retrieval-design.md
base-ref: 59e12f7baf6ac1fba6b5cf22c1f5e1e60a53b8ab
archived-with: 2026-08-08-excel-smart-qa-vector-retrieval
---

# excel-smart-qa 向量化与检索（vector-retrieval）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 Chunk 资产向量化入 PostgreSQL（pgvector），提供 CLI 与 HTTP 双入口语义检索，命中结果直接携带关联快照（业务表名 + MinIO 对象路径 + 来源 Excel），无需二次查询。

**Architecture:** 新增 4 个脚本（vectorize_chunks / vector_search_core / vector_search / vector_search_server），向量表 `public.asset_chunk_vectors` 每行冗余关联快照列（tables JSONB / files JSONB / source_excel TEXT），检索核心快照优先（非空直接用，为空 JOIN 回溯 asset_* 元数据表降级）。所有单测全 mock，不依赖真实 PG/embedding 服务。

**Tech Stack:** Python 3.12、psycopg 3（已装 3.3.4）、pgvector（CREATE EXTENSION IF NOT EXISTS vector）、flm-embed :8006（OpenAI 兼容 /v1/embeddings，gemma3:4b 768 维）、FastAPI + uvicorn、pytest。

## Global Constraints

- **不创建 asset_\* 元数据表**（属 materialize change，缺失时降级）
- **不修改现有脚本与既有测试**，SQLite 路径与流水线解析逻辑不受影响
- 向量表 `public.asset_chunk_vectors`：单表，每行冗余关联快照列，唯一约束 `(dataset_id, topic, chunk_id)`
- 任一快照来源文件缺失 → 对应列为空 JSON 数组/空字符串，不报错
- 幂等语义：按 dataset_id 先 `DELETE` 再批量 `INSERT`（`executemany`），单事务，失败回滚
- embedding 服务不可用 → 显式报错非零退出，不吞异常
- 检索回溯：快照优先（行内非空直接用，零二次查询）；为空 JOIN 回退；元数据表不存在 → trace_available: false，不中断检索
- HTTP 服务：FastAPI GET /search，只读无状态，可随时重启
- 测试：全 mock（FakeConn/FakeCursor + mock embedding），不依赖真实 PG/embedding
- 维度：768（gemma3:4b 实测），`--dim` 参数化可覆盖

---

### Task 1: 依赖与配置 ✅ 已完成

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/requirements.txt`（追加 fastapi、uvicorn；psycopg 已有 3.3.4）
- 已有依赖：`psycopg`、`fastapi`、`uvicorn`、`requests`（embedding 调用复用 urllib）

**Interfaces:**
- 通过 `db_utils.postgres_params()` 复用 PostgreSQL 连接参数解析（CLI 参数优先，环境变量回退）
- embedding 配置通过各脚本 `--embed-url` / `--model` CLI 参数传入，默认 `http://localhost:8006` / `gemma3:4b`

**验收标准:**
- ✅ requirements.txt 含 fastapi、uvicorn
- ✅ 所有新脚本通过 `db_utils.postgres_params(args)` 获取 PG 连接，默认库 excel_qa
- ✅ embedding 服务地址与模型名可 CLI 参数覆盖

---

### Task 2: 向量化导入（D1/D2/D3）✅ 已完成

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/vectorize_chunks.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_vectorize_chunks.py`

**Interfaces:**
- Consumes: `db_utils.postgres_params` / `connect` / `normalize_dataset_id`；`common.load_json`；chunk 资产 `data/knowledge-assets/<数据集>/chunks/<topic>/chunk.json`；快照来源 `database_schema.json` / `minio-objects.json` / `assets-index.json`
- Produces:
  - `vectorize_chunks.call_embedding(text, embed_url, model) -> list[float]`：调用 OpenAI 兼容 embedding 服务，返回向量列表，服务不可用时 raise RuntimeError
  - `vectorize_chunks.collect_chunks(assets_dir) -> list[tuple[topic, chunk_id, content]]`：遍历 chunks 目录收集所有 chunk
  - `vectorize_chunks.load_snapshot_data(assets_dir) -> tuple[tables, files, source_excel]`：从资产目录读取快照，任一缺失返回空值
  - `vectorize_chunks.vectorize(dataset, args) -> int`：主流程，返回写入行数
  - CLI `--dataset`（必填）、`--dim`（默认 768）、`--embed-url`、`--model`

**验收标准:**
- ✅ 单数据集成功写入：5 chunk 向量化 → `public.asset_chunk_vectors` 建表（含 `CREATE EXTENSION IF NOT EXISTS vector`）→ 先 DELETE 后 INSERT → COMMIT，每行含完整关联快照
- ✅ 表不存在自动建表（`IF NOT EXISTS` 幂等）
- ✅ 重复执行 3 次幂等（行数不变，每轮 1 次 DELETE）
- ✅ embedding 服务不可用 → RuntimeError（非零退出）
- ✅ 资产文件缺失时快照列为空 JSON 数组/空字符串，不报错，正常写入

**测试覆盖（5 个单测）:**
| 测试 | 验证点 |
|---|---|
| `test_vectorize_success` | 完整流程：建表、DELETE→INSERT→COMMIT、快照数据入行 |
| `test_vectorize_table_auto_create` | IF NOT EXISTS 建表、vector(768) 维度 |
| `test_vectorize_idempotent` | 3 轮幂等，每轮 1 DELETE |
| `test_vectorize_embedding_unavailable` | RuntimeError match "embedding 服务不可用" |
| `test_vectorize_missing_assets_no_error` | 快照列为空数组/空字符串 |

---

### Task 3: 检索核心（D4/D6：快照优先）✅ 已完成

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/vector_search_core.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_vector_search_core.py`

**Interfaces:**
- Consumes: `vectorize_chunks.call_embedding`；`psycopg.connect`（直接连接，不复用 db_utils 上下文管理器）
- Produces:
  - `vector_search_core.search(query, dataset, top_k, threshold, params, embed_url, model) -> list[dict]`：查询文本 → embedding → `ORDER BY embedding <=> %s LIMIT k`（余弦距离）→ `similarity = 1 - 距离` 阈值过滤 → 回溯组装 → 返回结果列表
  - `vector_search_core._resolve_trace(cur, row, dataset_id) -> tuple[tables, files, source_excel, trace_available]`：快照优先（行内非空直接用）→ 为空回退 JOIN `asset_tables`/`asset_files`/`asset_datasets` → 均失败 trace_available: false
  - 结果字段：`{dataset_id, topic, chunk_id, content, similarity, tables, files, source_excel, trace_available}`

**验收标准:**
- ✅ 中文查询命中：返回正确结构含相似度 + 快照字段
- ✅ 阈值过滤：similarity < 0.6 的结果被过滤
- ✅ 无命中：返回空列表
- ✅ 快照优先：行内 tables/files/source_excel 非空直接使用，不触发 JOIN
- ✅ JOIN 回退：快照全空时回退 `asset_*` 元数据表获取表名/文件路径/来源 Excel
- ✅ trace_available: false：JOIN 表不存在时所有关联字段为空，trace_available 为 False
- ✅ 数据库不可用 → RuntimeError("数据库查询失败")

**测试覆盖（7 个单测）:**
| 测试 | 验证点 |
|---|---|
| `test_search_chinese_query_hit` | 中文查询命中、结构完整、快照字段正确 |
| `test_search_threshold_filter` | 低于阈值被过滤，高于阈值保留 |
| `test_search_no_hit_empty_snapshots` | 无命中返回空列表 |
| `test_search_snapshot_priority` | 行内快照非空直接使用 |
| `test_search_fallback_to_join` | 快照空时 JOIN 回溯 |
| `test_search_trace_unavailable` | JOIN 表不存在 → trace_available: false |
| `test_search_db_unavailable` | 数据库连接失败 → RuntimeError |

---

### Task 4: CLI 检索入口 ✅ 已完成

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/vector_search.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_vector_search.py`

**Interfaces:**
- Consumes: `vector_search_core.search`；`db_utils.postgres_params`
- Produces:
  - CLI `--query`（必填）、`--dataset`（可选）、`--top-k`（默认 5）、`--threshold`（默认 0.6）、`--embed-url`、`--model`
  - `vector_search.main(argv) -> int`：0 正常（含无命中），1 异常
  - 输出格式：`共 N 条命中` → `dataset= / topic= / similarity= / trace=✓✗` → `tables:` / `files:` / `source:`

**验收标准:**
- ✅ CLI 命中：输出含数据集名、topic、相似度、快照信息、trace 标记
- ✅ CLI 无命中：输出 "无命中"，返回码 0
- ✅ embedding 服务不可用 → 返回码 1 + stderr "embedding 服务不可用"
- ✅ 数据库不可用 → 返回码 1 + stderr "数据库查询失败"
- ✅ 参数传递正确：`--top-k 10 --threshold 0.7 --embed-url http://custom:9000 --model custom-model`

**测试覆盖（5 个单测）:**
| 测试 | 验证点 |
|---|---|
| `test_cli_hit_output` | 命中格式含 dataset/topic/similarity/trace |
| `test_cli_no_hit` | 无命中提示 |
| `test_cli_service_unavailable` | 非零退出 + stderr |
| `test_cli_db_unavailable` | 非零退出 + stderr |
| `test_cli_with_options` | 全部 CLI 参数透传正确 |

---

### Task 5: HTTP 检索服务（D5）✅ 已完成

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/vector_search_server.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_vector_search_server.py`

**Interfaces:**
- Consumes: `vector_search_core.search`；`db_utils.postgres_params`；FastAPI + uvicorn
- Produces:
  - `vector_search_server.create_app(args) -> FastAPI`：创建 FastAPI 应用，绑定 PG 与 embedding 参数
  - `GET /search?q=...&k=5&threshold=0.6&dataset=...` → `{"query": "...", "results": [...]}`
  - `settings.main(argv) -> int`：`--host`（默认 0.0.0.0）、`--port`（默认 8010）、`--embed-url`、`--model`
  - 异常时返回 500 JSON `{"error": "..."}`

**验收标准:**
- ✅ GET /search 返回正确 JSON：`{"query": "...", "results": [{"dataset_id", "topic", "similarity", ...}]}`
- ✅ 无命中：results 为空数组，status 200
- ✅ dataset 参数正确传递到检索核心
- ✅ k 和 threshold 参数正确传递（k=10, threshold=0.7）
- ✅ 检索核心异常 → 500 JSON `{"error": "数据库连接失败"}`

**测试覆盖（5 个单测，使用 FastAPI TestClient）:**
| 测试 | 验证点 |
|---|---|
| `test_search_endpoint_returns_json` | 命中返回正确 JSON 结构 |
| `test_search_endpoint_no_hit` | 无命中 results=[]、200 |
| `test_search_endpoint_with_dataset` | dataset 参数透传 |
| `test_search_endpoint_with_options` | k/threshold 参数透传 |
| `test_search_endpoint_server_error` | 异常 500 JSON 含 error |

---

### Task 6: 文档与端到端验证 ✅ 已完成

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/SKILL.md`（追加"向量检索阶段"说明）
- Modify: `docs/excel-smart-qa-setup-guide.md`（第 3 章更新为实际可用的向量化/检索说明）

**验收标准:**
- ✅ SKILL.md 含向量检索阶段说明：前置条件（embedding 服务、pgvector、materialize 关联关系可选）、CLI + HTTP 双入口用法、幂等语义、回滚方式
- ✅ setup-guide.md 第 3 章更新：含端口、阈值、回溯、回滚方式说明
- ✅ 端到端验证：pipeline_mileage 5 chunk 向量化入 pgvector → CLI 与 HTTP 双入口中文检索命中含完整关联快照 → 幂等重跑行数不变
- ✅ 全量回归：161 测试通过（test_quality_regression.py 4 个失败为历史基线，按既有约定排除）

---

## Self-Review 记录

- **Spec 覆盖**：tasks.md 6 章节共 14 项全部映射（1.1-1.2→T1、2.1-2.4→T2、3.1-3.3→T3、4.1-4.2→T4、5.1-5.2→T5、6.1-6.4→T6）；设计文档 D1-D6 全部覆盖（向量表结构 D1→T2、向量化导入 D2/D3→T2、检索核心 D4/D6→T3、双入口 D5→T4/T5）
- **占位符扫描**：无 TBD/TODO；所有任务含可运行测试与完整实现代码
- **类型一致性**：`call_embedding(text, url, model) -> list[float]` 在各模块间签名一致；`search()` 参数签名在 CLI/HTTP 两侧统一；结果 dict 结构（dataset_id, topic, similarity, tables, files, source_excel, trace_available）在所有模块间相同
- **实施状态**：全部 6 个任务已完成，161 测试通过，真实端到端验证通过（5 chunk 向量入库、CLI/HTTP 中文检索命中含关联快照、幂等重跑）
