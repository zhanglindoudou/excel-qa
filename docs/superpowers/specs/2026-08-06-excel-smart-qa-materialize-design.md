---
comet_change: excel-smart-qa-materialize
role: technical-design
canonical_spec: openspec
archived-with: 2026-08-08-excel-smart-qa-materialize
status: final
---

# excel-smart-qa 数据资产落地（materialize）技术设计

## 1. 背景与目标

`excel-smart-qa` Skill 目前只生产知识资产（说明书/Chunk/schema/索引/报告），流水线止步于本地文件。本设计将资产真正落地到本地环境：结构化数据按 `database_schema.json` 导入 **独立库 excel_qa** 的 **每数据集独立 schema（抽屉式组织）**，资产文件上传 MinIO，并保存数据集→表→文件→Chunk 关联关系，为后续向量检索回溯（独立 change `excel-smart-qa-vector-retrieval`）打基础。

本设计深化 open 阶段 design.md 的 D1-D4 决策，补充用户确认的落地组织方案（独立库 + 抽屉式 schema）。

## 2. 现状与约束

- 现状代码：`scripts/load_to_db.py`（仅 SQLite 单表入库 `--db <output.db>`）、`scripts/render_assets.py`（渲染到 `data/knowledge-assets/<数据集名>/`）、`assets-index.json`（文件清单）
- 环境：`wenshu-postgres`（pgvector/pg17，:5432，POSTGRES_DB=wenshu）、`wenshu-minio`（:9000，minioadmin/minioadmin123）
- `database_schema.json` 是单一 schema 来源：create_sql/索引语句/columns[].源列 映射，PostgreSQL 兼容语法
- **硬约束**：SQLite 路径完全兼容（默认不变）；不动五阶段流水线解析逻辑与既有资产渲染输出；连接凭据经 CLI 参数/环境变量传入，不做凭据管理平台

## 3. 设计方案

### 3.1 独立库自动创建（excel_qa）

**决策**：新建独立数据库 `excel_qa`，不写入 wenshu 业务库（用户确认）。

**实现**（`scripts/db_utils.py` 或 load_to_db.py 内部函数）：
- 连接 `postgres` 维护库（DB 名可配置，默认 `postgres`），查询 `pg_database` 判断 `excel_qa` 是否存在
- 不存在则 `CREATE DATABASE excel_qa`（psycopg 需在 autocommit 模式下执行，DDL 不能在事务中）
- 存在则跳过——**幂等**
- 库名/维护库名均可通过 CLI 参数或环境变量覆盖

**边界**：创建库失败（权限不足/连接失败）→ 非零退出 + 可读错误；不自动修改 wenshu 库任何对象。

### 3.2 抽屉式组织：每数据集一个 schema

**决策**（用户确认）：`CREATE SCHEMA IF NOT EXISTS <dataset_id>`，表在各 schema 下不加前缀；元数据表 asset_* 放公共 schema；`DROP SCHEMA <dataset_id> CASCADE` 一键清理。

**实现**：
- `dataset_id` 由数据集名规范化生成：小写、非字母数字字符转 `_`、截断到 PostgreSQL 标识符长度（63 字节），非法开头字符前缀 `ds_`；规范化函数纯函数可单测
- 建表前先 `CREATE SCHEMA IF NOT EXISTS <dataset_id>`（幂等）
- 执行 `database_schema.json` 的 create_sql 时，将裸表名限定为 `<schema>.<table>`：create_sql 按 `CREATE TABLE IF NOT EXISTS <schema>.<table>` 重写（解析首行表名，或由渲染侧提供 schema 参数）；索引语句同理 `ON <schema>.<table>`
- 清理命令：`DROP SCHEMA <dataset_id> CASCADE`（仅显式调用，文档注明级联删除风险）

**防撞名**：不同 Excel 生成同名表天然隔离于不同 schema——无需表名前缀，schema 即命名空间。

### 3.3 多表入库与幂等

**决策**：重构 load 逻辑循环 `schema["tables"]` 数组，每表独立 建表→插入→回读统计；`DROP TABLE IF EXISTS` → `CREATE` → 重新插入（资产为准全量重建）。

**实现**（load_to_db.py `--engine postgres` 分支）：
- 参数：`--engine sqlite|postgres`（默认 sqlite，现有行为不变）、`--dataset <数据集名>`、`--db`（SQLite 路径）或 `--database/--host/--port/--user/--password`（Postgres，支持环境变量回退）
- 每表流程：
  1. `DROP TABLE IF EXISTS <schema>.<table>` → `CREATE TABLE IF NOT EXISTS <schema>.<table>`（重写后的 create_sql）
  2. 执行索引语句（建表后）
  3. 按 `columns[].源列` 从 Excel 读取 → `INSERT` 批量写入（psycopg `executemany`/`execute_values`）
  4. `SELECT COUNT(*)` 回读比对写入行数
- 输出多表汇总统计（表名/写入行数/回读行数）
- 任一表失败 → 整体非零退出，已成功表数据保留（与"以资产为准全量重建"语义一致，重跑即修复）

**SQLite 兼容**：sqlite 分支保持现有行为，不做 schema 组织（SQLite 无 schema 概念）。

### 3.4 MinIO 上传（upload_assets.py）

**决策**：bucket 自动创建（默认 `excel-assets` 可配）；覆盖上传；输出映射写入资产目录 `minio-objects.json`。

