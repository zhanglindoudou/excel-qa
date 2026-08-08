---
name: excel-smart-qa-search
description: 对 excel-smart-qa 入库的 Chunk 知识资产执行向量检索与问答（pgvector CLI/HTTP）。触发词：向量检索、问数检索、Excel 问答、知识库检索、chunk 检索。
---

# Excel 智能问数检索（excel-smart-qa-search）

对 `excel-smart-qa` 已入库的 Chunk 知识资产（pgvector `asset_chunk_vectors` 表）执行**向量检索**与**问答**。产物语言：中文。

## 输入输出

- 输入：用户问题（自然语言查询）
- 输出：命中 Chunk 列表（含相似度、关联业务表名、MinIO 对象路径、来源 Excel）或基于命中的问答回答

## 运行环境（必读）

- Python 3.10+；依赖见 `requirements.txt`（`psycopg`、`fastapi`、`uvicorn`、`pytest`）
- PostgreSQL（目标库 `excel_qa`，需已启用 pgvector 扩展；由 `excel-smart-qa` 的 `vectorize_chunks` 负责建表与写入）
- embedding 服务（默认 `http://localhost:8006`，OpenAI 兼容 `/v1/embeddings`）
- 连接凭据：CLI 参数优先，环境变量回退，`config.json` 兜底（复制 `config.example.json` 为 `config.json` 后按需修改）

## 检索入口

```bash
# 1. CLI 检索（命中直接带回关联表名与 MinIO 路径，无需二次查询）
python -m scripts.vector_search --query "全国管道总里程是多少" --dataset <数据集名>

# 2. HTTP 检索服务（FastAPI，默认 :8010，GET /search?q=...&k=5&threshold=0.6）
python -m scripts.vector_search_server --port 8010
```

- 前置条件：embedding 服务可用（**POST** 探测：`curl -X POST http://localhost:8006/v1/embeddings -H 'Content-Type: application/json' -d '{"model":"bge-m3","input":"测试"}'`，注意 GET 返回 404 属正常）、`excel_qa` 库已有向量数据（先跑 `excel-smart-qa` 的 `vectorize_chunks`）。
- 回溯策略：快照优先（行内 tables/files/source_excel 非空直接使用），为空时自动回退 JOIN `asset_*` 元数据表，均缺失时 `trace_available: false` 不中断检索。
- 常用参数：`--top-k`（默认 5）、`--threshold`（相似度阈值，默认 0.6）、`--embed-url`、`--model`。

## 使用说明

1. **触发**：会话中提及「向量检索 / 问数检索 / Excel 问答 / 知识库检索」等触发词时应用本 Skill。
2. **数据来源**：检索的数据由 `excel-smart-qa` Skill 生成入库（解析 → 资产渲染 → materialize → vectorize_chunks）。
3. **质量回归**：`python -m pytest tests/` 覆盖检索核心/CLI/HTTP；`tests/test_quality_regression.py` 可对样例资产验证 Chunk 命中率（需先跑端到端流水线生成样例资产，并按数据集更新 QUERIES/SQL_CASES）。
4. **范围边界**：本 Skill 只做检索与问答；解析入库在 `excel-smart-qa`；Text-to-SQL 为后续工作。
