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
