# Comet Design Handoff

- Change: excel-smart-qa-vector-retrieval
- Phase: design
- Mode: compact
- Context hash: 19775fa0f8e97a09ea731fb16a8baaaefb9390e2fe2670e911f30262e176c1ad

Generated-by: comet-handoff.sh

OpenSpec remains the canonical capability spec. This handoff is a deterministic, source-traceable context pack, not an agent-authored summary.

## docs/openspec/changes/excel-smart-qa-vector-retrieval/proposal.md

- Source: docs/openspec/changes/excel-smart-qa-vector-retrieval/proposal.md
- Lines: 1-29
- SHA256: 635cb133376c3fdd1fdc6ceafb39f2b2826aea184b1063e9c056117290803e58

```md
## Why

excel-smart-qa 生成的 Chunk 主题资产（`chunks/<topic>/chunk.json`）目前只是本地文件，无法被业务方直接检索使用。本地环境已就绪（flm-embed :8006 提供 OpenAI 兼容 embedding 接口，已验证可用；PostgreSQL `wenshu` 库为 pgvector/pg17），需要把 Chunk 内容向量化并导入 pgvector 向量表，提供 CLI 与 HTTP 两种检索入口，命中结果能回溯到原始材料（数据表/MinIO 对象/原始文件），使"生成资产"真正变成"可用的知识库"。

## What Changes

- 新增 `scripts/vectorize_chunks.py`：读取 `data/knowledge-assets/<数据集名>/chunks/` 下的 chunk.json，调用本地 embedding 服务（flm-embed :8006）生成向量，写入 pgvector 向量表（含元数据：数据集、主题、chunk id）
- 新增 `scripts/vector_search.py`（CLI）：中文查询 → embedding → pgvector 相似度检索（阈值过滤）→ 输出命中 chunk 及关联材料回溯信息
- 新增 `scripts/vector_search_server.py`（HTTP 服务）：提供 `/search` 接口，复用 CLI 同一检索逻辑
- 新增 pgvector 向量表建表能力（`CREATE EXTENSION vector` + 向量列），幂等执行
- 更新 `SKILL.md` 阶段定义与 `docs/excel-smart-qa-setup-guide.md`；`requirements.txt` 增加向量/HTTP 依赖

## Capabilities

### New Capabilities

- `vector-retrieval`: 知识库向量检索能力——Chunk 内容向量化入 pgvector、CLI 与 HTTP 双入口相似度检索、命中结果回溯到原始材料

### Modified Capabilities

<!-- 无：不修改既有能力需求 -->

## Impact

- **代码**：`.opencode/skills/excel-smart-qa/scripts/` 新增 `vectorize_chunks.py`、`vector_search.py`、`vector_search_server.py`；`SKILL.md`；`docs/excel-smart-qa-setup-guide.md`；`requirements.txt`
- **依赖**：新增 pgvector SQL 能力（PostgreSQL 侧需已装 pgvector 扩展，`wenshu` 库 pg17 镜像已含）、HTTP 服务依赖（如 FastAPI/Flask 选型见 design）
- **外部服务**：依赖本地 embedding 服务 flm-embed :8006 可用
- **兼容性**：不改变五阶段流水线解析逻辑与资产渲染输出；SQLite 检索不受影响
- **范围边界**：依赖 `excel-smart-qa-materialize` 的关联关系元数据做回溯（不阻塞，无元数据时仅返回 chunk 内容）

```

## docs/openspec/changes/excel-smart-qa-vector-retrieval/design.md

- Source: docs/openspec/changes/excel-smart-qa-vector-retrieval/design.md
- Lines: 1-55
- SHA256: 79e9f2afcae63e0c782a2b00f8b4798f1723804310c312189ed2b5ed33badfdb

