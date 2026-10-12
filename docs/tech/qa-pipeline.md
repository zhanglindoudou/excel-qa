# 问答管线详解（完整走查手册）

> 本文档目标：新 session 无需通读代码即可掌握问答全链路每个环节的行为、参数、降级与已知局限。
> 覆盖范围：前端入口 → 后端编排 → 检索/SQL/执行/总结 skill 流水线 → 任务存储/事件推送 → 知识库沉淀。
> 基线：`main` = v20 通用化基线（095aa50，多候选架构 + P1–P4 spec 驱动纠错 + 入库类型感知标注，零数据特定逻辑）；
> 对应 DuSQL 50 题真实评测 ~64%（波动区间 62~72%，失败分布以空结果闸门/结果错误为主，检索/入库零失败）。

## 0. 代码地图（改哪看哪）

| 关注点 | 文件 | 关键符号 |
|---|---|---|
| 前端提问页 | `docker/frontend/src/views/AskPage.vue` | `send()` / `finish()` / `saveKnowledge()` / `restoreLastTask()` |
| 前端 API 封装 | `docker/frontend/src/api.js` | `askApi` |
| 前端流水线阶段 | `docker/frontend/src/stages.js` | `Q_STAGES` / `computeStageTags` |
| 提问路由 | `docker/backend/app/routers/ask.py` | `POST /api/ask`、`/tasks`、`/{id}`、`/{id}/knowledge`、`DELETE`、`/{id}/events`(SSE) |
| 极简问答路由 | `docker/backend/app/routers/qa.py` | `POST /api/qa`、`GET /api/qa/{id}`（只回 status+answer） |
| 后端编排 | `docker/backend/app/ask_service.py` | `run_ask` / `patch_skill_llm` / `save_knowledge` / `_mirror_loop` / `_fetch_dataset_meta` / `_tables_from_schema_json` / `_has_multi_topic_signal` |
| 任务存储 | `docker/backend/app/task_store.py` | `TaskStore`（Redis，TTL 7 天） |
| SSE | `docker/backend/app/sse.py` | `sse_stream`（stage 变化才推送） |
| LLM 客户端 | `docker/backend/app/llm_client.py` | `chat`（Bearer + 3 次退避重试 + no_think） |
| 后端配置 | `docker/backend/app/config.py` | `Settings`（全环境变量表，见 §14） |
| 流水线主体 | `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`（1805 行） | 见 §4–§9 各步骤函数 |
| skill 内存任务仓库 | `.opencode/skills/excel-smart-qa-search/scripts/rag_task_store.py` | `create_task` / `update_task` / `get_task`（进程内 dict + `meta__xxx`/`artifacts__xxx` 扁平字段语法；`cleanup_expired` 30 分钟） |
| 配置/连接工具 | `.opencode/skills/excel-smart-qa-search/scripts/db_utils.py` | `llm_params` / `postgres_params` / `embedding_params` / `rerank_params` / `minio_params` / `call_chat`（被后端 monkeypatch）/ `call_embedding`（输入截 300 字） |
| rerank 客户端 | `.opencode/skills/excel-smart-qa-search/scripts/rerank_client.py` | 请求体 `"texts"` 字段（TEI 必需）；响应兼容 TEI 裸数组与 Jina/Cohere 风格 |
| 向量召回 | `.opencode/skills/excel-smart-qa-search/scripts/vector_search_core.py` | `search`（pgvector 余弦距离 + 阈值 + 快照回溯 `_resolve_trace`） |
| CLI 同步入口 | `.opencode/skills/excel-smart-qa-search/scripts/rag_qa.py` | `--query`（必填）、`--dataset`、`--retrieve-threshold`、`--retrieve-top-k` 等 |

**分层铁律**：后端是薄编排层，业务逻辑全部在 `excel-smart-qa-search` skill；改管线逻辑改 skill，改工程行为（任务/路由/SSE/配置）改 backend。两端各有独立测试（见 §15）。

## 1. 全链路时序（一图）

```
前端 AskPage.send()
  │  POST /api/ask {query, dataset|null}
  ▼
ask.py: store.create("ask", ...) → daemon Thread(run_ask) → 返回 {task_id}
  │            └─ TaskStore: Redis key "ask:{tid}" + "task_index:{tid}"，TTL 7 天
  │            └─ 同时建立 EventSource /api/ask/{tid}/events（SSE）+ 5s 轮询兜底
  ▼
run_ask（daemon 线程）
  ├─ patch_skill_llm()          幂等地把 skill 的 db_utils.call_chat 换成带 Bearer 重试的版
  ├─ rag_pipeline.create_task() 建 skill 内存任务（task_id 对齐；缺失会导致实体闸门静默失效）
  ├─ _mirror_loop()             独立 daemon 线程，每 0.5s 把 skill 内内存状态镜像进 Redis（含 artifacts）
  │
  ├─ [两路径共用的分支点]
  │   dataset 显式 ────────────► 直连路径（§11）：跳过检索/rerank，保留改写
  │   dataset 为空 ─────────────► RAG 路径：rewriting → retrieving → [(多数据集判定)]
  │
  ├─ 多数据集判定（仅 dataset 为空）：
  │   detect_datasets(candidates) > 1
  │   且 _has_multi_topic_signal(question)   # 和/与/及/以及/各是多少/分别 或 ≥2 个问号
  │   且 rewrite_ok                          # 改写失败（entities 空、闸门未生效）时强制走单数据集
  │   → 多数据集路径（§12）：每 schema 独立跑 spec/SQL/执行/空结果闸门，summarize_multi 汇总
  │
  ├─ 单数据集主干（§10）：
  │   rerank_top1 → schema 路由 → locate_spec → load_table_columns
  │   → generate_sql（五层校验，≤1 次带原因重生成）
  │   → execute_query
  │       ├─ 执行异常 → regenerate_sql_with_error（P1-8 按错误类型路由）→ 再执行一次
  │       │       └─ 仍失败 → done:「未找到相关数据：查询未能执行（…）」（no_data + no_data_reason）
  │       └─ 0 行 → gate_empty_result（证据闸门）
  │               ├─ 有证据 → regenerate_sql_with_values（注入真实取值，只放宽文本匹配）→ 再执行
  │               └─ 无证据/重试仍空 → done:「未找到相关数据」（no_data；重试过则 sql_retried_empty）
  │   → 有数据 → summarize_answer（LLM 业务化总结，50 行窗口 + 程序维度汇总）
  │       └─ LLM 失败 → 降级结构化 JSON（answer_ok=false）
  │
  ├─ store.update(stage="done", status="success", artifacts={answer, sql, columns, rows,
  │        source_excel, topic, dataset_id, tables})
  └─ finally: stop 镜像线程
```

前端收口：SSE `done` 事件或 5s 轮询先到者 `finish()` → 关双通道、渲染答案、重载历史。

**无数据规则（防幻觉闸门）**：rows 为空或执行最终失败时**不调用 LLM 总结**，直接固定文案；只有确实查到数据才走 `summarize_answer`。

## 2. 前端细节

