# Comet Design Handoff

- Change: rag-qa-pipeline
- Phase: design
- Mode: compact
- Context hash: 916a947b5c47da65f16c16dc98765fa0d1b2f2118998148014ab7f6da629d402

Generated-by: comet-handoff.sh

OpenSpec remains the canonical capability spec. This handoff is a deterministic, source-traceable context pack, not an agent-authored summary.

## docs/openspec/changes/rag-qa-pipeline/proposal.md

- Source: docs/openspec/changes/rag-qa-pipeline/proposal.md
- Lines: 1-25
- SHA256: 7d8ab3ce1ce0d57d75481583b1f28b0de9ba7859b6c50dfdbb7aa6fb528c514c

```md
## Why

excel-smart-qa-search 目前只有纯向量检索（embedding → pgvector top-k），用户拿到的是 chunk 片段而非最终答案。需要一个完整的问答流水线：用户用自然语言提问，系统经「改写 → 检索 → 重排 → SQL 生成 → 数据库查询 → 回答整理」返回可直接使用的业务答案。

## What Changes

- 新增 RAG 问答流水线 `rag_qa.py`：query 改写（LLM）→ embedding → pgvector 检索 top-5 → rerank 取 top-1 → LLM + database-spec.md 生成 SQL → PostgreSQL 执行 → LLM 整理自然语言回答
- 扩展 `vector_search_server.py`：新增 `/ask` 问答端点（与现有 `/search` 并存）
- 新增 rerank 客户端封装：调用 llama-router :8081 的 OpenAI 兼容 rerank 服务（模型 bge-reranker-v2-m3-q8_0）
- 配置扩展：config.json 增加 `llm`（chat 服务）与 `rerank`（重排服务）段
- CLI 入口：`python -m scripts.rag_qa --query "..." --dataset <数据集名>`

## Capabilities

### New Capabilities
- `rag-qa-answer`: 端到端自然语言问答：改写、检索、重排、SQL 生成、查询执行、回答整理

### Modified Capabilities

## Impact

- 代码：excel-smart-qa-search/scripts/（新增 rag_qa.py、rerank_client.py；修改 vector_search_server.py、db_utils.py、config.example.json）
- 依赖：llama-router :8081（rerank，bge-reranker-v2-m3-q8_0）与 llama.cpp :8000（LLM 生成），均已部署可用
- 数据：复用已入库 pgvector（asset_chunk_vectors）与知识资产 database-spec.md，无 schema 变更
- 测试：新增 rag_qa 单元测试（mock LLM/rerank/DB）

```

## docs/openspec/changes/rag-qa-pipeline/design.md

- Source: docs/openspec/changes/rag-qa-pipeline/design.md
- Lines: 1-30
- SHA256: 288d22f6290036983e94369115593490a3f2302d97d4a3c60da43cc1facb9f1f