```md
## Context

Chunk 资产位于 `data/knowledge-assets/<数据集名>/chunks/<topic>/chunk.json`（每主题一个文件，含 chunk 内容与元数据）。本地环境已验证：flm-embed :8006（FastFlowLM）提供 OpenAI 兼容 `/v1/embeddings`（`gemma3:4b` 可用，实测 768 维）；PostgreSQL `excel_qa` 库承载全部落地数据（业务表 schema、`asset_*` 元数据表），已确认可建 pgvector 扩展（用户决策：向量表与业务数据同库，避免与 wenshu 业务系统库混杂）。关联关系元数据表（`asset_*`）由 `excel-smart-qa-materialize` 提供，本 change 仅消费、不创建。动机见 proposal.md - Why。

## Goals / Non-Goals

**Goals:**
- Chunk 向量化入 pgvector，元数据（数据集/主题/chunk id/文本）随行存储
- CLI 与 HTTP 两种检索入口复用同一检索核心，结果含相似度与回溯信息
- 幂等：同一数据集重复向量化不产生重复记录
- embedding 服务地址、模型、相似度阈值、向量维度可配置

**Non-Goals:**
- 不创建关联关系元数据表（属 `excel-smart-qa-materialize`；缺失时降级）
- 不做 Web 前端、权限体系、多租户
- 不做混合检索（关键词 + 向量）、重排（Rerank）
- 不管理 embedding 服务生命周期（视为外部可用服务）

## Decisions

**D1: 向量表结构（`asset_chunk_vectors`，pgvector 专用，自带关联快照）**
单表存储：`id BIGSERIAL PK`、`dataset_id TEXT`、`topic TEXT`、`chunk_id TEXT`、`content TEXT`、`embedding vector(N)`，并按用户决策**冗余关联快照列**：`tables JSONB`（关联的业务表名列表）、`files JSONB`（关联的 MinIO 对象路径列表）、`source_excel TEXT`（来源 Excel 文件名）。维度 N 由所用 embedding 模型决定（gemma3:4b 实测 768 维），建表时探测并固定。唯一约束 `(dataset_id, topic, chunk_id)` 支撑幂等。建表 SQL 由脚本执行 `CREATE EXTENSION IF NOT EXISTS vector` 后创建，`IF NOT EXISTS` 幂等。快照数据在向量化时从 `database_schema.json`（表名）与 `assets-index.json`/`minio-objects.json`（对象路径）就地取材写入，检索命中即可直接返回关联信息，无需二次查询。

**D2: embedding 对接（OpenAI 兼容，可配置）**
统一经 `http://localhost:8006/v1/embeddings`（OpenAI 兼容协议），参数 `--embed-url/--model/--dim`，默认 `gemma3:4b`。选 flm-embed 而非 llama-router：已验证 embeddings 接口可用、无需额外路由配置。文本以"主题 + chunk 内容"拼接后向量化，保留主题语义。

**D3: 向量化幂等策略（先删后插）**
`vectorize_chunks.py` 按数据集先 `DELETE WHERE dataset_id=?` 再批量插入，重复执行结果一致。批量插入使用 `psycopg.extras.execute_values` 一次事务提交；失败回滚并输出可读错误。

**D4: 检索核心共享（`vector_search_core.py`）**
查询流程：查询文本 → embedding → `SELECT ... ORDER BY embedding <=> %s LIMIT k`（余弦距离，pgvector `<=>`）→ 阈值过滤 → 组装回溯。CLI（`vector_search.py`）与 HTTP（`vector_search_server.py`）都调用该核心，行为一致、避免双实现漂移。

**D5: HTTP 服务选型（FastAPI）**
`vector_search_server.py` 用 FastAPI + uvicorn（`--host 0.0.0.0 --port <默认 8010>`），接口 `GET /search?q=...&k=...&threshold=...` 返回 JSON。选 FastAPI vs Flask：类型化请求校验（pydantic）、自带 `/docs` 便于联调、与"轻量但结构化"目标匹配。服务只读数据库，无状态，可随时重启。

**D6: 回溯降级策略（快照优先）**
命中后**优先读行内快照列**（`tables`/`files`/`source_excel`，D1 冗余存储），命中即可直接返回关联表名与 MinIO 路径，零额外查询。快照列为空（旧数据或向量化时资产文件缺失）时，回退 JOIN `asset_*` 元数据表（materialize change 提供）：`asset_tables`（表名）、`asset_files`（MinIO 对象路径）。元数据表不存在或该数据集无记录时，仅返回 Chunk 内容与主题，回溯字段置空并标记 `trace_available: false`，不中断检索。

## Risks / Trade-offs