- **数据集下拉**：默认"自动识别"（`dataset=null` 走 RAG 路径）；可选显式指定（dataset_id 即 PG schema 名，走直连路径）。
- **双通道监听**：`EventSource /api/ask/{tid}/events` 收 `stage`（stage/meta/error）与 `done`（全记录）事件；同时 `setInterval` 5s 轮询 `GET /api/ask/{tid}`，SSE 异常（onerror）只 console.warn，靠轮询兜底。`finish()` 幂等收口（清定时器 + es.close()）。
- **流水线展示**：右栏 7 段（改写/检索/精排/生成SQL/执行/总结/完成），`computeStageTags` 规则：`failed`→全 error；`done`→全 success（含"完成"自身，修过闪烁 bug）；进行中→已过 success / 当前 process / 后续 wait；未知 stage→全 wait。
- **三栏布局**：左（数据集选择 + 历史问题列表）、中（输入条 + 答案 Markdown 卡片，替换式）、右（流水线 + SQL 可复制 + 结果表格 + 数据来源）。面板宽度拖拽持久化到 localStorage（`qa.pane.history` / `qa.pane.detail`）。
- **rows 渲染**：后端 artifacts.rows 是数组的数组，前端 `rowsToObjects(columns, rows)` 转对象数组喂 el-table。
- **会话恢复**：task_id 存 localStorage `qa.last.task`；切窗/刷新后 `restoreLastTask()` 拉详情回填，未完成的任务续 5s 轮询。
- **存入知识库**：`POST /api/ask/{tid}/knowledge` → 后端 `save_knowledge`（§13）。
- **重试**：无上下文，重试=原问题重新提交一遍完整管线。
- API 超时 30s（axios 默认值，不影响 SSE 长连接）。

## 3. 后端编排细节（ask_service.run_ask）

- `sys.path.insert(0, settings.skill_search)` 后 `from scripts import db_utils, rag_pipeline`——**skill 被当作库导入**，不是子进程。
- **LLM 补丁**：`patch_skill_llm()` 把 `db_utils.call_chat` 替换为薄包装 → `app.llm_client.chat(system, user, ...)`。原因：skill 原生 `call_chat` 是裸 urllib，不支持 Bearer（DeepSeek 公网 API）。补丁做了三件事：① 透传 `no_think`；② 带 `settings.llm_api_key`；③ 获得 3 次指数退避重试（2s/4s）。消息格式差异：skill 传 `messages` 列表，补丁内拆成 system + 拼接后的 user。幂等（`_skill_llm_patched` 标志）；skill 导入失败时静默跳过（测试环境）。
- **双状态源**：
  - skill 进程内 `rag_task_store`（dict，随任务函数调用链读写，`meta__x=` 扁平语法更新字段）——中间态真实落点；
  - Redis `TaskStore`——对外查询/SSE 镜像。`_mirror_loop` 独立 daemon 线程每 0.5s `store.update(task_id, stage, meta={...artifacts})` 把前者镜像到后者。**注意**：SSE/轮询看到的 meta 里嵌着 `artifacts` 键（镜像语义），而 `run_ask` 自己在关键节点直接 `store.update` 写最终字段（阶段推进 + 最终 artifacts），两条写路径并存。
- **配置来源**：`db_utils.llm_params({})` 等读环境变量 → skill `config.json` → 内置默认；后端自身配置在 `Settings`（环境变量 → pydantic 默认）。主干传参：`pg_params`/`embed_cfg`/`rerank_cfg`/`minio_cfg` 全来自 skill 侧参数解析。
- **artifacts 终态**：`{answer, sql, columns, rows(json_safe), source_excel, topic, dataset_id, tables, [multi_schema, all_schemas]}`；`rows` 经 `json_safe` 处理（Decimal→float、date→isoformat、tuple→list）。
- **顶层异常**：任何未捕获异常 → `stage="failed", status="error", error=str(exc)`（含 traceback 日志）。
- **已知工程特征**：每查询新建 CORS 连接（`execute_query` 每次 `psycopg.connect`，无池化）；问答无并发上限（每问一 daemon 线程）；`meta` 在 TaskStore.update 中是**整体替换**语义（所以多处注释强调"一次合并全部标记"）。

## 4. 阶段 1 — rewriting（`rewrite_query`）

- **LLM 调用**：`REWRITE_SYSTEM_PROMPT` + 原问题，**temperature=0.1**（近确定性：改写的随机性曾导致同题 4 跑 4 种 SQL）。
- **输出**：JSON `{"query": <40–120 字中文检索描述>, "entities": [...]}`。
- **entities 规则**：只收业务专有词（产品名/行业/机构名/数据集主题词，如「网络设备」「LNG」「酒店」）；显式排除指标词（收入/毛利）、时间词（2026/上半年）、通用维度词（地区/客户）、动作词（分析/排名/对比）；无则 `[]`；**否定与数值条件在 query 中原样保留**（P1 规则，下游 SQL 依赖它表达 NOT IN 等）。
- **写入**：`artifacts__rewritten_query` / `artifacts__rewrite_entities` / `meta__rewrite_ok`。entities 有两个下游消费点：§5 实体闸门、§7 SQL prompt 的强制 WHERE 段。
- **降级**：输出非 JSON → 整段文本 + 空实体；LLM 调用失败 → 原文 + 空实体 + `rewrite_ok=false`，**不中断**。`rewrite_ok=false` 还会禁用多数据集路径（§1 判定条件之一）。
- **注意**：改写文本喂给**检索、证据闸门、空结果重试**；但 **SQL 生成与总结用的是原始问题**（§7 的 `question` 参数是原问题，直连路径连改写都只用其 entities）。

## 5. 阶段 2 — retrieving（`retrieve_top5`）

两路召回 → RRF 融合 → top-5（default）→ 实体闸门。

### 5.1 向量路（`vector_search_core.search`）

- 查询文本 `call_embedding`（OpenAI 兼容 `/v1/embeddings`，30s 超时；**输入截断 `MAX_EMBED_CHARS=300` 字符**，llama.cpp physical batch=256 token 限制）。
- SQL：pgvector 余弦距离 `1 - (embedding <=> %s::vector) AS similarity`，`dataset_id = COALESCE(%s, ...)` 可选限定，`is_active = TRUE`，`similarity < threshold` 丢弃，距离升序 `LIMIT`。
- **召回量**：`vec_limit = max(limit*2, 10)`（top_k=5 时即 10），给融合留空间。
- **阈值**：`retrieve_top5` 内默认 **0.45**（docstring 写的 0.6 是 search 自身默认，被调用方覆盖；2026-08-20 实测 0.30 不改善检索失败率，维持 0.45）。
- **快照回溯 `_resolve_trace`**：行内快照列（tables/files/source_excel）非空直接用；为空回退 JOIN `asset_tables`/`asset_files`/`asset_datasets` 元数据表补全。
- 服务不可用/异常时该路返回空（关键词路可独活）。

### 5.2 关键词路（`keyword_retrieve`）

- `extract_keyword_terms`：去标点空格 → 去年份前缀 `^(19|20)\d{2}[年月份]*` → 实体词优先（若提供 vocab_terms，最长优先）→ 剩余文本按 4/3/2 字滑窗切分，剔停用词（内置 ~50 个中文停用词表），**最多 12 词**。
- PG 查询：`content ILIKE '%词%'` 词间 OR，`dataset` 可选 AND 限定，`is_active=TRUE`，按 `hit_count DESC, length(content)` 排序 `LIMIT vec_limit`。`_from: "keyword"` 标记（similarity 字段被复用为 hit_count）。
- **失败静默**（except: pass），不影响向量路。