```md
## Context

excel-smart-qa-search 已有纯向量检索（vector_search_core.search：embedding → pgvector top-k + 阈值过滤），资产侧有 database-spec.md 说明书与 15 个 chunks（每 chunk 带 `关联说明书` 元数据）。LLM 文本生成可用 llama.cpp :8000（OpenAI 兼容 /v1/chat/completions，Qwen3.6-27B）；rerank 可用 llama-router :8081 的专用 rerank 模型 bge-reranker-v2-m3-q8_0（preset `reranking = 1`，已实测返回相关性排序）。embedding 用 FastFlowLM :8006（服务端忽略 model 名，已实测）。

## Goals / Non-Goals

**Goals:**
- 端到端问答：改写 → 检索 → 重排 → SQL → 查询 → 回答
- 可降级：rerank/改写任一环节不可用不中断整体
- 复用现有 vector_search_core 检索逻辑与资产结构

**Non-Goals:**
- 不做通用 Text-to-SQL 引擎、不做多轮对话、不改入库流程
- 不引入新数据库 schema

## Decisions

1. **单文件流水线 `rag_qa.py`**：串起全部环节，各环节独立函数、可 mock 可单测；CLI 入口 `--query/--dataset`
2. **LLM 客户端复用 OpenAI 兼容协议**：llama.cpp :8000 `/v1/chat/completions`；config.json 新增 `llm` 段（url/model/temperature）；三个 LLM 用途（改写/SQL/整理）用不同 system prompt 模板
3. **rerank 客户端 `rerank_client.py`**：调用 llama-router :8081 `POST /rerank`（OpenAI 兼容，模型 `bge-reranker-v2-m3-q8_0`）；config.json 新增 `rerank` 段（url=http://localhost:8081、model=bge-reranker-v2-m3-q8_0）；请求失败自动降级为向量 top-1 并标记 `rerank_used: false`
4. **SQL 执行隔离**：LLM 返回的 SQL 需校验（仅允许 SELECT；黑名单禁 DROP/INSERT/UPDATE/DELETE/ALTER/TRUNCATE）后在 excel_qa 库执行，超时与错误捕获
5. **HTTP 端点 `/ask`**：扩展 vector_search_server（保留 `/search`），入参 query/dataset，返回 answer + 支撑信息（sql/result/topic/similarity/降级标记）
6. **说明书定位**：命中 chunk 的 `关联说明书` 字段（database-spec.md）→ 从资产目录读取该文件注入 SQL 生成 prompt

## Risks / Trade-offs

- rerank 依赖 llama-router :8081 的 bge-reranker-v2-m3-q8_0（已启用），服务不可用时自动降级向量 top-1
- LLM 生成的 SQL 可能非法/慢查询——SELECT-only 校验 + 超时限制 + 错误回退
- 大说明书注入 token 成本——说明书约 5KB，可控；必要时按命中表裁剪
- 同义词/方言问题（如「销售额」歧义）——靠改写环节与说明书用户说法映射缓解

```

## docs/openspec/changes/rag-qa-pipeline/tasks.md

- Source: docs/openspec/changes/rag-qa-pipeline/tasks.md
- Lines: 1-25
- SHA256: 319aab569a80b1bdb038ae52da26cbdbc3657408e8c9c8a5e353713dbb4e750b

```md
## 1. 基础设施与配置

- [ ] 1.1 config.example.json 增加 llm（url=http://localhost:8000/model=temperature）与 rerank（url=http://localhost:8081/model=bge-reranker-v2-m3-q8_0/top_k）段；db_utils.py 增加 llm_params/rerank_params 读取
- [ ] 1.2 rerank_client.py：OpenAI 兼容 /rerank 调用（query + documents → scores 排序），失败抛可捕获异常

## 2. 流水线核心 rag_qa.py

- [ ] 2.1 rewrite_query：LLM 改写（system prompt 保留业务语义），失败回退原始 query 并标记
- [ ] 2.2 retrieve_top5：复用 vector_search_core.search（top_k=5）
- [ ] 2.3 rerank_top1：rerank 可用时取 top-1，否则降级向量 top-1（标记 rerank_used）
- [ ] 2.4 locate_spec：按命中 chunk 的关联说明书从资产目录读 database-spec.md
- [ ] 2.5 generate_sql：LLM + 说明书生成 SQL；SELECT-only 校验（禁 DML/DDL）
- [ ] 2.6 execute_query：在 excel_qa 库执行（超时+错误捕获），失败返回可理解错误
- [ ] 2.7 summarize_answer：LLM 整理自然语言回答，附带支撑信息（topic/来源Excel/SQL/结果）
- [ ] 2.8 rag_qa 主函数串联 + CLI 入口（--query/--dataset）

## 3. HTTP 端点

- [ ] 3.1 vector_search_server.py 新增 /ask 端点（query/dataset → 问答结果 JSON）

## 4. 测试

- [ ] 4.1 test_rag_qa.py：改写失败回退、rerank 降级、无命中提示、SQL 黑名单拒绝、执行错误回退（mock LLM/rerank/DB）
- [ ] 4.2 test_rerank_client.py：正常排序、服务错误抛异常
- [ ] 4.3 既有测试回归（test_vector_search* 全绿）

```

