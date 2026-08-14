# 总体架构与数据流

## 1. 系统定位

「Excel 智能问数系统」是一个基于 LLM 的 Excel 数据问答平台，核心能力：

- **Excel 一键入库**：上传 `.xlsx/.xls` → 程序化结构解析 → LLM 业务建模（分析1）→ 逻辑校验与修正 → LLM 深度建模（分析2，说明书/schema/Chunk）→ 一致性校验与修正 → PostgreSQL 建表入库 → 向量化写 pgvector → 资产上传 MinIO
- **自然语言问答**：提问 → LLM 改写（含实体词提取）→ 混合检索（向量 + 关键词 + RRF 融合）→ 实体词闸门 → rerank → 定位数据库说明书 → LLM 生成 SQL（多层安全校验）→ 执行 → 证据闸门（空结果判断是否值得重试）→ LLM 业务化总结 → SSE 推送
- **人工问答知识沉淀**：回答满意时可将「问题 + SQL」保存为向量库 chunk（`answer_sql`），相似问题检索命中后注入 SQL 生成作为参考
- **数据来源透明**：问答结果展示数据集、表名（可点开看数据）、数据库说明书

## 2. 组件总览

```
┌──────────────┐  HTTP   ┌───────────────────┐  子进程   ┌──────────────────────────┐
│  qa-frontend │────────▶│    qa-backend     │─────────▶ │ .opencode/skills/         │
│  Vue3 + Nginx│  /api   │    FastAPI        │ python -m │  excel-smart-qa (入库)     │
│  (SPA, hash) │◀─────── │    (编排 + 调度)   │ scripts.  │  excel-smart-qa-search     │
└──────────────┘  SSE    └────────┬──────────┘ xxx       │  (问答)                   │
                                  │                      └──────────┬───────────────┘
        ┌─────────────────────────┼───────────────────────┬──────────┘
        ▼                         ▼                       ▼
  PostgreSQL(pgvector)      MinIO(知识资产)          Redis(任务/队列/SSE)
  · 数据集 schema(uuid)/表   · {uuid}/说明书/chunk   · {kind}:{task_id} 任务记录
  · asset_chunk_vectors      · {uuid}/schema.json    · task_index:{id} 索引
  · asset_* 元数据表          · {uuid}/minio-objects  · {kind}:queue FIFO
        │                                              · channel qa:tasks 广播
        ▼
   外部 AI 服务（容器外或内网）：
   · LLM（OpenAI 兼容，默认 DeepSeek，支持 thinking 关闭）
   · Embedding（默认 llama_embed:8006，Qwen3-Embedding-0.6B）
   · Rerank（默认 llama-router:8081，bge-reranker-v2-m3）
   · OpenCode serve（可选兜底诊断，qa-opencode:4096）
```

### 关键设计决策

| 决策 | 说明 |
|---|---|
| **后端不直接实现 AI 逻辑，而是编排 skill 脚本** | `docker/backend/app/ingest_service.py` / `ask_service.py` 以 `python3 -m scripts.<模块>` 子进程或 import 方式驱动 `.opencode/skills/` 下的两个 skill 包。skill 包自带完整测试，逻辑改动优先在 skill 内完成，backend 只做任务编排、状态镜像与 API 暴露 |
| **LLM 客户端 monkeypatch 注入** | skill 的 `db_utils.call_chat` 不支持 API key 认证（Bearer），`ask_service.patch_skill_llm()` 在首次问答时运行时替换为带认证的 `app.llm_client.chat`（惰性、幂等，不改 skill 文件） |
| **数据集双字段标识** | `dataset_id`（uuid，程序标识：PG schema 名、MinIO 前缀、目录名、chunk 归属）与 `dataset`（中文展示名）一一对应，由系统维护，注入所有 LLM prompt 禁止 LLM 自行推断 |
| **任务即记录** | 入库/问答统一走 Redis 任务记录 + SSE 推送；任务在 daemon 线程执行，重启后由清扫机制标记失败恢复可删除 |
| **防编造的无数据规则** | 查询 0 行或 SQL 执行失败时**不调用 LLM 总结**，直接返回「未找到相关数据」，杜绝幻觉数字 |
| **多级容错金字塔** | 程序化修复 → LLM 修正循环（≤3 轮）→ 程序化兜底（chunk 纯净性清洗等）→ OpenCode 深度诊断，逐级兜底 |

## 3. 入库管线（数据流一）

**编排**：`docker/backend/app/ingest_service.py::run_ingest`（async，由 `ingest_queue.IngestWorker` 串行队列驱动）

