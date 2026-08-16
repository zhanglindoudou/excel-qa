# Excel 智能问数系统

基于 LLM 的 Excel 数据智能查数平台：上传 Excel 自动完成入库（schema 分析、数据入库、向量化），随后用自然语言提问，系统自动生成 SQL 查询并返回数据（**单次查询，无多轮对话**）。

## 核心功能

- **Excel 一键入库**：上传 Excel → LLM 分析表结构 → 建 PostgreSQL schema/表 → 数据入库 → 生成数据库说明书与检索 Chunk → 向量化写入 pgvector
- **智能查数**：自然语言 → 改写 → 混合检索（向量 + 关键词 + RRF 融合）→ rerank → LLM 生成 SQL（含安全校验）→ 执行 → 业务化总结
- **多数据集查询**：问题涉及多个数据集时自动拆分查询并汇总回答
- **人工问答知识**：回答满意时可把「问题 + SQL」存入向量库（`answer_sql`），相似问题检索命中后作为参考注入 SQL 生成
- **数据来源透明**：查数结果展示数据集、表名（可点开看数据）、数据库说明书
- **历史管理**：历史问题列表（查看/删除/新建），会话为一次性、无上下文记忆

## 技术架构

```
┌─────────────┐    ┌──────────────┐    ┌───────────────────────┐
│  qa-frontend │──▶│  qa-backend   │──▶│ qa-opencode (可选兜底) │
│  Vue3 + Nginx│    │  FastAPI      │    └───────────────────────┘
└─────────────┘    └──────┬───────┘
                          │
        ┌─────────────────┼──────────────────┐
        ▼                 ▼                  ▼
   PostgreSQL(pgvector)  MinIO(资产)       Redis(任务/SSE)
   · 数据集 schema/表    · 说明书/chunk     · 问答与入库任务
   · asset_chunk_vectors · assets 副本
   · asset_* 元数据表
        │
        ▼
   外部服务：LLM(DeepSeek) · Embedding(向量化) · Rerank(重排序)
```

### 数据流

**入库管线**（`opencode/skills/excel-smart-qa`，opencode 执行）：

```
Excel → parse_excel → LLM 分析(结构/字段/Chunk/说明书) → render_assets
      → load_to_db(PG schema+数据) → vectorize_chunks(pgvector) → upload_assets(MinIO)
```

**问答管线**（`docker/backend`，FastAPI）：

```
问题 → 改写(query+实体词) → 混合检索(向量+关键词) → 实体闸门 → rerank top-1
    → 定位说明书 → LLM 生成 SQL(校验: 只读/黑名单/表存在/语义) → 执行
    → 证据闸门(空结果判断是否重试) → LLM 总结 → SSE 推送
```

## 目录结构

```
docker/                     # 服务端与前端
  backend/                  # FastAPI 服务（问答/入库调度/数据查看 API）
  frontend/                 # Vue3 前端（问答页/入库页）
  docker-compose.yml        # 服务编排（部署参考，见「部署注意」）
  build.sh                  # 镜像构建
.opencode/skills/
  excel-smart-qa/           # 数据入库管线 skill（解析/分析/渲染/入库/向量化）
  excel-smart-qa-search/    # 检索问答 skill（改写/检索/rerank/SQL 生成/总结）
docs/superpowers/           # 设计与实施文档（specs/plans）
data/knowledge-assets/      # 资产目录（说明书/chunk/schema，MinIO 有副本）
```

## 部署

### 前置服务

- PostgreSQL（pgvector 扩展）/ MinIO / Redis
- LLM API（OpenAI 兼容）、Embedding 服务、Rerank 服务

### 构建与启动

```bash
cd docker && bash build.sh      # 构建 qa-backend/qa-frontend/qa-opencode 镜像
docker compose up -d           # 启动（端口/环境变量见 docker-compose.yml）
```

