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
