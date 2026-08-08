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
