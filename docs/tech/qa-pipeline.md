# 问答管线详解

问答由 `docker/backend/app/ask_service.py::run_ask`（daemon 线程）编排，业务逻辑在 `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`（纯业务流水线，无 HTTP/argparse 依赖，外部调用经 `db_utils`/`rerank_client`）。每个阶段函数接收 `task_id`，通过 `rag_task_store.update_task` 更新 skill 内存状态，`_mirror_loop` 镜像到 Redis。

## 1. 阶段总览

```
rewriting → retrieving → reranking → generating_sql → executing_sql → summarizing → done
                                                              │
                        （直连路径跳过 retrieving/reranking）  ├─ 0 行 → 证据闸门 → 可能回到 generating_sql
                                                              └─ 执行失败 → LLM 修复重试一次
```

## 2. 阶段 1 — rewriting（LLM 改写 + 实体词提取）

`rewrite_query`：LLM 输出 JSON `{"query": "改写后的检索描述，40-120 字中文", "entities": ["业务专有实体词"]}`。

- **entities 规则**：只提取业务专有实体（产品名/行业/机构名/数据集主题词，如「网络设备」「LNG」「酒店」）；**禁止**指标名（收入/毛利）、时间词（2026/上半年）、通用维度词（地区/区域/客户）、动作词（分析/对比/排名）；无专有实体输出 `[]`
- 温度 0.1（保持近确定性——改写随机性会传导为同题不同 SQL，曾出现同题 4 跑 4 种 SQL）
- 写入 `artifacts.rewritten_query` / `artifacts.rewrite_entities` / `meta.rewrite_ok`
- **降级**：非 JSON 输出 → 整段文本 + 空实体；调用失败 → 原始 query + 空实体（`meta.rewrite_ok=false`），不中断流程

## 3. 阶段 2 — retrieving（混合检索 + RRF 融合 + 实体闸门）

`retrieve_top5`：两路召回 → RRF 融合 → top-5。

### 3.1 路 1：向量召回（vector_search_core.search）

1. `call_embedding` 查询文本向量化（OpenAI 兼容 `{url}/v1/embeddings`，30s 超时）
2. pgvector 余弦距离：`1 - (embedding <=> %s::vector) AS similarity`，`WHERE dataset_id = COALESCE(%s, dataset_id)`，按距离升序 LIMIT top_k
3. **阈值过滤**：`similarity < threshold` 丢弃。`retrieve_top5` 默认 0.45（README 提示低区分度模型可调低）
4. **快照优先回溯 `_resolve_trace`**：行内快照列（tables/files/source_excel）非空直接用；为空回退 JOIN `asset_*` 元数据表（asset_tables 表名 / asset_files object_key / asset_datasets source_file）

### 3.2 路 2：关键词召回（keyword_retrieve）

- `extract_keyword_terms`：去标点/停用词/年份前缀（`^(19|20)\d{2}[年月份]*`），优先匹配真实实体词（最长优先），剩余文本按 4/3/2 字窗口切分，最多 12 个词
- PG `content ILIKE '%词%'` 命中数排序（`hit_count DESC, length(content)`），dataset 可选限定
- 失败静默（不影响向量路）

### 3.3 RRF 融合

`rrf_fusion(rankings, k=60)`：累加 `Σ 1/(k + rank)` 降序。去重键 `(dataset_id, topic)`（保留首个完整候选）。两路都空 → 报「无相关命中」任务失败。向量路多召回（`max(limit*2, 10)`）给融合留空间。

### 3.4 实体词相关性闸门（filter_candidates_by_entity_gate）

**背景**：跨数据集检索会把无关数据集 chunk（如 LNG）混入「网络设备」问题的候选，汇总时串扰。

规则（宁松勿误删，保底优先）：
1. entities 为空 → 原样返回（提取失败不拦）
2. 候选来自 ≤1 个数据集 → 原样返回（单数据集不拦）
3. 跨数据集 → 只保留 content 至少命中 1 个实体词的候选
4. 全部被滤 → 回退原候选（宁可保留不空转）

## 4. 阶段 3 — reranking（重排序取 top-1）

`rerank_top1`：`rerank_client.rerank`（query + documents → score 降序）。

- 请求体统一发 `"texts"` 字段（TEI 必需），响应兼容两种格式：TEI 裸数组 `[{index, score}]` 与 Jina/Cohere 风格 `{"results": [...]}`；score 字段兼容 `relevance_score`/`score`
- **降级**：失败 → 向量 top-1（`meta.rerank_used=false`）

## 5. 阶段 4 — locate_spec（说明书定位）

`locate_spec`：按命中 chunk 的 `dataset_id` 找 `database-spec.md`。

