## Context

现有 `scripts/load_to_db.py` 仅支持 SQLite 单表入库（`--db <output.db>`）；`render_assets.py` 将资产渲染到仓库根 `data/knowledge-assets/<数据集名>/`；`assets-index.json` 记录文件清单。本地环境已就绪：PostgreSQL `wenshu` 库（pgvector/pg17，:5432，wenshu/wenshu123）、MinIO（:9000，minioadmin/minioadmin123）。数据库 schema 由 `database_schema.json` 描述（create_sql/索引语句/columns 源列映射），为 PostgreSQL 兼容语法。动机见 proposal.md - Why。

## Goals / Non-Goals

**Goals:**
- 复用 `database_schema.json` 作为单一 schema 来源，不重复定义表结构
- 保持现有 SQLite 路径完全兼容（默认不变），PostgreSQL 作为新增可选引擎
- 落地全流程幂等：同一数据集重复执行结果一致
- 关联关系（数据集→表→文件→Chunk）落 PostgreSQL 元数据表，为检索回溯提供依据

**Non-Goals:**
- 不做向量化/向量表/pgvector 检索（独立 change `excel-smart-qa-vector-retrieval`）
- 不改动五阶段流水线解析逻辑与既有资产渲染输出
- 不做多数据集批量调度、并发控制
- 不做凭据管理平台（连接信息经 CLI 参数/环境变量传入）

## Decisions

**D1: 入库引擎抽象为 `--engine sqlite|postgres`**
`load_to_db.py` 增加 `--engine` 参数（默认 `sqlite`）。SQLite 分支保持现有行为；Postgres 分支使用 psycopg 连接，执行 `database_schema.json` 的 create_sql/索引语句，按源列映射批量插入。选 psycopg（vs SQLAlchemy）：项目零 ORM 依赖、脚本直接复用现有 SQL 字符串，避免引入重型依赖。建表前先 DROP 目标表（或 TRUNCATE）再重建，保证幂等与 schema 演进一致。

**D2: 新增 `scripts/upload_assets.py`（MinIO 上传）**
参数：`--dataset <数据集名>`、`--bucket`、`--endpoint/--access-key/--secret-key`。遍历 `data/knowledge-assets/<数据集名>/`（含 chunks/ 子目录），用 minio-py 上传，输出 `s3://<bucket>/<数据集名>/<相对路径>` 映射到 JSON 文件（写入资产目录 `minio-objects.json`）。已存在对象覆盖上传（与 assets 重新生成场景一致）。

**D3: 关联关系元数据表（PostgreSQL 专用）**
新增 `scripts/save_relationships.py`（或并入 materialize 入口）：在 `wenshu` 库建元数据表：
- `asset_datasets(dataset_id PK, dataset_name, source_file, created_at)` — 数据集
- `asset_tables(dataset_id FK, table_name, row_count)` — 库表（来自 database_schema.json + 入库统计）
- `asset_files(dataset_id FK, rel_path, object_key, file_type)` — 资产文件与 MinIO 对象
- `asset_chunks(dataset_id FK, topic, chunk_file, chunk_count)` — Chunk 主题（来自 assets-index.json）
采用"按 dataset_id 先删后插"保证幂等。三处数据来源：database_schema.json、入库统计输出、assets-index.json/minio-objects.json。

**D4: 落地入口 `scripts/materialize.py`（可选，串起全流程）**
按顺序执行：入库 → 上传 → 关联关系保存，任一失败即非零退出，已完成的子步骤可单独重跑（各脚本独立幂等）。提供 `--only <load|upload|relations>` 以便部分重跑。

## Risks / Trade-offs

- [database_schema.json 的 create_sql 含 SQLite 特定语法] → 现行为标准 SQL；如遇不兼容语法，Postgres 分支对 create_sql 做最小适配（如 `INTEGER PRIMARY KEY` 语义核对），并在校验报告中标记
- [wenshu 库为业务库，误建表风险] → 元数据表使用 `asset_` 前缀隔离；连接参数显式传入，不做默认库名猜测
- [DROP 表重建丢失手工追加数据] → 幂等策略明确为"以资产为准全量重建"，属预期行为；文档注明
- [MinIO 上传覆盖已有对象] → 幂等要求下覆盖是正确行为；minio-objects.json 记录每次上传结果

## Migration Plan

- 部署：新增依赖（psycopg、minio-py）写入 requirements.txt；新增脚本随 skill 分发；SKILL.md 增加"落地阶段"说明；setup-guide.md 更新为实际用法
- 回滚：删除新增脚本与 SKILL.md 阶段说明即可；PostgreSQL 侧数据由 `asset_` 元数据表与目标表构成，drop 后无残留；SQLite 路径完全不受影响

## Open Questions

- 无（连接凭据、bucket 名称等运行时参数留待实现时由 CLI/环境变量提供，不改变 spec 与任务拆分）