- [向量维度与模型绑定，换模型需重建表] → 维度参数化，建表时校验；文档注明换模型需重跑向量化（幂等支持）
- [embedding 服务不可用导致全流程失败] → 脚本显式报错非零退出；检索前探测服务，输出清晰错误
- [pgvector 未在库中启用] → 建表 SQL 含 `CREATE EXTENSION IF NOT EXISTS vector`；失败时报错提示启用扩展
- [无向量索引导致大数据量检索慢] → 当前数据量小，先用顺序扫描；数据量大时任务中预留 HNSW 索引（`USING hnsw (embedding vector_cosine_ops)`）作为可选优化
- [HTTP 服务常驻进程管理] → 无状态只读，简单进程管理即可；文档说明启动/停止方式

## Migration Plan

- 部署：requirements.txt 增加 fastapi/uvicorn/psycopg 等依赖；新增 4 个脚本随 skill 分发；SKILL.md 增加"向量检索阶段"说明；setup-guide.md 更新实际用法
- 回滚：删除新增脚本与 SKILL.md 阶段说明；`asset_chunk_vectors` 表 drop 即无残留；materialize 侧元数据不受影响
- 依赖顺序：建议在 `excel-smart-qa-materialize` 归档后使用本 change 的检索回溯能力（无依赖阻塞，缺失时降级）

## Open Questions

- 无（检索端口、默认阈值、top-k 等运行时参数可配置，不改变 spec 与任务拆分）

```

## docs/openspec/changes/excel-smart-qa-vector-retrieval/tasks.md

- Source: docs/openspec/changes/excel-smart-qa-vector-retrieval/tasks.md
- Lines: 1-34
- SHA256: b24d4495d7655e2e8d1028e385a930201bf7fdd7cf38c22ed0353f647d0aa3ea

```md
## 1. 依赖与配置

- [ ] 1.1 requirements.txt 增加 psycopg、fastapi、uvicorn 依赖（embedding 调用复用现有 requests/urllib）
- [ ] 1.2 向量化/检索共享配置模块：embed-url（默认 http://localhost:8006）、model（默认 gemma3:4b）、维度、相似度阈值、top-k、PostgreSQL 连接参数解析（CLI 参数优先，支持环境变量回退）

## 2. 向量化导入（D1/D2/D3）

- [ ] 2.1 新增 scripts/vectorize_chunks.py：读取 data/knowledge-assets/<数据集名>/chunks/<topic>/chunk.json，调用 /v1/embeddings 向量化（主题+内容拼接）
- [ ] 2.2 实现向量表建表：CREATE EXTENSION IF NOT EXISTS vector + asset_chunk_vectors 表（id/dataset_id/topic/chunk_id/content/embedding + 关联快照列 tables JSONB/files JSONB/source_excel TEXT），维度探测后固定，IF NOT EXISTS 幂等
- [ ] 2.3 实现写入：按 dataset_id 先删后插，psycopg.extras.execute_values 批量插入，单事务，失败回滚
- [ ] 2.4 补充向量化测试：单数据集成功写入/表不存在自动建表/重复执行幂等/服务不可用非零退出

## 3. 检索核心（D4）

- [ ] 3.1 新增 scripts/vector_search_core.py：查询文本 → embedding → ORDER BY embedding <=> %s LIMIT k → 阈值过滤 → 组装结果（含相似度、数据集、主题、chunk 内容）
- [ ] 3.2 实现回溯组装：优先读行内快照列（tables/files/source_excel）；快照为空时回退 JOIN asset_* 元数据表输出表名/MinIO 对象路径；均缺失时置空并标记 trace_available: false
- [ ] 3.3 补充检索核心测试：中文查询命中/阈值过滤/无命中提示/回溯降级

## 4. CLI 检索入口

- [ ] 4.1 新增 scripts/vector_search.py：CLI 参数 --query/--dataset/--top-k/--threshold/--embed-url/--model，复用检索核心，输出命中列表
- [ ] 4.2 补充 CLI 测试：命中输出/服务或数据库不可用非零退出码与可读错误

## 5. HTTP 检索服务（D5）

- [ ] 5.1 新增 scripts/vector_search_server.py：FastAPI + uvicorn，GET /search?q=&k=&threshold= 返回结构化 JSON，复用检索核心
- [ ] 5.2 补充 HTTP 测试：服务启动后 /search 返回正确 JSON、关闭后端口释放（含 --host/--port 参数）

## 6. 文档与端到端验证