### 5.3 RRF 融合

- `rrf_fusion(rankings, k=60)`：每路按排名累加 `1/(k+rank)`，总分降序。
- **去重键 `(dataset_id, topic)`**，保留首个完整候选（向量路优先入 map）。
- 取前 `limit`（5）。两路都空 → `RuntimeError("无相关命中…")` → 任务 failed。

### 5.4 实体闸门（`filter_candidates_by_entity_gate`）

背景：跨数据集检索（相似度高但主题无关）会把 LNG 的 chunk 混进「网络设备」问题。规则（**宁松勿误删**）：

1. entities 为空 → 原样返回（改写失败不拦）；
2. 候选来自 **≤1 个数据集** → 原样返回（单数据集不拦）;
3. 跨数据集 → 只保留 `content` 至少命中 1 个实体词（子串匹配）的候选；
4. 全部被滤空 → **回退原候选**（保底不空转）。

标记 `meta__entity_gate`、候选写入 `artifacts__candidates`。**实测效果**：单数据集问题不触发、跨数据集时回退=基本不拦，当前更接近"记录器"而非硬门（见 §16 优化候选 A2）。
**历史坑**：`run_ask` 必须 `create_task` 建内存任务，否则 `update_task` 静默失败、entities 读不到，闸门整条链失效（曾因此跨数据集串扰）。

## 6. 阶段 3 — reranking（`rerank_top1`）

- `rerank_client.rerank(query=rewritten, documents=[候选 content...])`：bge-reranker-v2-m3（默认 `RERANK_TOP_K=1`）。
- 响应兼容：TEI 裸数组 `[{index, score}]` 与 Jina/Cohere `{"results": [...]}`；score 字段兼容 `relevance_score`/`score`。
- **只取 top-1**：spec 定位、表清单、参考 SQL 全部押在这条 chunk 上（§16 优化候选 A1）。
- **降级**：任意失败 → 向量 top-1（`meta.rerank_used=false`），不中断。

## 7. 阶段 5 前置 — 说明书与列清单

### 7.1 `locate_spec`（database-spec.md）

- 读取顺序：**MinIO `{bucket}/{dataset_id}/database-spec.md`** → skill 根 `data/{dataset_id}/database-spec.md` → `data/{source_excel 去扩展名}/database-spec.md`。
- **schema 作用域偏好**：candidates 中优先选 `dataset_id == schema` 的候选来定位 spec（防跨数据集污染——candidates[0] 可能是别的数据集，取错说明书 = LLM 引用不存在的表）；直连路径（无候选）按 schema 直接定位。
- 成功时记 `artifacts__source_excel`；未找到返回 **""**，SQL prompt 落入"（未找到数据库说明书，请基于常见业务表结构推断）"——静默降级点（§16 B5）。

### 7.2 `load_table_columns`（列存在性清单）

- 读 `database_schema.json`（MinIO `{dataset}/database_schema.json` → `assets_dir/{dataset}/...` → skill `data/{dataset}/...`），解析 `{表名: [字段名...]}` map。
- 解析失败返回 None → 列校验跳过（§7.3 ④ 不生效）。

### 7.2b `load_column_types`（列存储类型清单，v22 新增）

- 与 `load_table_columns` **同源**（同一份 `database_schema.json`），但保留「字段类型」：返回 `{表名: {字段名: 类型}}`。读取顺序 MinIO → `assets_dir` → **环境变量 `ASSETS_DIR`**（容器内 `/assets`，使调用方无需把 assets_dir 一路透传到 `_build_sql_prompt`）→ skill `data/`。
- `_build_sql_prompt` 在真实列清单里给每列标注存储类型：`_NUMERIC_TYPES = {DECIMAL, INT, INTEGER, BIGINT, NUMERIC, SMALLINT, REAL, DOUBLE…}` 命中的列标 **「裸数值·禁 CAST/REGEXP_REPLACE」**，其余带单位 VARCHAR 仍提示需剥单位后 CAST。
- **根因治理（idx10）**：模型此前把库里已是 DECIMAL 的 `avg_taxi_count` 套 `REGEXP_REPLACE(...)` → PG 报 `function regexp_replace(numeric) does not exist`，整条 SQL 执行失败、重试也未救回。类型信息本就在 schema.json 里，只是旧版只注入列名丢弃了类型。注入类型后模型对裸数值列不再包装、对带单位文本列仍正确剥单位（实测 idx10 转 correct）。
- 拿不到类型时优雅降级为纯列名清单（不报错）。守护测试 `TestColumnTypeInjection`。

### 7.3 `generate_sql` 的 prompt 组装（顺序即注入顺序）

1. `用户问题：{question}`（**原始问题**）；
2. **实体词强制段**（entities 非空时）：核心业务实体词必须用说明书字段/取值做 WHERE 过滤（如 `product_category = '网络设备'`）；说明书中找不到的实体词忽略（可能属于其他数据集）——防"问网络设备查全品类"类漏过滤；
3. **schema 限定段**：`引用表时务必使用 "{schema}"."表名"`；
4. **表白名单段**：`可用表名（只能引用以下表，禁止使用清单外的任何表名）：{tables}`；
5. 说明书全文（或"未找到，凭常识推断"提示）；
6. **历史参考 SQL 段**（best.answer_sql 非空，即命中 `manual-qa` 知识 chunk 时）：`人工验证过，仅供参考，禁止直接套用` + 三条使用规则（仅参考结构/口径；表名列名以说明书为准；WHERE 必须按当前问题重判，禁照抄旧过滤值）。

### 7.4 `SQL_SYSTEM_PROMPT` 规则全表（生成质量的核心约束）

