# Comet Design Handoff

- Change: excel-smart-qa-materialize
- Phase: design
- Mode: compact
- Context hash: d740319c5d325a2a0ead0106004ccaa143c44fe335cf5beef573e3d06d64ec31

Generated-by: comet-handoff.sh

OpenSpec remains the canonical capability spec. This handoff is a deterministic, source-traceable context pack, not an agent-authored summary.

## docs/openspec/changes/excel-smart-qa-materialize/proposal.md

- Source: docs/openspec/changes/excel-smart-qa-materialize/proposal.md
- Lines: 1-28
- SHA256: 95a0375829c7b14df3507ad6c406354796ef19cddb936385f6791af934c22afa

```md
## Why

excel-smart-qa Skill 目前只生产知识资产（说明书/Chunk/schema/索引/报告），流水线止步于本地文件，数据无法被业务系统直接使用。本地环境已就绪（PostgreSQL `wenshu` 库，pgvector/pg17；MinIO 对象存储），需要把资产真正落地：结构化数据按 `database_schema.json` 导入 PostgreSQL、资产文件上传 MinIO，并保存数据集→表→文件→Chunk 的关联关系，为后续向量检索回溯打好基础。

## What Changes

- 扩展 `scripts/load_to_db.py`：新增 PostgreSQL 引擎模式（默认仍为 SQLite，向后兼容），支持按 `database_schema.json` 建表、建索引、批量入库，回读校验行数
- 新增 `scripts/upload_assets.py`：将 `data/knowledge-assets/<数据集名>/` 资产文件上传至 MinIO bucket，输出对象路径映射
- 新增关联关系保存：数据集→表→文件→Chunk 的对应关系落库（PostgreSQL 元数据表），供检索回溯使用
- 更新 `SKILL.md` 阶段定义与 `docs/excel-smart-qa-setup-guide.md`：从"待适配"改为实际可用的落地能力
- `requirements.txt` 增加 PostgreSQL/MinIO 客户端依赖

## Capabilities

### New Capabilities

- `asset-materialization`: 数据资产落地能力——将生成的结构化数据按 schema 导入 PostgreSQL、资产文件上传 MinIO、保存数据集→表→文件→Chunk 关联关系，支持幂等重复执行

### Modified Capabilities

<!-- 无：不修改既有能力需求 -->

## Impact

- **代码**：`.opencode/skills/excel-smart-qa/scripts/load_to_db.py`（扩展 PostgreSQL 模式）、新增 `scripts/upload_assets.py` 与关联关系保存脚本；`SKILL.md`；`docs/excel-smart-qa-setup-guide.md`；`requirements.txt`
- **依赖**：新增 PostgreSQL 客户端（psycopg）与 MinIO 客户端（minio-py）依赖
- **兼容性**：SQLite 入库模式保留（默认），PostgreSQL 为新增可选引擎；不改变五阶段流水线解析逻辑
- **范围边界**：不涉及 Chunk 向量化、pgvector 向量表与检索（独立 change `excel-smart-qa-vector-retrieval`）

```

## docs/openspec/changes/excel-smart-qa-materialize/design.md

- Source: docs/openspec/changes/excel-smart-qa-materialize/design.md
- Lines: 1-52
- SHA256: 1313e883c13d4d458f130f5a84dd9d1f59775efa9a9ef7778c14ddb14f05b63b

```md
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

```

## docs/openspec/changes/excel-smart-qa-materialize/tasks.md

- Source: docs/openspec/changes/excel-smart-qa-materialize/tasks.md
- Lines: 1-35
- SHA256: 1906189a09fe43236d5213246ce5924b59bc6914f136f7c55d978db0cd922d00

```md
## 1. 依赖与配置

- [ ] 1.1 requirements.txt 增加 psycopg（PostgreSQL 客户端）与 minio-py（MinIO 客户端）依赖
- [ ] 1.2 新增落地脚本共享配置模块（scripts/common.py 扩展或新模块）：PostgreSQL/MinIO 连接参数解析（CLI 参数优先，支持环境变量回退）

## 2. PostgreSQL 入库（D1）

- [ ] 2.1 load_to_db.py 增加 `--engine sqlite|postgres` 参数（默认 sqlite，现有行为不变）
- [ ] 2.2 实现 postgres 分支：连接 wenshu 库，执行 database_schema.json 的 create_sql 与索引语句（DROP 目标表后重建，保证幂等）
- [ ] 2.3 实现 postgres 分支数据写入：按 columns[].源列 从 Excel 读取并批量 INSERT，回读行数比对
- [ ] 2.4 补充 postgres 分支测试：建表/入库/回读统计/重复执行幂等/连接失败非零退出

## 3. MinIO 上传（D2）

- [ ] 3.1 新增 scripts/upload_assets.py：参数 --dataset/--bucket/--endpoint/--access-key/--secret-key，遍历 data/knowledge-assets/<数据集名>/（含 chunks/）上传
- [ ] 3.2 输出 s3://<bucket>/<数据集名>/<相对路径> 映射写入资产目录 minio-objects.json
- [ ] 3.3 补充上传测试：目录全量上传成功/已存在对象覆盖/连接失败非零退出

## 4. 关联关系保存（D3）

- [ ] 4.1 新增 scripts/save_relationships.py：在 wenshu 库创建 asset_datasets/asset_tables/asset_files/asset_chunks 元数据表（asset_ 前缀隔离）
- [ ] 4.2 实现关系写入：从 database_schema.json、入库统计输出、assets-index.json/minio-objects.json 汇总，按 dataset_id 先删后插保证幂等
- [ ] 4.3 补充关系保存测试：完整关联索引生成/重复执行无重复记录

## 5. 落地入口与文档（D4）

- [ ] 5.1 新增 scripts/materialize.py：串行执行 入库→上传→关联关系保存，任一失败非零退出，支持 --only <load|upload|relations> 部分重跑
- [ ] 5.2 SKILL.md 增加"落地阶段"说明（PostgreSQL/MinIO 对接用法与前置条件）
- [ ] 5.3 setup-guide.md 第 3 章更新为实际可用的落地能力说明（含凭据来源、幂等语义、回滚方式）
- [ ] 5.4 端到端验证：pipeline_mileage 资产跑通 入库→上传→关联关系，回读一致、对象可访问、元数据完整

## 6. 验证

- [ ] 6.1 运行既有测试套件确认无回归（SQLite 路径与流水线解析逻辑不受影响）
- [ ] 6.2 新增测试全部通过（入库/上传/关系/幂等/失败路径）

```