- [ ] 6.1 SKILL.md 增加"向量检索阶段"说明（前置条件：embedding 服务、pgvector、materialize 关联关系可选）
- [ ] 6.2 setup-guide.md 第 3 章更新为实际可用的向量化/检索说明（含端口、阈值、回溯、回滚方式）
- [ ] 6.3 端到端验证：pipeline_mileage chunks 向量化入 pgvector → CLI 与 HTTP 双入口检索中文问题 → 命中结果含回溯信息
- [ ] 6.4 运行既有测试套件确认无回归（SQLite 路径与流水线解析逻辑不受影响）

```

## docs/openspec/changes/excel-smart-qa-vector-retrieval/specs/vector-retrieval/spec.md

- Source: docs/openspec/changes/excel-smart-qa-vector-retrieval/specs/vector-retrieval/spec.md
- Lines: 1-66
- SHA256: b31638c2e4b554c9ee3d3b161fb592375effc0ec6585d1e249b71a702f339d10

```md
## Purpose

将 excel-smart-qa 生成的 Chunk 主题资产向量化并导入 pgvector，提供 CLI 与 HTTP 两种向量检索入口，命中结果可回溯到原始材料（数据表/MinIO 对象/原始文件），使知识资产可被直接检索使用。

## ADDED Requirements

### Requirement: Chunk 向量化导入

系统 MUST 读取 `data/knowledge-assets/<数据集名>/chunks/<topic>/chunk.json`，调用本地 embedding 服务将 Chunk 内容向量化，并写入 PostgreSQL pgvector 向量表；向量表 MUST 包含数据集、主题、Chunk id 与文本内容元数据。

#### Scenario: 单个数据集向量化成功

- **WHEN** 提供有效资产目录与可用的 embedding 服务（flm-embed :8006），且 pgvector 扩展可用
- **THEN** 全部 Chunk 写入向量表，每条记录含向量、文本内容与数据集/主题/chunk id 元数据，并输出写入统计

#### Scenario: 向量表不存在

- **WHEN** 目标向量表尚未创建
- **THEN** 自动创建 pgvector 向量表（含 `CREATE EXTENSION IF NOT EXISTS vector` 与向量列）后再写入

#### Scenario: 重复向量化同一数据集

- **WHEN** 同一数据集再次执行向量化
- **THEN** 不产生重复向量记录，表中数据与首次结果一致（幂等）

### Requirement: CLI 向量检索

系统 MUST 提供 CLI 检索入口：接收中文查询，调用 embedding 服务向量化后执行 pgvector 相似度检索，按相似度阈值过滤，输出命中 Chunk 及其数据集/主题信息。

#### Scenario: 中文查询命中相关 Chunk

- **WHEN** 运行 CLI 并传入与知识库内容相关的中文查询
- **THEN** 返回相似度超过阈值的 Chunk 列表，包含 Chunk 内容、数据集、主题与相似度分数

#### Scenario: 无命中或服务不可用

- **WHEN** 查询无相似结果，或 embedding 服务/数据库不可用
- **THEN** 输出可读提示并以非零退出码结束（服务不可用时）

### Requirement: HTTP 向量检索服务

系统 MUST 提供 HTTP 检索入口：启动轻量服务，暴露检索接口（如 `GET/POST /search`），复用与 CLI 相同的检索逻辑，返回结构化结果。

#### Scenario: 通过 HTTP 检索

- **WHEN** 服务运行中并向检索接口发送查询
- **THEN** 返回结构化 JSON 结果，包含命中 Chunk 列表及元数据

#### Scenario: 服务启动与关闭

- **WHEN** 启动或关闭服务进程
- **THEN** 启动后监听指定端口可响应请求，关闭后端口释放，无残留进程

### Requirement: 命中结果回溯

系统 MUST 在检索命中时提供回溯信息：结合关联关系元数据（数据集→表→文件→Chunk），输出命中 Chunk 对应的数据表名、MinIO 对象路径（如可用）与原始文件位置；关联关系元数据缺失时仅返回 Chunk 内容与主题信息。

#### Scenario: 有关联关系元数据时回溯

- **WHEN** 检索命中且该数据集的关联关系元数据已保存
- **THEN** 结果附带数据表名、MinIO 对象路径与原始文件位置

#### Scenario: 关联关系元数据缺失

- **WHEN** 检索命中但该数据集无关联关系元数据
- **THEN** 仍返回 Chunk 内容与主题信息，回溯字段置空并说明原因

```