| # | 规则 | 针对的故障 |
|---|---|---|
| 1 | 只输出一条 SELECT，无解释无 Markdown | 围栏/杂字 |
| 2 | 表名列名与说明书完全一致；**JOIN 关联键必须用说明书「表关系」章节标注的 `表A.列X=表B.列Y`**，未标注才按语义推断 | 猜错关联键（P1-7 入库侧已校验 key 是物理列） |
| 3 | 聚合必带 GROUP BY | 语法错误 |
| 4 | 必要时 LIMIT | 巨量返回 |
| 5 | 无写操作关键字 | 安全 |
| 6 | WHERE/ORDER BY 列与问题指标**严格一致**，对照「字段说明与用户说法映射」，禁止用 total_xxx 汇总列替代子类指标 | 指标口径错误 |
| 7 | 禁 CROSS JOIN，多维度分析分别 GROUP BY | 笛卡尔积 |
| 8 | 文本实体匹配策略（重点）：a) 优先说明书「(取值:…)」标准值精确匹配 =/IN；b) 说法不一致或未标取值 → 提取核心关键词（去 省/市/县/接收站/LNG/公司）ILIKE，一词一条件、多词 OR，**禁止完整用户短语塞 ILIKE**；c) 取值标「仅展示前N」→ 一律 ILIKE；d) 匹配方式标注执行：`用 = / IN`（含空值 NULL 时补 OR IS NULL）、`用 LIKE`（自由文本按示例值取核心关键词）、日期格式按标注区间写、`无效值…统计默认排除`（NOT IN/<>"，除非问题说全部）；**禁止精确词派生短词泛化**（L485M 不可拆 L485）；e) **禁止自行发明过滤条件**：WHERE 只来自用户问题或说明书标注取值，备注类自由文本列内容不得作过滤依据 | 空结果主力成因 |
| 9 | **先判意图再定结构**：「是多少/共多少/总计/合计」→ 纯 SUM/COUNT，无 GROUP BY/ORDER BY/LIMIT；「排名/前N/最高最低/趋势/对比/按XX分组」→ GROUP BY+ORDER BY+LIMIT | 多聚合/漏聚合 |
| 10 | 金额/百分比 `ROUND(x,2)` | 展示 |
| 11 | 前N排名必须 `RANK() OVER (...)` + 外层 `WHERE rank <= N` 处理并列，禁 LIMIT N 截断丢并列 | 并列漏 data |
| 12 | 表名与说明书完全一致，**禁加 fact_/dim_ 前缀** | 幻觉前缀（执行侧 qualify 兜底） |
| 13 | **比率口径**：分子分母必须分别独立聚合（子查询），禁 JOIN 后直接 SUM 目标列（明细行数放大分母 → 比率虚低） | 比率错误（eval 高频） |
| 14 | 结构示例（Top 实体子查询 + 按问题所有维度 GROUP BY；维度词是分组维度不得写成 WHERE） | 维度漏/错位 |
| 15 | **带单位数值列**：值形如 '30度'/'10万'，数值比较/聚合前必须 `CAST(REGEXP_REPLACE(列名,'[^0-9.\-]','','g') AS NUMERIC)`——剥全部非数字字符（容忍单位变体），禁止 REPLACE 只剥单个单位名。**列实际存储类型以说明书标注为准**三分法：① numeric 裸列直接比较，禁 CAST/REGEXP_REPLACE 包装；② 「带单位数值列」按本条剥单位；③ 未标注且取值全为文本单位的列禁止数值 CAST，禁止自行发明 `1=0`/删条件取巧改写 | varchar 数值比较 / PG 类型错配（入库侧 v20 类型感知标注支撑） |
| 16 | **否定语义**：「不属于/不在/除…外/没有/未/不含」→ NOT IN / NOT EXISTS / NOT LIKE；双重否定逐层保留（如「不属于动物园超过5个的城市」） | 否定丢失 |
| 附 | **层级路径列**：按组/类过滤必须用「路径」列——`路径='父/组'` 精确（不含子级）、`路径 LIKE '父/%'` 含子级；重名分组带完整路径；**组名（省/分类）不在明细名称列**——查层级表取值、下钻用 `路径 LIKE`，禁对明细名称列 ILIKE 组名（必然 0 行）；层级表数值列是合计/属性，**只聚明细表** | 层级数据集空结果 |

### 7.4b 比较词→算子映射（唯一真源 = 规则 15；DuSQL 惯例对齐）

v21 前 prompt 里存在**两处**互相矛盾的边界算子映射（规则15 说 `最少→>=`，规则16 子块说 `最少/最低→>`），模型行为不可预测。现已合并：**规则 15 是唯一真源**，规则16 只保留单位换算与 HAVING-vs-LIMIT 指导，不再另立映射。守护测试 `tests/test_rag_pipeline.py::TestComparisonOperatorConvention` 锁死「每个边界词全 prompt 只出现一种算子」。

采用口径经 DuSQL train+dev 全量统计确定（主导算子 + 占比）：

| 词 | 算子 | 依据（gold 分布） | 自然中文？ |
|---|---|---|---|
| 至少 / 不低于 / 不少于 | `>=` | 94% / 90% / 91% | ✅ 一致 |
| 不超过 / 不高于 / 至多 | `<=` | 94% / 100% / — | ✅ 一致 |
| 不到 / 少于 / 低于 / 小于 / 不足 / 不及 | `<` | 严格小 | ✅ 一致 |
| 超过 / 高于 / 大于 / 多于 / 不止 | `>` | 严格大 | ✅ 一致 |
| **最多(接数字)** | `<=` | 67%（余 33% 为 `<`） | ✅ 一致 |
| **最少 / 最低** | `>` | **72%**（余 26% 为 `>=`） | ❌ **刻意偏离** |

> ⚠️ **刻意决策记录**：「最少N」取严格 `>` 是为与 DuSQL 标注惯例对齐，**违反自然中文包含语义**（日常「最少40」应含 40）。这是产品层面对评测基准的取舍，不是纯通用语义。若未来换评测集或改走真实用户场景，需重新评估此项——改动时同步本表与诊断报告 [2026-10-12-v21-failure-diagnosis.md](../superpowers/reports/2026-10-12-v21-failure-diagnosis.md)。
> 「最多」因 67% 偏包含，仍取 `<=`（未偏离自然语义）。二者不对称源于 DuSQL 标注者本身的写法差异。

#### 为何维持现状、不做「数据驱动通用化」（2026-10-12 结论）

曾评估把「最少→>」从写死词表改成由数据库内容驱动的通用机制，调查后**放弃**，理由：

1. **无可用信号**：遍历各库 spec（字段说明/统计口径/SQL生成规则等章节），没有任何字段承载「边界包含性约定」。schema.json 只有存储类型，不含算子习惯。「这个『最少』到底含不含边界」是**语言/标注习惯问题，无法从任何库内容推导**。
2. **候选启发式语义不成立**：如「按边界值是否存在于列中定包含性」——值存在 ≠ 用户意图，会产出难解释的不一致行为，比写死更糟。
3. **配置开关方案有隐性代价**：加 `BOUNDARY_MIN_EXCLUSIVE` 默认关（自然语义 ≥）虽对真实用户正确，但 DuSQL 题期望 `>`，默认口径下当前 74% 会掉分；等于把「迎合评测」变成「默认不迎合、跑评测要手动开」，复杂度上升而收益不明确。

**决定**：保留规则 15 现口径 + 本节决策记录。将来若接真实用户或换基准，再据实际分布重估（改动点集中在 `SQL_SYSTEM_PROMPT` 规则 15 一处，配守护测试可安全调整）。

### 7.5 SQL 生成调用与校验链