```
Excel 上传
   │  POST /api/ingest（校验 dataset 名/扩展名/路径字符）
   ▼
[1] parsing       scripts.parse_excel：openpyxl/xlrd 客观结构解析
   │              → work/{uuid}/结构描述.json（sheet/列/字段画像/表头检测）
   ▼
[2] analyzing1    LLM 生成业务分析（jsonschema 约束）
   │              → work/{uuid}/analysis1.json（业务理解/表头确认/字段语义/候选逻辑模型/数据处理方案）
   │              + 程序化容错 _repair_analysis1（截断 JSON 修复/参数补全/字段拆分）
   ▼
[3] validating1   scripts.validate_logical 逻辑校验 + 修正循环（≤FIX_MAX_ROUNDS 轮）
   │              错误码：UNKNOWN_COLUMN / PK_NOT_UNIQUE / NO_BASIS_INFERENCE …（见 ingest-pipeline.md §4.1）
   ▼
[4] analyzing2    LLM 四步串行：structure → fields → schema → chunks
   │              每步独立校验（validate_analysis2_parts）通过后才进入下一步
   │              → merge_analysis2 合并 → render_assets 渲染资产
   ▼
[5] validating2   scripts.validate_assets 一致性校验 + 修正循环
   │              错误码：SPEC_FIELD_UNKNOWN / CHUNK_SCHEMA_DETAIL / STAT_UNIT_MISSING …（见 §4.2）
   ▼
[6] materializing scripts.materialize = load_to_db(PG 建表+数据) + upload_assets(MinIO) + save_relationships(元数据)
   ▼
[7] vectorizing   scripts.vectorize_chunks：embedding → asset_chunk_vectors（pgvector）
   ▼
   done → 清理临时文件（成功删 excel，失败保留供重试）
```

阶段状态同步：每阶段开始时 `store.update(task_id, stage=...)`，前端经 SSE `/api/ingest/{task_id}/events` 或全局广播 `GET /api/ingest/events` 实时感知。

## 4. 问答管线（数据流二）

**编排**：`docker/backend/app/ask_service.py::run_ask`（daemon 线程，由 API 直接启动）+ `_mirror_loop` 把 skill 内存任务状态镜像到 Redis

```
POST /api/ask {query, dataset?}
   │
   ▼
[1] rewriting      LLM 改写查询（JSON：query + entities 业务专有实体词）
   │               失败降级：使用原始 query
   ▼
[2] retrieving     混合召回 top-5：
   │               路1 向量：embedding → pgvector 余弦距离（threshold≈0.45，top-10）
   │               路2 关键词：PG ILIKE 命中数排序（top-10）
   │               RRF(k=60) 融合，以 (dataset_id, topic) 去重
   │               + 实体词闸门：跨数据集候选剔除与实体零共现者（宁松勿误删）
   ▼
[3] reranking      rerank 服务重排序取 top-1（失败降级向量 top-1）
   ▼
[4] locate_spec    按命中 chunk 的 dataset_id 定位 database-spec.md（MinIO 优先，本地回退）
   ▼
[5] generating_sql LLM + 说明书 + 表清单 + 可选 answer_sql 参考 生成 SQL（temperature=0）
   │               · validate_select_sql：只读/黑名单/无注释/无多语句/防注入
   │               · validate_sql_semantics：禁 CROSS JOIN + 引号闭合
   │               · validate_sql_tables：FROM/JOIN 表必须存在于可用表清单
   │               校验失败 → 带原因重生成一次（仍失败保留警告继续）
   ▼
[6] executing_sql  执行（statement_timeout=30s，max_rows 默认 500）
   │               · 失败 → 注入 PG 错误 LLM 修复重试一次（regenerate_sql_with_error）
   │               · 0 行 → 证据闸门 gate_empty_result：
   │                  提取 WHERE 文本列真实取值，与问题做 n-gram 实体重叠判断，
   │                  有证据 → regenerate_sql_with_values 重试；无证据 → 诚实返回「未找到」
   ▼
[7] summarizing    LLM 业务化总结（结果窗口 50 行 + 程序维度汇总注入，禁自行计算）
   │               失败降级：结构化 JSON 兜底
   ▼
   done → artifacts{answer, sql, columns, rows, source_excel, topic, dataset_id, tables}
```

### 直连路径（指定 dataset）

前端下拉指定数据集时跳过 RAG 检索与 rerank（省时 + 杜绝跨数据集串扰）：
- 改写保留（提取实体词供 SQL 过滤 + 同义词扩写）
- best 从 `asset_datasets` 元数据构造，表清单从 `database_schema.json` 读取（表名校验不减弱）
- 直接定位该数据集说明书生成 SQL