- schema 指定时：**优先从 candidates 中找 dataset_id == schema 的候选**（防跨数据集污染——candidates[0] 可能来自其他数据集，取错说明书会让 LLM 生成引用不存在表的 SQL）；直连路径（无候选）按 schema 直接定位
- 读取顺序：MinIO `{bucket}/{dataset_id}/database-spec.md` → skill 根 `data/{dataset_id}/database-spec.md` → `data/{source_excel 去扩展名}/database-spec.md`
- 未找到返回空串（generate_sql 时以「基于常见业务表结构推断」提示兜底）

## 6. 阶段 5 — generating_sql（SQL 生成与三层校验）

`generate_sql`：`SQL_SYSTEM_PROMPT` + 用户 prompt，**temperature=0.0**（SQL 是确定性任务）。

prompt 注入：核心业务实体词（必须体现在 WHERE 过滤，说明书无对应字段的忽略）、schema 限定提示（`"{schema}"."表名"` 完整限定）、可用表清单（只能引用清单内表）、说明书全文、可选 `answer_sql` 历史参考（仅参考结构/口径，禁止直接套用，WHERE 必须按当前问题重新判断）。

SQL_SYSTEM_PROMPT 关键规则（影响生成质量的核心约束）：
- 表/列名与说明书完全一致；禁止 CROSS JOIN（多维度分析分别 GROUP BY）
- **文本实体匹配策略**：优先说明书「(取值:…)」标准写法精确匹配；用户口语与库值不一致时提取核心关键词 ILIKE（去掉 省/市/县/接收站/LNG 等通用词），禁止完整用户短语塞进 ILIKE；禁止从精确词派生更短关键词泛化（L485M 禁拆 L485）
- **禁止自行发明过滤条件**：WHERE 只来自用户问题或说明书标注取值
- 先判意图再定结构：总计类问题不加 GROUP BY/ORDER BY/LIMIT；排名类用 `RANK() OVER (...)` 处理并列；金额/百分比 `ROUND(x,2)`
- **比率口径**：分子分母分别独立聚合，禁止 JOIN 后直接 SUM（重复行放大）
- 说明书匹配方式标注执行：`用 = / IN`（枚举完整）、`用 LIKE`（自由文本）、日期格式标注、无效值默认排除

### 6.1 三层校验

**① 安全校验 `validate_select_sql`**（硬闸门，不过即拒绝）：
- 必须以 SELECT 开头，或 `WITH ... SELECT`（CTE，`_find_cte_end` 括号深度定位主 SELECT）
- 不含黑名单关键字 `DROP|INSERT|UPDATE|DELETE|ALTER|TRUNCATE|CREATE|GRANT|COPY|VACUUM`（ASCII-only 词边界负向断言——`\w` 会匹配中文导致注释中文漏检）
- 单语句（除末尾外无分号）；禁 `--` 与 `/* */` 注释
- 禁注入模式：`INTO OUTFILE|pg_sleep|information_schema`

**② 语义校验 `validate_sql_semantics`**：禁 CROSS JOIN；双引号数量必须偶数（防丢右引号把后续 SQL 吞入标识符——「trailing junk after numeric literal」费解错误的根因）

**③ 表存在性 `validate_sql_tables`**：`_TABLE_REF_RE` 提取 FROM/JOIN 的表引用（支持 `"schema"."table"` / `schema.table` / 裸表名 / 带引号），限定的 schema 必须一致，表必须在可用清单（裸表名按小写比较——PG 未加引号标识符折叠为小写）

②③不通过 → **带原因重生成一次**（`meta.sql_retried=true` 或 `sql_semantic_warning`），仍失败保留警告继续（语义校验是增强项不阻断）。

## 7. 阶段 6 — executing_sql（执行与重试）

`execute_query`：
- `qualify_table_names` 先修复 LLM 表名前缀幻觉（`fact_/dim_` 前缀替换回已知表名）并给裸表名加 `"schema"."table"` 限定
- `SET statement_timeout = '30s'`；`fetchmany(max_rows)`（MAX_QUERY_ROWS 默认 500）
- 列名取 `cur.description`

**执行失败**（`ask_service` 处理）：注入 PG 错误让 LLM 修复语法重试一次（`regenerate_sql_with_error`，保持查询意图不变）；成功 → 总结；仍失败 → 返回「未找到相关数据：查询未能执行（原因）」（meta `no_data` + `no_data_reason` + `sql_retried_error`）。

## 8. 证据闸门（空结果判断是否重试）

执行 0 行 ≠ 无数据——可能是用户口语化实体词与库值命名差异。

`gate_empty_result`：
1. `_extract_text_where_columns`：提取 WHERE 中与字符串字面量比较的列（排除纯数字/年份字面量、纯数字 IN 列表）
2. `_fetch_distinct_values`：`SELECT DISTINCT col FROM "schema"."table" LIMIT 50`（10s 超时，异常跳过）
3. `_has_entity_overlap`：问题的 3/4-gram 连续片段与真实取值做双向子串判断，任一片段不含通用词（省/市/县/年/月/接收站）且非纯数字 → 重叠