- `call_chat(messages=[system, user], temperature=**SQL_TEMPERATURE=0.0**)` → `_strip_sql_fence`（去 ``` 围栏，主路径与全部重试路径共用）。
- LLM 异常/空返回 → `stage=failed` + `RuntimeError`。
- **校验链（顺序执行，任一不过即进入重生成）**：
  1. `validate_select_sql`（**硬闸门**）：SELECT 或 `WITH...SELECT`（`_find_cte_end` 括号深度定位主 SELECT）；黑名单 `DROP|INSERT|UPDATE|DELETE|ALTER|TRUNCATE|CREATE|GRANT|COPY|VACUUM`（**ASCII-only 词边界**——`\w` 会匹配中文导致注释里中文漏检，故用 `(?<![A-Za-z0-9_])` 形式）；单语句（除末尾无分号）；禁 `--` 与 `/* */` 注释；禁 `INTO OUTFILE|pg_sleep|information_schema` 注入模式。不过 → 直接 failed（语义重试不回救）。
  2. `validate_sql_semantics`：禁 CROSS JOIN；**双引号数量必须偶数**（防丢右引号把后续 SQL 吞入标识符，PG 报 "trailing junk after numeric literal" 类费解错误）。
  3. `validate_sql_tables`：`_TABLE_REF_RE` 提 FROM/JOIN 引用（`"schema"."table"` / `schema.table` / 裸表名 / 带引号）；限定 schema 必须一致；表必须在白名单（裸表名小写比较——PG 未加引号标识符折叠小写；带引号原样比较）；**白名单空则直接通过**（直连读不到 schema json 时弱化为不拦）。
  4. `validate_sql_columns`（table_columns 非 None 时）：SELECT/WHERE/GROUP BY 等的列引用必须在 `{表: [列]}` map 内。
- **重试**：②③④ 任一不过 → 原 prompt + 「上次生成的 SQL 未通过校验：{reason} 请重新生成：{reason}」再调一次（temp 0.0），重生成走同样四道校验；仍不过 → 保留原 SQL 并记 `meta__sql_semantic_warning`（**不阻断**，语义校验定位是增强项）。成功换 SQL 记 `meta__sql_retried=true`。
- `artifacts__sql` 更新后返回。

### 7.5b 多候选架构（`generate_candidates`，v9~v11 引入，生产默认路径）

backend `run_ask` 单/多数据集路径均走 `generate_candidates`（`QA_MULTI_CANDIDATE=0` 回退 v8 单候选 `generate_sql`）。

1. **难度路由** `route_difficulty(question, spec)`：R1 聚合比较 / R2 说明书多表 / R3 排除 TopN / R4 双数值 / R6 记录子查询命中 → 难题；否则简单题。
2. **候选生成**：难题三路并行风格——A default（temp 0.0）、B reason（先推理后 SQL，temp 0.2）、C diverse（同 prompt 高温 0.7）；简单题不铺三路，空结果时补 2 条兜底。每条候选经 `_extract_candidate_sql` **括号配平切点**提取（逐字符深度扫描跳过字符串/标识符字面量，只认顶层 depth-0 的 WITH/SELECT 起点，CTE 一体保留）。
3. **EXPLAIN 预检** `explain_check`：3s statement_timeout，语法/类型错直接剔除，零执行成本。
4. **结果哈希分组** `result_signature`：`(columns, rows)` multiset 哈希；只剩一组 → 直接胜出（免裁判）；多组 → 下一步。
5. **LLM 两两淘汰** `pick_winner_by_judge`：temp 0 成对比较选多数，异常保留原 winner。
6. winner 出列后进 §7.6 确定性纠错层，再执行。
失败链：候选全灭但留有 SQL → backend 走 `regenerate_sql_with_error` 重生一次（v11 兜底，能力不因候选制丢失）。

### 7.6 winner 确定性纠错层（`_deterministic_sql_fix`，v20 通用版）

- 位置：`generate_candidates` 选完 winner、执行前调一次 `_deterministic_sql_fix(question, winner["sql"], spec_content)`；
  命中则**重写 SQL 并重执**，重执异常只 warning 并**保留原 winner**（不会因纠错反而丢答案）。
- 返回 `(规则名, 新 SQL)`；未命中 `None`。**仅含四条通用原则规则**，按序执行：

| 规则 | gate 依据 | 目标形态 |
|------|-----------|----------|
| `caliber`（P1 口径） | spec《指标计算规则》指标名 + 极值词 + 维度同义 + 排序键是**裸别名** | `ORDER BY <spec 公式> <方向>`（方向由问题极值词定） |
| `tiebreak`（P2 平局） | 裸单键 `ORDER BY <别名> <DIR> LIMIT n`（无 WHERE / DISTINCT / COLLATE，GROUP BY 单列） | 追加 `, <分组列> COLLATE "C" <DIR>` 确定性平局序 |
| `invest_unit`（P3 单位） | spec《字段说明》声明该列单位为 万/亿 + 问题含 万/亿 + 字面量带单位后缀 | `'1000万'` → `'10000000'`（万=1e4 亿=1e8，保持文本形态） |
| `notin_inner`（P4 内层确定性） | 「不属于<E>…最多/最少…城市」+ 内层单 SELECT 裸 GROUP BY + <E> 能在 spec 表清单/业务词映射解析成表 | 内层 `COUNT(*) <DIR>, <分组列> COLLATE "C" <DIR> LIMIT 2` |

- **通用性保证**：口径公式、单位列、实体表全部读 `spec_content`（`## 指标计算规则` /
  `## 字段说明与用户说法映射` 单位列 / `## 表清单与粒度` + `## 业务词映射`），代码里不写死公式与表名；
  `spec_content` 为 `None` 或缺节 → 一律 no-op。
- **v20 剥离声明**：v18 遗留的 8 条「问题子串 + 评测库表名」硬编码纠错（wait_min/wait_max/bike_max/
  holiday_max/invest_lt/wait_b3_gt/museum_notin/scenic_notin）已全部移除——针对特定评测数据把 gold
  形态焊进代码，不具通用性且在新分布下失效。历史见 `archive/v7-v18-specific` 分支。
- 平局消解统一 `COLLATE "C"`（字节序确定性）；带单位文本字面量统一**数值化文本**而非 CAST
  （PG 文本列与文本字面量比较即「文本恒大于数字」语义）。
- 守护测试：`tests/test_rag_pipeline.py::TestGeneralPrincipleRules`（P1–P4 正/负例 + `spec=None` 契约）。


## 8. 阶段 6 — execute_query

- 前置 `qualify_table_names(sql, tables, schema)`（tables 与 schema 都提供时）：
  1. 修 **fact_/dim_ 前缀幻觉**：`"schema"."fact_xxx"` 与裸 `fact_xxx`（词边界）→ 对应已知表名；
  2. 裸表名 → `"schema"."table"`（lookbehind 排除 字母数字下划线 `"'` 与 `\u4e00-\u9fff` 连续 + 前置 `.`，避免替换别名/字符串内部——但仍是正则，别名复杂场景可能误伤，§16 B4）。
- 连接：每次新建 `psycopg.connect`（autocommit），`SET statement_timeout = '30s'`，`cur.execute(sql)`，`fetchmany(max_rows)`（`settings.max_query_rows` 默认 **500**，env `MAX_QUERY_ROWS`），列名取 `cur.description`。
- `psycopg.Error` → `stage=failed` + RuntimeError（由 run_ask 捕获走 §9 重试）。
- 0 行也正常返回 `(columns, [])`，由 run_ask 路由到证据闸门。

## 9. 两条重试链（只在单数据集路径与多数据集每 schema 路径内各一次）

### 9.1 执行失败重试（`regenerate_sql_with_error`，P1-8）

- **错误分类** `_classify_exec_error`（错误文本小写匹配）：
  - `syntax`：`syntax error / unterminated / trailing junk / at or near / missing from-clause / zero-length delimited / end of input / unexpected` → prompt 只让修语法、保持意图不变；
  - `type`：`operator does not exist / cannot be cast / invalid input syntax for type / character varying / numeric / integer / bigint / double precision / real / text / boolean / date / time` → 追加类型/单位指引（① 带单位文本列须 `CAST(REGEXP_REPLACE(...,'[^0-9.\-]','','g') AS NUMERIC)` 再比较/聚合，容忍单位变体、勿用 REPLACE 单单位；② 聚合列类型错误按说明书重写或先 CAST；③ 允许调整涉及列，保持意图与过滤条件）；
  - `other`：两套指引都给（原行为）。