### 多数据集路径（未指定 dataset）

1. `detect_datasets(candidates)` 提取候选涉及的数据集
2. 仅当数据集 >1 **且** 问题含并列信号（`和/与/及/以及/各是多少/分别` 或多问号）才触发多 schema 查询
3. 每个 schema 独立：定位说明书 → 过滤表清单 → 生成 SQL → 执行 → 证据闸门重试
4. `summarize_multi` 汇总，prompt 强制「跨数据源隔离」（禁止引用非对应数据源的数据）

## 5. 外部服务依赖

| 服务 | 默认地址 | 用途 | 不可用时的行为 |
|---|---|---|---|
| PostgreSQL（pgvector） | `wenshu-postgres:5432` | 数据落库、向量检索、元数据 | 问答执行失败→重试→返回未找到；统计页降级为空 |
| Redis | `redis://wenshu-redis:6379/1` | 任务记录/队列/SSE 广播 | worker 循环异常 1s 重试；无法创建任务 |
| MinIO | `wenshu-minio:9000` | 说明书/chunk/schema 资产 | 检索说明书回退本地 `data/{uuid}/`；数据删除部分失败保留任务记录 |
| LLM（OpenAI 兼容） | `https://api.deepseek.com` | 改写/SQL/总结/建模 | 各阶段按降级矩阵回退（原文/SQL 失败报错/结构化 JSON） |
| Embedding | `http://llama_embed:8006` | 向量化 | 入库 vectorizing 失败→任务失败 |
| Rerank | `http://llama-router:8081` | 重排序 | 降级向量 top-1 |
| OpenCode serve | `http://qa-opencode:4096` | 修正循环耗尽后的深度诊断 | 未配置时直接抛异常（修正超限） |

## 6. 代码目录导览

```
docker/
  backend/app/
    main.py             FastAPI 入口：路由注册、CORS、startup 清扫/队列启动
    config.py           Settings（pydantic，环境变量 > config.json > 默认值）
    task_store.py       Redis 任务存储（CRUD/清扫/队列原语/心跳）
    ingest_queue.py     入库串行队列（daemon worker + 独立心跳线程）
    ingest_service.py   入库流水线编排（7 阶段 + 修正循环 + 三级兜底）
    ask_service.py      问答编排（含 skill LLM monkeypatch、知识保存）
    llm_client.py       带认证/Bearer 的 OpenAI 兼容 chat 客户端（含重试）
    sse.py              SSE 轮询生成器（任务级）
    logging_config.py   统一日志（LOG_LEVEL → stdout）
    routers/            ask / datasets / ingest / qa / stats
  frontend/src/
    views/              AskPage / IngestPage / StatsPage
    components/         IngestProgress（阶段进度条）/ MarkdownText（md 渲染）
    composables/        useDatasets / useIngestUpload / useResizable / useTaskListLive
    api.js              axios + EventSource 封装
    stages.js           阶段定义与状态机（入库/问答共用）
    tableRows.js        查询结果行转换（数组→对象）
    markdown.js         markdown-it 渲染（禁 HTML，XSS 安全）
  docker-compose.yml    部署编排（qa-backend/frontend/opencode）
.opencode/skills/
  excel-smart-qa/        入库管线 skill（parse/validate/merge/render/load/vectorize/upload）
  excel-smart-qa-search/ 问答 skill（rag_pipeline / vector_search / rerank_client / rag_qa）
docs/
  tech/                  本文档套件
  superpowers/           历史设计与实施文档（specs/plans/reports）
  openspec/specs/        OpenSpec 规范（8 个 spec）
```

## 7. 设计约束与不可变约定

1. **skill 目录不改**：backend 对 skill 的定制一律通过参数、环境变量、monkeypatch，不改 skill 文件
2. **uuid 不做 normalize**：`dataset_id` 直接作为 PG schema 名/MinIO 前缀（数字开头 uuid 若 normalize 加 `ds_` 前缀会导致删除/检索对不上）
3. **SQL 只读**：`validate_select_sql` 是硬闸门，任何写语句直接拒绝
4. **无数据不编造**：0 行/执行失败不调 LLM 总结；总结 prompt 禁止自行计算
5. **任务记录是唯一事实源**：前端展示、历史列表、级联删除全部基于 Redis 任务记录（TTL 7 天）
6. **删除即级联**：删除入库任务 = DROP schema + 清 asset_* 元数据 + 删 MinIO 前缀 + 删目录 + 删任务记录；问答删除无级联（不产生 PG/MinIO 资产）