## docs/openspec/changes/rag-qa-pipeline/specs/rag-qa-answer/spec.md

- Source: docs/openspec/changes/rag-qa-pipeline/specs/rag-qa-answer/spec.md
- Lines: 1-81
- SHA256: 965fddf6c346463c2d3172eaa666f7b29393e7d073af593f31b24535c893c073

[TRUNCATED]

```md
## Purpose

端到端自然语言问答：用户用自然语言提问，系统经改写、检索、重排、SQL 生成与查询执行，返回带数据的业务回答。

## ADDED Requirements

### Requirement: 问答入口

用户提供自然语言问题与可选数据集限定，系统返回自然语言回答及支撑数据。

#### Scenario: 核心成功路径
- **WHEN** 用户提问「哪个地区销售额最高」并指定数据集
- **THEN** 系统返回包含具体地区、金额与对应 SQL 的自然语言回答

#### Scenario: 未指定数据集
- **WHEN** 用户仅提问不指定数据集
- **THEN** 系统检索全部数据集，并按命中 chunk 的关联说明书定位对应数据集的数据库说明书用于 SQL 生成

#### Scenario: 异步问答接口
- **WHEN** 用户经 HTTP 接口提交问答请求
- **THEN** 系统立即返回 task_id，随后可通过轮询接口获取阶段状态与最终结果

### Requirement: 查询改写

用户原始问题经 LLM 改写为更适合检索与 SQL 生成的规范化表述。

#### Scenario: 口语化问题改写
- **WHEN** 用户输入口语化问题（如「咱家哪块卖得最好」）
- **THEN** 改写结果保留原意且包含业务术语（如「哪个产品类别销售额最高」）

#### Scenario: 改写服务不可用
- **WHEN** LLM 改写服务请求失败
- **THEN** 系统使用原始问题继续流水线，并标记改写失败（不中断）

### Requirement: 检索与重排

系统先向量检索 top-5，再经 rerank 排序取最相关 1 条。

#### Scenario: rerank 可用
- **WHEN** rerank 服务可用
- **THEN** 系统将 top-5 候选提交 rerank，返回相似度最高的 1 条

#### Scenario: rerank 不可用
- **WHEN** rerank 服务不可用或返回错误
- **THEN** 系统降级使用向量检索 top-1，并标记降级（不中断）

#### Scenario: 无相关命中
- **WHEN** 全部候选相似度低于阈值
- **THEN** 系统明确告知用户无法回答该问题，不生成 SQL

### Requirement: SQL 生成与执行

系统将用户问题、改写问题与命中的 database-spec.md 说明书交给 LLM 生成 SQL，并在 PostgreSQL 执行。

#### Scenario: SQL 生成并成功执行
- **WHEN** LLM 基于说明书生成合法 SQL 且查询成功
- **THEN** 系统执行查询并取得结果集

#### Scenario: SQL 生成失败或执行报错
- **WHEN** LLM 未生成 SQL 或查询抛错
- **THEN** 系统向用户返回可理解的错误信息，并附命中说明书内容（不静默失败）

### Requirement: 回答整理

系统将查询结果经 LLM 整理为自然语言回答。

#### Scenario: 结果整理
- **WHEN** 查询返回结果集
- **THEN** 系统将结果整理为简洁的中文回答，数字与查询结果一致

### Requirement: 可追溯性

回答附带支撑信息：命中 chunk、说明书来源、SQL 与查询结果。

#### Scenario: 附带支撑
- **WHEN** 系统返回回答
- **THEN** 回答附带命中的 chunk topic、来源 Excel 与执行 SQL

#### Scenario: 阶段进度可查
- **WHEN** 问答任务执行中（经异步接口查询）

```

Full source: docs/openspec/changes/rag-qa-pipeline/specs/rag-qa-answer/spec.md