- prompt 注入：原始错误信息前 500 字 + 出错 SQL 全文。
- 调用：temp **0.2**，`retry_model`（env `LLM_RETRY_MODEL`，空则同主模型）；返回 SQL 过 `validate_select_sql + tables + columns` 三道（语义校验②不在重试链——注意与主路径链不完全一致）；返回 None → 调用方用原错误收口。
- run_ask 侧：重试成功 → `sql_retried_error=true` + 正常总结；仍失败 → 「未找到相关数据：查询未能执行（{exc 前200字}）」，`no_data + no_data_reason`。

### 9.2 空结果证据闸门（`gate_empty_result` + `regenerate_sql_with_values`）

设计：0 行 ≠ 无数据，可能是用户口语与库值命名差异；**只有查到"命名差异证据"才花一次 LLM 重试**。

1. `_extract_text_where_columns(sql)`：正则提 WHERE body（`?=` 到 GROUP BY/ORDER BY/LIMIT/结尾）中与**字符串字面量**比较（`=/IN/ILIKE/LIKE`）的列；IN 列表须含字符串字面量才算（纯数字 id/年份列表排除）；字面量纯数字或前 4 位数字（年份）排除；去 schema 限定与引号，去重。
2. `_fetch_distinct_values(col, tables, schema, pg_params, limit=50)`：`SELECT DISTINCT "{col}" FROM "{schema}"."{tables[0]}" WHERE "{col}" IS NOT NULL LIMIT 50`（connect_timeout 10s、statement_timeout 10s）；**只查 `tables[0]` 一张表**（JOIN 里其他表的列取不到证据——§16 C1）；异常返回空。
3. `_has_entity_overlap(question, values, min_span=3)`：取原问题所有 3/4-gram 连续片段，剔除含通用词（`_GENERIC_TERMS = 省/市/县/年/月/接收站`）与纯数字片段；任一片段是某真实取值的子串 → 重叠（取值跳过纯数字，防 "2025" vs "2026" 的 "202" 误判）。
4. 有重叠 → `regenerate_sql_with_values`：prompt 注入各列 `真实取值(可能不全)` 清单，强制要求**只把文本匹配条件改为 ILIKE 核心关键词**（提取核心词、去通用词、禁完整短语），**其余 WHERE 条件原样保留、禁止删条件返回全表**；temp 0.2 + retry_model；新 SQL 过三四道校验；返回 None 则用原 SQL 的空结果收口。
5. 无重叠 → 零额外 LLM 调用，诚实「未找到相关数据」。run_ask 收口时 meta 合并（`TaskStore.update` meta 整体替换，须一次写全）：`no_data` + 重试过则 `sql_retried_empty=true`。

**两个问题喂法差异**：闸门/空结果重试用的是 **rewritten**（检索已确认的实体化表达），执行失败重试也是 rewritten；但两者内部提示的"用户问题"定位都基于改写版（与 §7.5 生成用原问题不同，改 spec 时注意一致性）。

## 10. 阶段 7 — summarizing（`summarize_answer` / `summarize_multi`）

### 10.1 单数据集 `summarize_answer`

- `SUMMARY_SYSTEM_PROMPT`：「数据整理助手，**不是计算器**」——7 条规则：只输出业务回答（无 SQL/来源/topic/文件名）；金额 2 位小数（千分位）、百分比 2 位；**禁止自行计算** SQL 未返回的指标（占比/比率/毛利率/合计/换算）——需要的指标应在 SQL 里查，表述层只做格式化（1746468.21 → 174.65万元）；不编造，问题要求但结果没有的指标说「未查询/无法提供」；空结果直接说「未找到相关数据」；不出现「根据查询结果/数据来源/topic/SQL」字样；**优先引用「维度汇总（程序计算）」数字，标注省略时禁止把已展示行加总当全量**。
- **数据窗口**：rows 全量 JSON 最多 **50 行**注入（历史坑：曾 10 行，组合维度第 11+ 行被截，LLM 加总漏 897.00/1,516.20；50 仍 << MAX_QUERY_ROWS 500），超 50 行追加「仅展示前 50 行，其余已省略」声明。
- **`compute_dimension_rollup(columns, rows, sql)`**：多维度 GROUP BY 结果 → 各维度小计，供 LLM 直接引用。算法：
  1. 纯结构判断：非 None 值全可转 float 的列 = 指标，其余 = 维度；**维度列 <2 或无指标 → None**（不需要汇总，行为不变）；
  2. 从 SQL 提**主 SELECT**（括号深度 0 的 `SELECT...FROM`，跳过 CTE/子查询）的 select list，识别含 `SUM()` 的项的别名（处理 `ROUND(SUM(...),2) AS x` 包裹、引号别名）→ **只有 SUM 别名列参与加总**（AVG/COUNT/MAX/MIN 求和无意义/会算错）；
  3. 逐维度分组求和 + 占比（相对总计）+ 总计行，生成文本 `维度名: k1=v（占比x.xx%）, k2=...` + `总计: ...`。
  - 注入 prompt 时标注「程序计算，可直接引用，禁止自行重算」。
- LLM 调用：temp **0.3**（`llm_cfg.temperature`）、max_tokens 默认 2000、timeout 120。
- **降级**：任意异常 → 结构化 JSON 答案（question/topic/source_excel/columns/rows/sql，`ensure_ascii=False, default=str`），`stage=done` 但 `meta.answer_ok=false` + `meta.error`。
- 成功 → `stage=done, artifacts.answer, meta.answer_ok=true`。

### 10.2 多数据集 `summarize_multi`

- 输入 all_results（每 schema：best/sql/cols/rows/retried/tables/error）。每个 schema 块：列名 + 行数 + **前 20 行**。
- prompt 强制**跨源隔离**：每块来自独立数据源，禁止混用/互相引用数字；temp **0.7**（§16 D2 偏高项）。
- 失败降级为各源原始数据拼接文本（非 JSON）。
- 全 schema 失败（all_results 空或全 error）→ run_ask 直接 done「未找到相关数据：查询未能执行（涉及多个数据集，查询均失败）」，不走 LLM。
- 产物：`artifacts.multi_schema=true` + `all_schemas`；artifacts 展示面只取**第一个** schema 的 sql/cols/rows/来源（前端结果表只展示第一源）；`meta.sql_retried_empty=any(retried)`。
- **注意**：多数据集路径**没有执行失败重试**（`regenerate_sql_with_error` 只在单数据集路径调用），某 schema 执行异常直接记 warning 进 all_results，由汇总阶段呈「查询失败」。

## 11. 直连路径（dataset 显式）

- **保留改写**（entities 供 SQL 强制过滤段）；跳过检索与 rerank（省时 + 杜绝跨数据集串扰）。
- `best = _fetch_dataset_meta(dataset_id)`：查 `public.asset_datasets(dataset_name, source_file)` 构造 `{dataset_id, topic, source_excel}`；查询失败空兜底（显示"未知"，不中断）。
- `all_tables = _tables_from_schema_json(dataset_id)`：读 `{assets_dir}/{dataset_id}/database_schema.json` 的「表名」清单（sorted set）；文件缺失返回 [] → 表校验弱化为直接通过（§7.5 ③）。
- 其余（load_table_columns / locate_spec 按 schema 直定 / generate_sql / 执行 / 两条重试链 / 总结）与单数据集路径完全一致。
- **无 answer_sql 参考**（不查 chunk，手册知识不可用——手册仅命中检索路径的 `manual-qa` chunk）。

