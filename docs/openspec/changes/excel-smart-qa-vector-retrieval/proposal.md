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
