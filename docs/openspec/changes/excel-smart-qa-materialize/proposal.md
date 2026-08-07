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