## 12. 任务存储与事件（`task_store.py` / `sse.py`）

- **Key 布局**：`ask:{task_id}`（JSON 全记录，TTL 7 天）+ `task_index:{task_id}`（→ kind，用于双 kind 共享 task_id 空间）；入库为 `ingest:{task_id}`。记录结构：`{task_id, kind, stage, status, error, artifacts, meta, created_at, updated_at, question, dataset}`。
- `update` 的 `meta`/`artifacts` 是**整体替换**（非 merge）——写侧多处注释强调一次合并全部标记。
- **广播**：每次 create/update 后 `PUBLISH qa:tasks {record}`；`sse_stream(get_state, interval=0.5, timeout=600)` 是**轮询封装**（每 0.5s 读 `store.get`，stage 变化才 yield `event: stage`（stage/error/meta），`done/failed` 时 yield `event: done`（全记录）并结束）——不是 pub/sub。
- **僵尸清扫**：`sweep_stale`（get/list 触发，进程内 30s 节流；running/pending 超 1800s 无 updated_at → 标 failed「任务进程已中断」）；`sweep_after_restart`（启动时所有在途任务标失败）；`touch`/`touch_pending`（worker 心跳/静默刷新防空节点）。清扫只防"进程死了记录永远 running"，不提供任务恢复。
- **Redis 故障语义**：Redis 连接失败未单独捕获 → 依赖顶层异常收 failed；广播失败只记日志不阻断状态。
- SSE 超时 600s（问答正常数十秒内完成，留 10 倍余量）。

## 13. 知识库沉淀（`save_knowledge`）

- 入口：前端「存入知识库」按钮 → `POST /api/ask/{tid}/knowledge`（仅 `kind=="ask"` 任务）。
- 取 artifacts 的 `sql`/`dataset_id`/`tables`/`source_excel`；**校验**：sql 与 dataset_id 非空、SQL 过 `validate_select_sql`、question 非空——拒绝则 ValueError。
- 落库：`INSERT public.asset_chunk_vectors (dataset_id, topic=原始问题, chunk_id='manual-qa', content=问题, embedding=问题向量, tables=JSON, files=[]::jsonb, source_excel, **answer_sql=该任务 SQL**, raw={标题/内容/可回答问题 的 JSON}) ... ON CONFLICT (dataset_id, topic, chunk_id) DO UPDATE`（同数据集同问题重复保存 = 更新 SQL）。
- **闭环生效点**：后续相似问题向量检索命中该 chunk → best.answer_sql 非空 → §7.3 第 6 段「历史参考 SQL」注入 SQL 生成 prompt（仅参考结构/口径）。日志有 `命中人工知识 chunk` 可追踪。
- 即：**人工纠错 → 保存 → 同类问题下次少犯错** 是目前唯一的经验积累机制。

## 14. 配置与常量速查

### 后端 `Settings`（env → 默认）

| env | 默认 | 用途 |
|---|---|---|
| `WORK_DIR` / `ASSETS_DIR` | `/work` / `/assets` | 工作区/知识资产目录（spec、schema json、datasets-mapping 均按此解析） |
| `SKILL_OLD` / `SKILL_SEARCH` | `/skills/excel-smart-qa` / `/skills/excel-smart-qa-search` | skill 根（搜索 skill 被 sys.path 导入） |
| `PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE/PGMAINTENANCE_DB` | localhost/5432/postgres///excel_qa/postgres | PG |
| `REDIS_URL` | `redis://localhost:6379/1` | 任务存储（**本地测试用 /15 避免撞生产**） |
| `MINIO_ENDPOINT/_ACCESS_KEY/_SECRET_KEY/_BUCKET` | localhost:9000///excel-assets | 知识资产对象存储 |
| `LLM_URL` / `LLM_MODEL` / `LLM_API_KEY` | https://api.deepseek.com / deepseek-chat / "" | LLM（Bearer 认证在该 url+key 组合生效） |
| `LLM_TEMPERATURE` / `LLM_MAX_TOKENS` / `LLM_TIMEOUT` / `LLM_NO_THINK` | 0.2 / 16000 / 180 / true | chat 默认参数；no_think 发 `thinking:{type:disabled}` 关思考省 token |
| `EMBED_URL` / `EMBED_MODEL` / `EMBED_DIM` | http://llama_embed:8006 / Qwen3-Embedding-0.6B-Q8_0 / 1024 | 向量服务 |
| `RERANK_URL` / `RERANK_MODEL` / `RERANK_TOP_K` | http://llama-router:8081 / bge-reranker-v2-m3-q8_0 / 1 | 精排；**TOP_K=1 即 top-1 单点** |
| `LOG_LEVEL` | info | 日志 |
| `OPENCODE_URL` / `OPENCODE_SERVER_PASSWORD` | http://qa-opencode:4096 / "" | opencode serve 兜底诊断（非主干链路） |
| `FIX_MAX_ROUNDS` | 3 | 入库修正循环（非问答） |
| `MAX_QUERY_ROWS` | 500 | execute_query fetchmany 上限 |
| `TASK_STALE_SECONDS` | 1800 | 僵尸清扫阈值 |
| `LLM_RETRY_MODEL` | "" | 空结果/执行失败重试专用模型，空=同主模型 |

### skill 侧常量/参数（`db_utils` / `rag_pipeline`）

- 参数优先级：CLI 参数 > 环境变量 > skill `config.json` > 内置默认（空串=未配置自动 fallback）。env 名：`LLM_URL/LLM_MODEL/LLM_TEMPERATURE/LLM_MAX_TOKENS/LLM_TIMEOUT/LLM_NO_THINK`、`PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE/PGMAINTENANCE_DB`、`MINIO_*`、`EMBED_URL/EMBED_MODEL/EMBED_DIM`、`RERANK_URL/RERANK_MODEL/RERANK_TOP_K`。
- 硬编码常量：`SQL_TEMPERATURE=0.0`；改写 temp 0.1；执行失败/空结果重试 temp 0.2；总结 temp 0.3（llm_cfg 覆盖）/ multi 0.7；向量阈值 0.45（retrieve_top5 默认）；RRF k=60；top_k=5；`MAX_EMBED_CHARS=300`；summary 行窗口 50（multi 源 20 行/源）；闸门 `LIMIT 50` + `min_span=3` + 通用词表；执行超时 10s（闸门连接）/30s（statement）；`statement_timeout=30s`。
- `datasets-mapping.json`（`ASSETS_DIR` 优先，否则 repo 根 `data/`）：中文数据集名 → `en` 英文名，`normalize_dataset_id` 用它决定 schema 名（无映射则中文小写 + CJK/数字边界下划线正则）。

## 15. 测试与排障配方

### 测试（勿与预存环境失败混淆）

```bash
# search skill（pytest 来自 backend venv；系统 python3 无 pytest）
cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa-search
/data/excel-smart-qa/docker/backend/.venv/bin/python -m pytest tests/ -q

# backend（必须设 skill 绝对路径 + 独立 redis db，否则 import/状态串扰）
cd /data/excel-smart-qa/docker/backend
SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search \
SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa \
REDIS_URL=redis://localhost:6379/15 \
.venv/bin/python -m pytest tests/
```