> ⚠️ **部署注意**
> 1. 镜像名须与部署 compose 一致（仓库默认 `qa-*`，生产可能用 `docker-qa-*` 前缀，按实际环境 tag）
> 2. **老库迁移**：`asset_chunk_vectors` 表若建于本项目改动之前（无 `answer_sql`/`raw` 列），上线前需先跑一次 `vectorize_chunks`（任意数据集）或手动执行幂等迁移：
>    ```sql
>    ALTER TABLE public.asset_chunk_vectors ADD COLUMN IF NOT EXISTS answer_sql TEXT;
>    ALTER TABLE public.asset_chunk_vectors ADD COLUMN IF NOT EXISTS raw JSONB;
>    ```
> 3. 问答/入库服务在 compose 内网互通，前端由外层 Nginx 反代

### 环境变量（backend）

| 变量 | 说明 | 默认 |
|---|---|---|
| `PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE` | PostgreSQL | `localhost:5432` |
| `REDIS_URL` | 任务存储与 SSE | `redis://localhost:6379/1` |
| `MINIO_ENDPOINT/ACCESS_KEY/SECRET_KEY/BUCKET` | 资产对象存储 | — |
| `LLM_URL/LLM_MODEL/LLM_API_KEY` | LLM（OpenAI 兼容） | — |
| `EMBED_URL/EMBED_MODEL/EMBED_DIM` | 向量化服务 | — |
| `RERANK_URL/RERANK_MODEL` | 重排序服务 | — |
| `SKILL_SEARCH/SKILL_OLD` | 检索/入库 skill 路径 | `/skills/...` |
| `LOG_LEVEL` | `debug`/`info`/`error` | `info` |
| `MAX_QUERY_ROWS` | SQL 结果最大行数 | `500` |

## 测试

三套独立测试套件（本机运行约定）：

```bash
# 1. 入库 skill（无需外部服务，mock 全部依赖）
cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/ -v

# 2. 检索问答 skill
cd .opencode/skills/excel-smart-qa-search && python3 -m pytest tests/ -v

# 3. backend（需隔离 venv + 测试 Redis db15）
cd docker/backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
SKILL_SEARCH=/abs/path/.opencode/skills/excel-smart-qa-search \
SKILL_OLD=/abs/path/.opencode/skills/excel-smart-qa \
REDIS_URL=redis://localhost:6379/15 \
  .venv/bin/python -m pytest tests/ -v

# 4. 前端
cd docker/frontend && npx vitest run
```

> 已知环境依赖失败（非代码问题）：backend 的 `test_ingest_delete_api`/`test_stats_api` 需真实 PG；search skill 的部分 `locate_spec`/`quality_regression` 需 MinIO/embedding 服务。

## 日志排障

`LOG_LEVEL=debug` 下可观测完整问答链路：

- `候选[N] ... answer_sql=True` — 检索命中人工知识 chunk
- `命中人工知识 chunk（answer_sql 参考已注入 SQL 生成）` — info 级，人工 chunk 命中标识
- `SQL 生成 prompt:` — 完整生成提示词（含说明书与参考 SQL）
- `执行 SQL:` / `查询返回 rows=N` — 执行明细

## 技术文档

完整技术文档套件见 [`docs/tech/`](docs/tech/README.md)：总体架构与数据流、REST API 参考、后端内部机制（任务存储/SSE/队列/清扫）、入库管线详解（校验错误码全集/修正循环/三级兜底）、问答管线详解（检索/SQL 校验/证据闸门/降级矩阵）、数据模型（PG/Redis/MinIO/磁盘布局）、前端架构、部署运维与日志排障、测试体系。

## 开发流程

- 设计与实施文档见 `docs/superpowers/`（specs 设计 → plans 实施计划 → 任务执行）
- 数据入库/检索逻辑改动优先在 skill 内完成并跑对应测试；backend 只做编排
- 提交规范：`feat:`/`fix:`/`docs:` + 中文说明

## 已知限制

- 对话为一次性，无上下文记忆（设计如此）
- 检索依赖 embedding/rerank 服务质量，低区分度模型可调低向量阈值（`retrieve_top5`）
- 人工问答知识随所属数据集删除而级联删除