**有证据** → `regenerate_sql_with_values`：注入真实取值，强制只把文本匹配改为 ILIKE 核心关键词（禁止删除过滤条件返回全表），温度 0.2，`retry_model`（LLM_RETRY_MODEL）可指定；返回通过校验的新 SQL（校验失败返回 None 回退）
**无证据** → 零额外 LLM 调用，诚实返回「未找到相关数据」（meta `no_data`；发生过重试则 `sql_retried_empty=true`）

## 9. 阶段 7 — summarizing（LLM 业务化总结）

`summarize_answer`：`SUMMARY_SYSTEM_PROMPT`（「数据整理助手，不是计算器」）+ 用户 prompt（问题 + topic/来源Excel + SQL + 结果）。

结果注入：
- 行窗口 **50 行**（曾只传 10 行，组合维度截断后 LLM 加总丢数；超过 50 行明确告知省略禁止加总）
- **程序维度汇总 `compute_dimension_rollup`**：多维度组合行 → 各维度小计 + 占比 + 总计（确定性加总，LLM 只读不重算）。纯结构判断：非数值列=维度、数值列=指标；**仅 SQL 中 SUM() 聚合的列参与**（AVG/COUNT/MAX/MIN 求和无意义）；主 SELECT 用括号深度定位排除子查询/CTE；维度列 <2 或无可加指标返回 None（行为与原版一致）

**防编造规则**：数字必须直接来自查询结果；禁止计算 SQL 未返回的指标；缺失明确说「未查询/无法提供」；不出现「根据查询结果/数据来源/topic/SQL」字样。

**降级**：LLM 失败 → 结构化 JSON 兜底（question/topic/source_excel/columns/rows/sql，`meta.answer_ok=false`）。

## 10. 无数据规则（防编造闸门）

`ask_service` 层：查询结果为空（rows 空）或 SQL 执行失败时**不调用 LLM 总结**，直接返回「未找到相关数据」——只有确实查到数据才走 `summarize_answer`（防幻觉数字）。

## 11. 直连路径（dataset 指定）

- 跳过 RAG 检索 + rerank：改写保留（实体词供 SQL 过滤 + 同义词扩写辅助生成）
- `_fetch_dataset_meta` 从 `asset_datasets` 构造 best（topic/source_excel，查询失败空兜底）
- 表清单 `_tables_from_schema_json` 从 `database_schema.json` 读（表名校验不减弱）
- `locate_spec` 按 schema 直接定位说明书

## 12. 多数据集路径

判定：`dataset is None` 且 `detect_datasets(candidates)` >1 且 `_has_multi_topic_signal(question)`（和/与/及/以及/各是多少/分别 或 多问号）。

每个 schema 独立：`get_best_for_schema` 取 best → `filter_tables_for_schema` 过滤表清单（**跨数据集表名污染隔离**——酒店数据的 SQL 里不得出现网络设备的 fact_order）→ 说明书 → SQL → 执行 → 证据闸门重试。单 schema 失败仅记 warning 不影响其他。

`summarize_multi` 汇总：每 schema 展示列/行数/前 20 行 → LLM 连贯回答，prompt 强制**跨数据源隔离**（每个块来自独立数据源，禁止混用/互相引用）。**全失败** → 直接返回「未找到相关数据」。`artifacts.multi_schema=true` + `all_schemas` 标记；`meta.sql_retried_empty` 记录任一 schema 发生过重试。

## 13. 降级矩阵汇总

| 环节 | 降级行为 | 标记 |
|---|---|---|
| 改写失败 | 用原始 query | `meta.rewrite_ok=false` |
| 检索 0 命中 | 任务 failed「无相关命中」 | `meta.error` |
| rerank 失败 | 向量 top-1 | `meta.rerank_used=false` |
| 说明书缺失 | 空串，提示 LLM 按常识推断 | — |
| SQL 校验②③失败 | 带原因重生成一次；仍失败保留警告 | `meta.sql_semantic_warning` |
| 执行失败 | 注入 PG 错误修复重试一次；仍失败「未找到（查询未能执行）」 | `meta.no_data_reason` / `sql_retried_error` |
| 空结果 | 证据闸门有证据才重试；无证据诚实未找到 | `meta.sql_retried_empty` / `no_data` |
| 总结失败 | 结构化 JSON 兜底 | `meta.answer_ok=false` |
| 直连路径 | 跳过检索/rerank（省时 + 防串扰） | — |

## 14. CLI 同步模式（rag_qa.py）

`python scripts/rag_qa.py --query "哪个地区销售额最高" [--dataset uuid] [--retrieve-threshold 0.3] [--retrieve-top-k 5]`——同步执行全部 7 阶段输出 JSON。配置参数桥接 `--pg-host/--pg-port → --host/--port`。用于排障与回归验证。