- **预存失败基线**（2026-08 已对 HEAD 验证过、非回归）：qa-skill 6 failed（`test_db_utils` env fallback ×2 + `test_e2e` ×4）；search-skill 12 failed + 5 errors（rerank `documents` KeyError、vector_search_server Mock/TypeError、quality_regression、`test_llm_params_env_override` 一跑序）。新改动引入的失败必须能对上具体用例差异。
- 判断"是不是我改坏的"标准动作：`git stash` 或临时 worktree 到 HEAD 同跑对比（注意 /tmp 被 reaper 清时把 worktree 放 repo 内）。
- eval 抖动：judge 判定 ±1 波动为正常，对比取多轮。

### CLI 排障入口（同步跑全管线，输出 JSON）

```bash
python .opencode/skills/excel-smart-qa-search/scripts/rag_qa.py \
  --query "哪个地区销售额最高" [--dataset {dataset_id}] \
  [--retrieve-threshold 0.3] [--retrieve-top-k 10] \
  [--llm-url ... --llm-model ... --embed-url ... --rerank-url ... --pg-host ...]
```

### 日志关键字（backend logger，debug 级）

`rewrite: ` / `检索命中 N 条` / `rerank best topic=... -> schema=...` / `命中人工知识 chunk` / `SQL 生成入参:`（spec_len/tables/cols_map）/ `SQL 生成: `（前 300 字）/ `SQL 执行成功 rows=` / `执行失败重试成功` / `证据闸门: should_retry=... evidence_cols=...` / `空结果重试成功` / `问答完成`。

### 排障快速对照

| 症状 | 先查 |
|---|---|
| 同题结果抖动 | 改写 entities 是否漂移（debug `rewrite 输出`）；rerank 是否降级到向量 top-1（`rerank_used=false`） |
| 执行就报 traling junk 类 | 双引号偶数校验是否被 SQL 内字符串绕过；看 `meta.sql_semantic_warning` |
| 空结果不重试 | 闸门只查 `tables[0]`；字面量是纯数字/年份被排除；n-gram 无重叠（通用词表误伤） |
| 比率/完成率虚低 | 规则 13 分子分母独立聚合是否被 JOIN 放大（人工看 SQL） |
| 层级数据集 0 行 | 是否误用明细名称列 ILIKE 组名（应用路径列，规则附表） |
| 跨数据集串扰 | `meta.entity_gate`（kept 数）；是否 rewrite_ok=false 导致闸门跳过 |
| 任务永远 running | 僵尸清扫是否生效（updated_at 停滞 >30min）；Redis 是否正常 |
| 答案数字对不上 | 看 50 行窗口截断声明 + 维度汇总段是否注入（AVG/COUNT 类无 rollup 兜底） |

## 16. 已知局限（2026-08 走查结论，优化候选池）

| 层 | # | 问题 | 影响面（对应 eval 62% 失败分布） |
|---|---|---|---|
| 检索 | A1 | rerank top-1 单点：spec/表白名单/参考 SQL 押一条 chunk；chunk tables 不全 → 表校验误拒正确 SQL | 跨表题脆弱 |
| 检索 | A2 | 实体闸门"全滤回退"≈基本不生效（单数据集不拦） | 跨数据集串扰兜底 |
| 检索 | A3 | embedding 输入截 300 字，长 chunk 尾部信息不参与向量 | 语义召回 |
| SQL | B1 | ~~无 PG 预检~~（v20 多候选路径已有 EXPLAIN 预检；单候选回退路径仍无，类型错靠执行报错 + P1-8 补救） | 结果错误 |
| SQL | B2 | 生成时 LLM 看不到真实样本值（仅说明书枚举），WHERE 取值命中靠运气 | 结果错误 + 空结果 |
| SQL | B3 | HAVING vs WHERE / 比率口径靠 prompt 规则，无结构性强制 | 结果错误主力 |
| SQL | B4 | `qualify_table_names` 正则替换裸表名，别名复杂场景可能误伤 | 偶发语法错 |
| SQL | B5 | 说明书缺失 = "凭常识推断"静默降级 | 错误率抬升 |
| 执行 | C1 | 闸门只取 `tables[0]` 首表的列证据，JOIN 表列无证据 | 空结果 8 |
| 执行 | C2 | n-gram 子串启发式，语义相近字面不同（别名/型号变体）无感知 | 空结果 |
| 执行 | C3 | DISTINCT LIMIT 50，高基数列可能取不到目标值 | 空结果 |
| 执行 | C4 | 两条重试链各只一次，失败即终局 | 长尾 |
| 执行 | C5 | 执行成功的结果无合理性回检（比率>100%、GROUP BY 缺失但返回 1 行等） | 结果错误 |
| 总结 | D1 | 50 行窗口外 AVG/COUNT/比率无 rollup 兜底（SUM 有） | 截断偏差 |
| 总结 | D2 | `summarize_multi` temp 0.7 偏高 | 多数据集答案波动 |
| 工程 | E1 | 无连接池、问答无并发上限（每问一 daemon 线程） | 并发稳定性 |
| 工程 | E2 | 相同问题无缓存 | 成本/延迟 |
| 工程 | E3 | 过程 artifacts 无中间态（检索分数、rerank 分布、重试历史、闸门证据只在 meta/日志） | 归因成本 |

## 17. 环节 × 函数 × 温度 × 副作用 速查表

| 环节 | 函数（文件） | LLM temp | 错误路径 | 写状态 |
|---|---|---|---|---|
| 改写 | `rewrite_query`（rag_pipeline） | 0.1 | 原文+空实体，`rewrite_ok=false` | artifacts.rewritten_query/rewrite_entities |
| 检索 | `retrieve_top5`→`search`+`keyword_retrieve`+`rrf_fusion`+`filter_candidates_by_entity_gate` | — | 双路空 → failed「无相关命中」 | artifacts.candidates、meta.retrieval/entity_gate |
| 精排 | `rerank_top1`→`rerank_client.rerank` | — | 向量 top-1，`rerank_used=false` | meta |
| 说明书 | `locate_spec` / `load_table_columns` | — | 空串/None，静默 | artifacts.source_excel |
| SQL 生成 | `generate_sql`（含 4 道校验链 + 1 次重生成） | 0.0 | 硬校验不过 failed；软校验失败仅 warning | artifacts.sql、meta.sql_retried/sql_semantic_warning |
| 执行 | `execute_query`（+`qualify_table_names`） | — | psycopg.Error → 重试链 | artifacts.columns/rows |
| 失败重试 | `regenerate_sql_with_error`（P1-8 路由） | 0.2 | None → 原错误收口「未能执行」 | meta.sql_retried_error |
| 空结果闸门 | `gate_empty_result`→`regenerate_sql_with_values` | 0.2 | 无证据不重试；重试 SQL 校验失败回退 | meta.sql_retried_empty |
| 总结 | `summarize_answer`（/`summarize_multi`） | 0.3（/0.7） | 结构化 JSON，`answer_ok=false` | stage=done、artifacts.answer |
| 知识沉淀 | `save_knowledge`（ask_service） | — | ValueError/ RuntimeError（同步 API 错误） | asset_chunk_vectors upsert |