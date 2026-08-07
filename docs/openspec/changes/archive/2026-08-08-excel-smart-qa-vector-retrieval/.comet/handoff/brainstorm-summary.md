# Brainstorm Summary

- Change: excel-smart-qa-vector-retrieval
- Date: 2026-08-08

## 确认的技术方案

- 向量表 `public.asset_chunk_vectors`（excel_qa 库，pgvector 扩展）：每行 = `embedding vector(768)` + `content` + 关联快照列 `tables JSONB`（业务表名）+ `files JSONB`（MinIO 对象路径）+ `source_excel TEXT`。唯一约束 `(dataset_id, topic, chunk_id)` 支撑幂等。
- 向量化 `vectorize_chunks.py`：读 `chunks/<topic>/chunk.json` → 主题+内容拼接 → OpenAI 兼容 `/v1/embeddings`（flm-embed :8006, gemma3:4b, 768 维实测）→ 快照数据从 `database_schema.json`/`minio-objects.json`/`assets-index.json` 就地取材 → 按 dataset_id 先删后插单事务。
- 检索核心 `vector_search_core.py`：查询文本 → embedding → `<=>` 余弦距离 → 阈值过滤 → 快照优先返回关联信息（零二次查询）；快照为空回退 JOIN `asset_*` 元数据表；均缺失时 `trace_available: false` 不中断检索。
- 双入口：CLI `vector_search.py` + FastAPI `vector_search_server.py`（GET /search, 默认 :8010），复用同一检索核心。
- 建表 SQL 含 `CREATE EXTENSION IF NOT EXISTS vector`，`IF NOT EXISTS` 幂等。

## 关键取舍与风险

- 快照冗余 vs 实时 JOIN：换取检索一次全返回（用户决策）；风险=数据重处理后再向量化前快照可能过期 → 先删后插 + 重跑对齐。
- 向量维度绑定模型：换模型需重跑向量化（幂等支持）。
- 无 HNSW 索引：当前数据量小顺序扫描足够，大数据量预留优化（`USING hnsw (embedding vector_cosine_ops)`）。
- embedding 服务不可用 → 脚本显式报错非零退出，不吞异常。

## 测试策略

- 22 个单测（向量化/检索核心/CLI/HTTP，全 mock，不依赖真实 PG/embedding）。
- 161 全量回归通过；真实端到端已验证（5 chunk 入库、CLI/HTTP 中文检索命中含关联快照、幂等重跑行数不变）。

## Spec Patch

- 无（delta spec 无需回写；design.md 已按用户方案更新 D1/D4/D6）。