**实现**：
- 参数：`--dataset <数据集名>`、`--bucket`（默认 `excel-assets`）、`--endpoint/--access-key/--secret-key`（支持环境变量 `MINIO_*` 回退）
- `bucket_exists` → 不存在则 `make_bucket`（幂等）
- 递归遍历 `data/knowledge-assets/<数据集名>/`（含 chunks/ 子目录），`fput_object` 上传，对象键 `s3://<bucket>/<数据集名>/<相对路径>`
- 覆盖语义：已存在同名对象直接覆盖（与 assets 重新生成场景一致）
- 输出映射 JSON 写入资产目录 `minio-objects.json`（供 save_relationships.py 消费）

### 3.5 关联关系元数据表（公共 schema）

**决策**：四张元数据表放 `excel_qa` 库公共 schema（public），按 dataset_id 先删后插事务化（D3 确认 + 库改为 excel_qa）。

**实现**（`scripts/save_relationships.py`）：
- 建表（CREATE TABLE IF NOT EXISTS，含 dataset_id 主键/外键）：
  - `asset_datasets(dataset_id PK, dataset_name, source_file, created_at)`
  - `asset_tables(dataset_id FK, table_name, row_count)`
  - `asset_files(dataset_id FK, rel_path, object_key, file_type)`
  - `asset_chunks(dataset_id FK, topic, chunk_file, chunk_count)`
- 数据来源：database_schema.json（表定义）+ 入库统计输出（行数）+ assets-index.json（Chunk 主题）+ minio-objects.json（对象路径）
- 幂等：单事务内 `DELETE FROM <表> WHERE dataset_id = ?` → 重新 INSERT

### 3.6 落地入口 materialize.py

**决策**：串行执行 入库→上传→关联关系，任一失败非零退出；`--only <load|upload|relations>` 部分重跑（D4 确认 + 库改 excel_qa）。

**实现**：三个子步骤各自独立幂等，materialize.py 仅编排；参数透传（--dataset、连接凭据、--only）。

### 3.7 资产标注：不加（用户授权专业判断）

**决策**：渲染层（render_assets.py）**不修改**——database-spec.md / database_schema.json 不硬编码目标库/schema 名。理由：目标库与 schema 名是部署时参数，由 materialize.py CLI 传入；渲染层保持"只产资产、不绑定部署环境"边界；组织方式说明归 `setup-guide.md` 文档。schema 名合法性校验在落地时执行（3.2 规范化函数）。

## 4. 关键风险与取舍

| 风险 | 应对 |
|---|---|
| 上万表（2-3 万）备份变慢 | 抽屉式组织缓解；远期可归档老 schema；不在本 change 范围 |
| dataset_id 冲突/非法字符 | 规范化函数 + 长度截断 + 前缀兜底（3.2） |
| DROP SCHEMA CASCADE 级联风险 | 仅显式清理命令使用，文档注明 |
| create_sql 含 SQLite 特定语法 | 现为标准 SQL；Postgres 分支对 create_sql 做最小适配（如 INTEGER PRIMARY KEY 语义核对）并报告标记 |
| DROP 表重建丢失手工数据 | 幂等策略明确为"以资产为准全量重建"，setup-guide 注明 |
| MinIO 覆盖已有对象 | 幂等要求下覆盖是正确行为；minio-objects.json 记录每次结果 |
| 渲染输出变化 | 不加（3.7）——保持渲染层纯净，零回归风险 |

## 5. 测试策略

- **单元测试**（mock 连接）：
  - dataset_id 规范化（非法字符/大小写/超长）
  - create_sql 重写为 schema 限定（表名/索引语句）
  - 参数解析与环境变量回退
  - 错误路径：连接失败/缺字段 → 非零退出
- **本地集成测试**（环境已就绪）：
  - 真实连接 wenshu-postgres + MinIO：建库→建 schema→入库→上传→关联关系→幂等重跑（pipeline_mileage 资产）
  - 验证：回读行数一致、对象可访问（HEAD 存在）、元数据无重复
- **回归**：既有 SQLite 测试套件与流水线解析逻辑不受影响；渲染测试不变（3.7 零改动）

## 6. Spec Patch（回写 delta spec）

`specs/asset-materialization/spec.md` 增补两个验收场景：

1. **Requirement: PostgreSQL 结构化数据入库** 下新增场景「目标库与数据集 schema 不存在」：
   - WHEN 目标 PostgreSQL 库（excel_qa）或数据集 schema 尚不存在
   - THEN 自动创建目标库与数据集 schema（幂等），随后正常建表入库
2. **Requirement: PostgreSQL 结构化数据入库** 下新增场景「不同数据集同名表隔离」：
   - WHEN 两个不同数据集包含同名表
   - THEN 各自落在独立数据集 schema 下，互不影响，均可正常入库与回读

（在现有场景「目标表已存在时重复执行」之后插入。）

## 7. 迁移与回滚

- 部署：requirements.txt 增加 psycopg、minio-py；新增/扩展脚本随 skill 分发；SKILL.md 增加"落地阶段"说明；setup-guide.md 更新为实际用法（含独立库 excel_qa、抽屉式 schema、幂等语义、回滚方式）
- 回滚：删除新增脚本与 SKILL.md 阶段说明；PostgreSQL 侧数据由 excel_qa 库构成，`DROP DATABASE excel_qa` 或按数据集 `DROP SCHEMA <dataset_id> CASCADE` 清理；SQLite 路径完全不受影响