## docs/openspec/changes/excel-smart-qa-materialize/specs/asset-materialization/spec.md

- Source: docs/openspec/changes/excel-smart-qa-materialize/specs/asset-materialization/spec.md
- Lines: 1-66
- SHA256: cd1efe0dfb4b71cdde35165d57543e19add4d4e4f43136b31e61e212ed9ac87c

```md
## Purpose

将 excel-smart-qa 生成的知识资产落地到本地环境：结构化数据按 database_schema.json 导入 PostgreSQL、资产文件上传 MinIO，并保存数据集→表→文件→Chunk 的关联关系，供后续检索回溯使用。

## ADDED Requirements

### Requirement: PostgreSQL 结构化数据入库

系统 MUST 按 `database_schema.json` 中的建表语句与索引语句在目标 PostgreSQL 库中创建表与索引，并按 `columns[].源列` 映射从 Excel 读取数据写入对应表；入库完成后 MUST 回读行数并与写入行数比对，输出入库统计。

#### Scenario: 单数据集成功入库

- **WHEN** 提供有效的 database_schema.json 与对应 Excel 文件，且 PostgreSQL 连接可用
- **THEN** 目标库中创建 schema 定义的表与索引，写入全部数据行，回读行数与写入行数一致，并输出表名、写入行数、回读行数等统计

#### Scenario: 目标表已存在时重复执行

- **WHEN** 同一数据集再次执行入库
- **THEN** 不产生重复数据，表内数据与首次入库结果一致（幂等）

#### Scenario: 目标库与数据集 schema 不存在

- **WHEN** 目标 PostgreSQL 库或数据集 schema 尚不存在
- **THEN** 自动创建目标库与数据集 schema（幂等，重复执行不报错），随后正常建表入库

#### Scenario: 不同数据集同名表隔离

- **WHEN** 两个不同数据集包含同名表
- **THEN** 各自落在独立数据集 schema 下互不影响，均可正常入库并回读行数一致

#### Scenario: 连接或 schema 无效

- **WHEN** PostgreSQL 连接失败或 database_schema.json 缺少必需字段
- **THEN** 命令以非零退出码结束，不部分写入数据，并输出可读错误信息

### Requirement: MinIO 资产文件上传

系统 MUST 将 `data/knowledge-assets/<数据集名>/` 目录下的资产文件（说明书、索引、报告、Chunk 等）上传至指定 MinIO bucket，并输出文件名→对象路径（`s3://bucket/<数据集名>/<文件>`）的映射。

#### Scenario: 资产目录全部上传成功

- **WHEN** 资产目录存在且 MinIO 连接可用
- **THEN** 目录下全部文件上传至 bucket，输出每个文件的对象路径映射

#### Scenario: 已存在同名对象

- **WHEN** bucket 中已存在同名对象
- **THEN** 覆盖旧对象或按配置跳过，最终对象可访问，映射输出不产生歧义

### Requirement: 材料关联关系保存

系统 MUST 将数据集→表→文件→Chunk 的对应关系写入 PostgreSQL 元数据表，作为后续向量检索回溯的依据；关联关系 MUST 覆盖数据集基本信息、库表、资产文件与 Chunk 主题的对应关系。

#### Scenario: 入库与上传后生成完整关联索引

- **WHEN** 数据集完成 PostgreSQL 入库与 MinIO 上传
- **THEN** 元数据表记录数据集、其库表、其资产文件对象路径及其 Chunk 主题的对应关系

### Requirement: 幂等重复执行

材料落地全流程（入库、上传、关联关系保存）MUST 支持对同一数据集重复执行而不产生重复记录；重复执行结果与首次执行一致。

#### Scenario: 全流程重复执行

- **WHEN** 同一数据集第二次执行落地全流程
- **THEN** 库表数据、MinIO 对象与关联关系与首次执行结果一致，无重复记录

```
