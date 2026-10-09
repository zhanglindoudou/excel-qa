# v20 通用基线 · 入库+问答全流程超详细走查

> 配套文档：qa-pipeline.md / ingest-pipeline.md（本文是对话版详解的完整版，函数/参数/温度/降级全部落到实处）
> 代码基线：main = 2b5fe48（v20 通用化基线 + 文档同步）

---

# 第一篇 入库流程（Excel → 可问数的库+知识）

编排者：`docker/backend/app/ingest_service.py::run_ingest`（async）。
以 `python3 -m scripts.<模块>` 子进程驱动 `.opencode/skills/excel-smart-qa/` 下脚本。
阶段状态写 Redis，前端 SSE 实时进度条。

```
parsing → analyzing1 → validating1 → analyzing2(四步) → validating2 → materializing → vectorizing → done
```

任一步异常 → stage=failed；finally 清临时文件。

## ① parsing — parse_excel.py（纯程序零 LLM）

格式：.xlsx openpyxl(data_only=True，图表报错降级 read_only=True)；.xls pandas+xlrd；其他 ValueError。

表头定位 `_header_heuristic`：
- 候选行 = 非空单元格≥2 且下方有数据
- 特征分 = 非空值在下方行不重复的占比 > 0.5
- 多候选按 (likeness, 数据完整性) 决胜；找不到回退第 1 行
- 空表头列命名「未命名列N」，后续禁止建模

逐列画像（后面一切类型判断的源头）：
| 字段 | 规则 |
|---|---|
| type | text/number/date/boolean/mixed/empty（单元格类型+正则） |
| samples | 前 3 非空值 |
| null_rate / unique_count / min,max | 全量统计不截断 |
| 枚举判定 | text 且 unique≤100 → enum（注入上限200）；>100 → free_text（排序取前50）；其他 skip |
| 数值单位 ⭐ | `_detect_unit_suffix`：≥90% 非空值形如「数字+后缀」且单一后缀覆盖 ≥80% 匹配值才记录（宁严勿松防编码列误判） |
| 无效值 | 仅状态类列（列名含 状态/status/阶段/审核/lifecycle…）命中否定词族（取消/作废/拒绝/canceled/deleted…）且不以 未/非/待 开头 |

层级报表（hierarchy.py，程序化不靠 LLM）：
- detect_hierarchy 识别序号列 → classify_rows 按行序推级别/父级/路径（合计行剔除）→ sum_check 上级≈叶子之和
- 草案固定两表：`{sheet}_groups`（每上级一行：id/序号/名称/层级/父级/路径+该级非空列并集）与 `{sheet}` 明细（叶子行+派生列）
- 分析2 只许填说明，改结构报 HIER_TABLE_MISSING / HIER_COL_MISMATCH / HIER_COL_EXTRA

产物：work/{uuid}/结构描述.json

## ② analyzing1 — LLM 业务理解

prompt = 分析1.prompt.md + 结构描述JSON + 双字段标识上下文（uuid程序名+中文名展示名）+ jsonschema 提示 + EXTRA_RULES。
产出：业务理解、字段语义、候选逻辑模型、数据处理方案。

程序容错 `_repair_analysis1`：
1. JSON 截断修复（字符串状态机+括号栈补 " 与 } ]）后重验
2. 业务理解 dict → 拼字符串
3. 清洗规则参数缺字段/说明补齐；逗号顿号列表拆多条

## ③ validating1 — 逻辑校验+修正循环

validate_logical.py 错误码全集：
| 码 | severity | 内容 |
|---|---|---|
| UNKNOWN_COLUMN | error | 引用不存在源列 |
| TYPE_MISMATCH | error | 类型建议与结构推断不兼容（白名单 number↔integer/decimal、date↔datetime） |
| UNKNOWN_SHEET / ENUM_NOT_IN_DATA | warning | Sheet不存在 / 枚举值不在samples |
| UNKNOWN_SOURCE | error | 候选表字段引用不存在源列 |
| PK_NOT_UNIQUE | error | 主键唯一值数 < 有效行数 |
| UNKNOWN_TABLE | error | 表关系引用不存在的表 |
| RULE_NOT_WHITELIST | error | 清洗规则不在 trim/date_format/currency_unify/percent_convert/empty_policy/unit_unify/enum_map |
| UNKNOWN_CLEAN_FIELD | error | 清洗规则作用列不存在 |
| NO_BASIS_INFERENCE | error | 推断性措辞（推算/估计/趋势外推）未显式标注 |

不过 → 修正 prompt 重写，循环 ≤ FIX_MAX_ROUNDS(3)。

## ④ analyzing2 — 四步串行深度建模

严格串行，每步「生成→validate_analysis2_parts→修正循环」通过才进下一步；
前序产出注入下一步 prompt（"上一步已确认产出"段）防幻觉。

```
structure → fields → schema → chunks
（chunks 不依赖前序产出，只看原始结构+分析1，保纯净性）
```

各步要点：
- structure：说明书骨架六章节（整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理），缺任一 MISSING_SECTION
- fields：字段说明+用户说法映射（每字段≥3 说法，否则 FEW_ALIASES）+指标计算规则+时间字段+业务词映射+SQL规则
- schema：一 Sheet 一表、禁 dim/fact 前缀、主键 0/1 个、英文小写下划线、年份字段 y2023；VARCHAR缺长度回退 VARCHAR(255)、DECIMAL 回退 DECIMAL(18,2) 记警告；_safe_identifier 防注入
- chunks：问题-线索式内容、实体词前置密度过半、6-10 条、每条 2-3 个「可回答问题」；纯净性硬约束（CHUNK_SCHEMA_DETAIL：不得含 CREATE TABLE/主键/VARCHAR/schema 术语）；注入 build_entity_vocab 真实实体词表（类型信号+统计信号+值形态三重筛）

merge + render：
- merge_analysis2.py 合成 analysis2.json（数据库说明书=structure+fields、检索Chunk、schema与入库材料、处理说明），jsonschema 自检，失败带错重写 fields ≤3 轮
- 英文键假通过防护：_EN_CN_KEY_MAP 映射提示
- render_assets.py 确定性渲染产物：

| 产物 | 用途 |
|---|---|
| database-spec.md | 13 章节双语说明书——问答侧 P1-P4 与 SQL prompt 的唯一知识源 |
| database_schema.json | 建表语句+列定义+表关系（问答侧表白名单/列校验用） |
| database_metadata.json | LLM 版说明书 |
| assets-index.json | dataset_id/来源Excel/说明书/chunks 对应索引 |
| chunks/{topic}/chunk.json | 检索单元 |
| 校验报告.md / 处理报告.md | 过程记录 |

⭐ v20 类型感知标注（本次根因修复）：
`_build_field_annotations` 把 analysis2 tables.columns.字段类型 以 `_入库类型` 并入字段画像；
`_field_annotation` 对带「数值单位」的列分叉：
| 实际 DDL | spec 标注 |
|---|---|
| DECIMAL/NUMERIC/INT/FLOAT/DOUBLE | 「本列在库中已按数值存储（{ddl}），单位已在入库时剥离，直接用裸列，禁止 CAST/REGEXP_REPLACE 包装」 |
| VARCHAR/TEXT | 「带单位数值列…需先 CAST(REGEXP_REPLACE(...)) 剥单位」（原指引） |

旧版不分叉：对 numeric 列也喊剥单位 → PG 函数签名错误。这是 travel 库一批题的根因。

## ⑤ validating2 — 资产一致性校验

validate_assets.py 主要错误码：
| 码 | severity | 内容 |
|---|---|---|
| SPEC_FIELD_UNKNOWN / METRIC_UNKNOWN_FIELD | error | 说明书字段/指标涉及字段不在确认逻辑模型 |
| RELATION_TABLE_UNKNOWN / RELATION_INCONSISTENT | error | 表关系引用越界 / 说明书↔schema 双向不一致 |
| CHUNK_TOPIC_MISMATCH / CHUNK_SPEC_LINK | error | chunk topic 不在分析2 / 关联说明书字段错误 |
| CHUNK_SCHEMA_DETAIL | error | chunk 纯净性破坏 |
| CONSTRAINT_INVALID | warning | 长度/精度非正整数、索引非法 |
| ENUM_NOT_DOCUMENTED | warning | 枚举值提及不足一半 |
| STAT_TIME_MISSING / STAT_SCOPE_MISSING | warning | 指标缺时间范围/口径范围 |
| STAT_UNIT_MISSING | error/warning | 额/收入/成本/利润/费用/值/金额 类缺单位=error；率/比/指数/倍数豁免 |

领域线索自适应 `_extract_domain_hints`：从列名括号后缀（金额(万元)→万元）提取单位/时间粒度/维度，不硬编码领域词。

三级兜底 `_programmatic_fallback`（最后一轮失败后）：
1. _strip_table_prefixes 剥指标「涉及字段」表名前缀 → 重 merge
2. _repair_stat_units 注入单位（分析1语义→列名后缀→「待确认」占位）
3. 重渲染重校验，error=0 即过

再失败 → opencode 深度诊断（qa-opencode:4096：POST /session → message 发诊断 prompt（禁含 shell 命令，容器无 python）→ 解析多版本响应格式 → 写回 → 后端重验）。全失败 → RuntimeError 任务 failed。

## ⑥ materializing — 落库三件套（materialize.py 串行）

load_to_db.py（PG 路径）：
1. ensure_database 自动建库 → `CREATE SCHEMA IF NOT EXISTS "{uuid}"`（dataset_id 即 PG schema 名，多数据集隔离）
2. ⭐ `_demote_nonunique_constraints`：主键/UNIQUE 列真实数据不唯一或含 NULL → 静默去掉该约束（LLM 常把名称列标主键，重复即整批 duplicate key 中止；列定义保留只去约束）
3. DROP TABLE IF EXISTS → CREATE（qualify_create_sql 加 schema 限定+列双引号）→ executemany 批量 INSERT → 回读 COUNT → load-stats.json
4. ⭐ 值适配 `_adapt_value`：空→None；VARCHAR strip；数字→str；DECIMAL/INT 强转失败 → **前导数字提取** `^\s*(-?\d+(\.\d+)?)`（'30度'→30、'10万'→10、'3.5千米'→3.5）；无前导数字→None
5. 行清洗 `_read_table_rows`：汇总行剔除（合计/总计/Grand Total/—）、装饰行（有效值<2）跳过、合并单元格向下填充（last_vals 继承上方分组值）
6. unpivot：宽表年份列转长表；LLM 未写指令时 `_auto_detect_unpivot` 兜底（多字段同源列+表头含 1900-2100 年份列）
7. 层级 sheet：遍历 hierarchy 列表两表分流装载（层级表=上级行，明细表=叶子行）

upload_assets.py：资产目录递归上传 MinIO `bucket/{uuid}/{相对路径}`，输出 minio-objects.json。
save_relationships.py：单事务先删后插 4 张元数据表 asset_datasets / asset_tables / asset_files / asset_chunks。

## ⑦ vectorizing — vectorize_chunks.py

表 `public.asset_chunk_vectors`：
```
id BIGSERIAL PK, dataset_id, topic, chunk_id, content,
embedding vector(1024), tables JSONB, files JSONB,
source_excel, answer_sql TEXT, raw JSONB,
UNIQUE(dataset_id, topic, chunk_id)
```
- embedding 文本 = `topic + " " + content + "。可回答的问题：q1；q2；q3"`（最多3条，显著提升召回）
- 模型 Qwen3-Embedding-0.6B-Q8_0，dim 1024，输入截 MAX_EMBED_CHARS=300
- **先删后插但只删 Excel chunk**（`answer_sql IS NULL OR ''`）——人工知识行永不被重入库冲掉

## 清理与续跑

- 成功：删 work/{uuid} + 原始 excel（数据已在 PG/MinIO）
- 失败：删 work + 不完整资产，保留 excel 供重试
- 全链路幂等：DROP→CREATE、先删后插、MinIO 同名覆盖；`materialize.py --only load|upload|relations` 部分重跑

---

# 第二篇 问答流程（问题 → 答案）

编排：`ask_service.run_ask`（daemon 线程）+ skill `rag_pipeline.py`。
分层铁律：后端薄编排（任务/路由/SSE/配置），业务全在 excel-smart-qa-search skill。
skill 被当库 import（sys.path.insert），`patch_skill_llm()` 把裸 urllib call_chat 换成 Bearer+3次退避重试版（幂等标志）。
双状态源：skill 进程内 rag_task_store（中间态真落点，meta__/artifacts__ 扁平语法）+ `_mirror_loop` 每 0.5s 镜像进 Redis TaskStore（TTL 7天，对外查询/SSE）。
注意：TaskStore.update 的 meta/artifacts 是**整体替换**语义，写侧须一次合并全部标记。

```
rewrite → retrieve(双路+RRF top5) → rerank(top1) → locate_spec
→ generate_candidates(多候选) → deterministic_fix → execute
→ 空结果闸门 / 执行错误重试 → summarize
```

分支点：dataset 显式 → 直连路径（跳检索/rerank，保留改写）；dataset 空 → RAG 路径。
多数据集路径条件：detect_datasets>1 且 问题含多主题信号（和/与/及/分别/各是多少/≥2问号）且 rewrite_ok。

## 1 rewrite（temp 0.1）

REWRITE_SYSTEM_PROMPT → JSON `{query: 40-120字中文检索描述, entities:[...]}`。
- entities 只收业务专有词（产品/行业/机构/数据集主题词），排除指标词（收入/毛利）、时间词、通用维度词（地区/客户）、动作词
- **否定与数值条件在 query 中原样保留**（下游 NOT IN 靠它）
- 消费点：检索、实体闸门、SQL prompt 强制 WHERE 段、空结果闸门
- 关键差异：**改写文本喂检索/闸门/重试；SQL 生成与总结用原始问题**
- 降级：非JSON→整段文本空实体；失败→原文+rewrite_ok=false（并禁用多数据集路径），不中断

## 2 retrieve_top5（双路+RRF）

向量路（vector_search_core.search）：
- call_embedding（OpenAI 兼容 /v1/embeddings，30s 超时，输入截 300 字）
- pgvector：`1-(embedding <=> q) AS similarity`，dataset 可选限定，is_active=TRUE，similarity<0.45 丢弃，距离升序 LIMIT max(top_k*2,10)
- 快照回溯 _resolve_trace：行内 tables/files/source_excel 空则 JOIN 元数据表补
- 服务挂→该路空（关键词路独活）

关键词路 keyword_retrieve：
- extract_keyword_terms：去年份前缀 ^(19|20)\d{2}[年月份]* → 实体词最长优先 → 4/3/2 字滑窗剔 ~50 中文停用词，≤12 词
- `content ILIKE '%词%'` OR 查询，hit_count DESC + length(content) 排序
- 失败静默

RRF 融合：`1/(60+rank)` 累加降序，去重键 (dataset_id, topic) 保首个完整（向量路优先）。top5。两路全空 → RuntimeError 任务 failed。

实体闸门 filter_candidates_by_entity_gate（宁松勿误删）：
1. entities 空 → 不拦
2. 候选 ≤1 个数据集 → 不拦
3. 跨数据集 → 只留 content 命中≥1 实体词（子串）的候选
4. 全滤空 → 回退原候选
实测偏「记录器」而非硬门（局限 A2）。历史坑：run_ask 必须 create_task，否则 entities 读不到整链失效。

## 3 rerank_top1（bge-reranker-v2-m3，RERANK_TOP_K=1）

- rerank_client.rerank(query=rewritten, documents=[候选content])；TEI 请求体 "texts" 字段；响应兼容 TEI 裸数组 / Jina results；score 兼容 relevance_score/score
- **只取 top-1**：spec 定位、表清单、参考 SQL 全押这一条 chunk（最大单点风险 A1）
- 任意失败 → 向量 top-1（rerank_used=false），不中断

## 4 locate_spec + load_table_columns

- spec 读取顺序：MinIO `{bucket}/{ds}/database-spec.md` → skill根 `data/{ds}/` → `data/{来源excel名去扩展名}/`
- **schema 作用域偏好**：candidates 里优先选 dataset_id==schema 的候选来定位（c[0] 可能是别的数据集，拿错说明书=引用不存在的表）
- 找不到返回 "" → prompt 落「未找到说明书请凭常识推断」（静默降级 B5）
- load_table_columns：database_schema.json → {表:[列]} map；失败 None → 列校验跳过

## 5 generate_candidates 多候选架构（生产默认；QA_MULTI_CANDIDATE=0 回退 v8 单候选）

### 5a route_difficulty（纯规则零 LLM，宁松勿紧）
| 规则 | 触发条件 |
|---|---|
| R1 聚合比较 | 聚合词(平均/最多/总和…) × 比较词(小于/高于/不超过/等于…) |
| R2 跨表实体 | 问题说法词命中说明书 ≥2 张表（_route_spec_tables，≥2字词才算） |
| R3 Top-N 排除 | (不属于/其他/除了/之外) × (最多/最少/最短/最长/最大/最小) |
| R4 双数值 | ≥2 阿拉伯数字，或 阿拉伯×汉字数字混用，或 ≥2 汉字数字 |
| R6 记录型子查询 | 有记录/没有记录/融资历史… |
任一命中 = hard。误判简单题为 hard 只浪费 2 次 LLM，不会答错。

### 5b 三条候选风格（_CANDIDATE_STYLES）
| tag | system prompt | temp | env |
|---|---|---|---|
| A default | SQL_SYSTEM_PROMPT | 0.0 | SQL_TEMPERATURE |
| B reason | 规则1改为「先 ≤80 字推理（目标表/口径/过滤值/聚合排序结构），用 <|im_end|> 分隔，最后一行只输出一条 SELECT」 | 0.2 | QA_CANDIDATE_B_TEMP |
| C diverse | 同 A 的 prompt | 0.7 | QA_CANDIDATE_C_TEMP |

调度 while 循环：难题跑满 3 条；简单题首条有数据即 break；首条空结果 B/C 自动变 empty-fallback（总数≤3）。开关关闭只跑 A 一条无兜底。

### 5c 每条候选的四道关
1. `_generate_one_sql`：组 prompt（见 5d）→ LLM → `_extract_candidate_sql` 提取：去 fence → 含 <|im_end|> 取其尾 → 找所有行首 WITH/SELECT 切点 → **逐字符括号深度扫描**（跳过 ' 字符串与 " 标识符）只认 depth-0 顶层切点 → CTE「WITH…最终SELECT」一体保留改从 WITH 切。修 v9 把多行子查询从内层切残的 bug
2. `explain_check`（admit-or-abort）：psycopg 新连接 statement_timeout=3s → `EXPLAIN {sql}`；编译失败（列/表不存在、类型错）直接剔；**任何异常/超时反而放行？否——EXPLAIN 失败=剔除，只有 pg_params 缺失才放行**。零执行成本抓语法/类型错
3. execute_query 试执行（异常剔，记 exec 错）
4. 存活者进分组

### 5d SQL 生成 user prompt 组装顺序（v8/v9 共用）
1. `用户问题：{原问题}`
2. 实体词强制段（entities 非空）：核心业务实体词必须用说明书字段/取值做 WHERE（如 product_category='网络设备'）；说明书找不到的忽略（可能属别的库）
3. ⭐ gather_value_hints 真实取值注入（仅 pg_params 存在时）：探测目标列=说明书「用户说法」命中问题词/实体词、且说明书**未标完整枚举**、表/列在白名单的 (表,列)；每列 `SELECT DISTINCT ... LIMIT 20`，最多 8 列，毫秒级；说明书已给全枚举的列跳过（规则8a 已强制精确匹配）；异常静默 {}。修「说明书快照过期→WHERE 拿过期值→0 行」
4. schema 限定段：引用表务必 "{schema}"."表名"
5. 表白名单段：只能引用清单内表名
6. 说明书全文（或"未找到凭常识推断"）
7. 历史参考 SQL 段（best.answer_sql 非空，即命中 manual-qa 人工知识 chunk）：「人工验证过仅供参考禁直接套用」+ 三规则（仅参考结构/口径；表列名以说明书为准；WHERE 按当前问题重判禁照抄旧过滤值）

### 5e SQL_SYSTEM_PROMPT 核心规则（17 条摘要）
1 只输出一条 SELECT 无解释无 Markdown ｜ 2 表列名与说明书一致，JOIN 关联键必须用《表关系》标注的 表A.列X=表B.列Y ｜ 3 聚合必带 GROUP BY ｜ 4 必要时 LIMIT ｜ 5 无写操作 ｜ 6 WHERE/ORDER BY 列与问题指标严格一致，禁 total_xxx 替代子类 ｜ 7 禁 CROSS JOIN ｜ 8 文本匹配策略（标准值=/IN；说法不一致提核心词 ILIKE 禁整短语塞；仅展示前N一律 ILIKE；无效值默认排除；禁派生泛化 L485M≠L485；禁自发明过滤条件）｜ 9 先判意图（是多少→纯 SUM 无 GROUP/LIMIT；排名→GROUP+ORDER+LIMIT）｜ 10 ROUND(x,2) ｜ 11 前N排名 RANK() OVER+外层 rank<=N 保并列 ｜ 12 禁 fact_/dim_ 前缀 ｜ 13 比率分子分母独立聚合禁 JOIN 后直接 SUM ｜ 14 维度词是 GROUP BY 维度不得写成 WHERE ｜ 15 ⭐ 列实际存储类型三分法（numeric 裸列禁 CAST 包装／带单位文本列 CAST(REGEXP_REPLACE) 剥单位／未标注禁数值 CAST 且禁自创 1=0 删条件取巧）｜ 16 否定语义 NOT IN/NOT EXISTS/双重否定逐层保留 ｜ 附 层级路径列用法（精确 = 路径 vs LIKE '父/%' 含子级；组名不在明细名称列；只聚明细表）

### 5f 结果分组与决胜
- `result_signature`：列 multiset（小写 trim）+ 每行 cell 归一后排序的 row multiset → sha256[:32]；列序行序无关；空结果统一 "__empty__"
- 只剩一组 → 直接胜出免裁判
- 多组 → `pick_winner_by_judge` 单败淘汰：tag 字典序，champ 逐个迎战，`_judge_pair`（裁判 prompt：看行内容/数值/结构不看格式，都对了或都错了答平，只输出 A/B/平，temp 0，JUDGE_TIMEOUT=30s）；B 胜换位；异常保留 champ

### 5g winner 确定性纠错（§7.6，v20 通用版）
`_deterministic_sql_fix(question, winner_sql, spec_content)`，四条原则规则按序，全吃 spec，spec 缺失一律 no-op：
| 规则 | gate | 重写 |
|---|---|---|
| P1 caliber | spec《指标计算规则》指标名+极值词+维度同义+排序键是裸别名 | ORDER BY <spec公式> <方向> |
| P2 tiebreak | 裸单键 ORDER BY 别名 DIR LIMIT n（无 WHERE/DISTINCT/COLLATE，GROUP BY 单列） | 追加 `, 分组列 COLLATE "C" DIR` |
| P3 invest_unit | spec 声明单位 万/亿 + 问题含万/亿 + 字面量带单位后缀 | '1000万'→'10000000'（保持文本形态） |
| P4 notin_inner | 「不属于E…最多/最少…」+ 内层单 SELECT 裸 GROUP BY + E 能在 spec 表清单/业务词映射解析成表 | 内层 COUNT(*) DIR, 分组列 COLLATE "C" DIR LIMIT 2 |
命中 → 重写并重执；重执异常只 warning **保留原 winner**（纠错不会反而丢答案）。
v18 遗留 8 条问题子串+表名焊死规则已全部移除（archive/v7-v18-specific 分支可见）。

### 5h 候选全灭
raise `_CandidatesError(mode, last_sql)`：mode=exec（至少一条到过执行）/ gen（生成链全灭）。
backend 兜底：不管 mode，留有 last_sql → `regenerate_sql_with_error` 重生一次（v11 链，能力不因候选制丢失）。

## 6 execute_query

- 前置 qualify_table_names：修 fact_/dim_ 前缀幻觉 → 已知表名；裸表名 → "schema"."table"（lookbehind 防误伤别名/字符串/中文）
- psycopg.connect 每次新建（无池化），autocommit，statement_timeout 30s，fetchmany(MAX_QUERY_ROWS=500)
- psycopg.Error → 上层走错误重试；0 行正常返回路由到空结果闸门

## 7 两条重试链（单数据集路径各一次）

### 7.1 执行失败重试 regenerate_sql_with_error（P1-8 按错误类型路由）
- `_classify_exec_error`（错误文本小写匹配）：syntax（syntax error/unterminated/trailing junk/at or near…）→ 只修语法保意图；type（operator does not exist/cannot be cast/character varying/numeric…）→ 追加类型/单位指引（对照说明书核对该列实际存储类型；带单位文本列 CAST 剥单位；允许调列保持意图）；other → 两套都给
- 注入：错误前 500 字 + 出错 SQL 全文；temp 0.2 + LLM_RETRY_MODEL（空=主模型）
- 新 SQL 过 validate_select_sql + tables + columns 三道（语义校验不在重试链，与主路径不完全一致）
- 成功 → sql_retried_error=true 正常总结；仍失败 → 「未找到相关数据：查询未能执行（前200字）」no_data+no_data_reason

### 7.2 空结果证据闸门 gate_empty_result
设计：0 行 ≠ 无数据，可能是口语与库值命名差异；**查到"命名差异证据"才花一次 LLM**。
1. `_extract_text_where_columns(sql)`：正则提 WHERE body 中与字符串字面量比较（=/IN/ILIKE/LIKE）的列；纯数字/年份字面量排除
2. `_fetch_distinct_values(col, limit=50)`：DISTINCT 非空值（connect/statement timeout 10s）；只查 tables[0] 一张表（JOIN 其他表的列取不到证据，局限 C1）
3. `_has_entity_overlap(question, values, min_span=3)`：问题 3/4-gram 片段剔通用词（省/市/县/年/月/接收站）与纯数字，任一片段是某真实取值子串 → 有重叠
4. 有重叠 → `regenerate_sql_with_values`：注入各列「真实取值(可能不全)」清单，强制**只把文本匹配条件改 ILIKE 核心关键词，其余 WHERE 原样保留禁删条件**；temp 0.2；过三道校验
5. 无重叠 → 零额外 LLM，诚实「未找到相关数据」
收口 meta 一次写全：no_data +（重试过则 sql_retried_empty=true）

## 8 summarize_answer（temp 0.3）

SUMMARY_SYSTEM_PROMPT「数据整理助手，不是计算器」7 条：
只输出业务回答（无 SQL/来源/topic/文件名）；金额千分位 2 位小数、百分比 2 位；**禁自算 SQL 未返回的指标**（要什么就在 SQL 里查什么，表述层只做格式化 1746468.21→174.65万元）；不编造，缺的指标说「未查询/无法提供」；空结果直说未找到；不出现「根据查询结果/数据来源」字样；优先引用程序汇总数字。

- 数据窗口：rows 最多 **50 行** JSON 注入（历史坑：10 行时组合维度第 11+ 行漏加总），超 50 声明「仅展示前50」
- `compute_dimension_rollup(columns, rows, sql)`：多维 GROUP BY → 各维小计+占比+总计文本。算法：① 值全可转 float 的列=指标，其余=维度；维度<2 或无指标 → None ② 从 SQL 主 SELECT（depth-0）识别 **SUM() 别名列**（处理 ROUND(SUM()) 包裹/引号别名）——只有 SUM 列参与加总（AVG/COUNT/MAX 求和无意义）③ 逐维分组求和+占比+总计。注入标注「程序计算可直接引用禁重算」
- 降级：任意异常 → 结构化 JSON 答案（question/topic/columns/rows/sql），stage=done 但 answer_ok=false

多数据集 summarize_multi：每 schema 块前 20 行；prompt 强制跨源隔离禁混用数字；temp 0.7（偏高项 D2）；失败降级各源原始拼接文本；展示面只取第一源的 sql/cols/rows；多数据集路径**没有执行失败重试**（异常直接记 warning 由汇总呈现）。

## 9 直连路径（dataset 显式指定）

保留改写（entities 供 SQL 强制过滤段）；跳检索/rerank（省时+杜绝跨库串扰）。
best=_fetch_dataset_meta 查 asset_datasets 构造显示信息；all_tables=_tables_from_schema_json 读 schema json 表清单（缺失→表校验弱化直通）。
其余（spec 直定/generate/执行/两重试链/总结）与单数据集一致。
注意：直连路径**无 answer_sql 参考**（人工知识只在检索路径的 manual-qa chunk 生效）。

## 10 任务存储与事件

- Key：`ask:{tid}`（全记录 JSON TTL 7天）+ `task_index:{tid}`；入库 `ingest:{tid}`
- update 的 meta/artifacts **整体替换**
- 广播 PUBLISH qa:tasks；sse_stream 是轮询封装（0.5s 读 store.get，stage 变化才推 event:stage，done/failed 推 event:done 结束；timeout 600s）
- 僵尸清扫 sweep_stale（30s 节流；running/pending 超 1800s 无 updated_at → failed）；sweep_after_restart 启动清在途
- 前端双通道：EventSource + 5s 轮询兜底，finish() 幂等收口

## 11 知识库闭环（save_knowledge）

前端「存入知识库」→ POST /api/ask/{tid}/knowledge：
校验（sql/dataset_id/question 非空 + validate_select_sql）→
INSERT asset_chunk_vectors(topic=原始问题, chunk_id='manual-qa', embedding=问题向量, answer_sql=任务SQL, tables/source_excel/raw) ON CONFLICT DO UPDATE（同题重存=更新 SQL）。
闭环生效：后续相似问题向量命中该 chunk → best.answer_sql 非空 → §5d 第7段历史参考 SQL 注入。
**人工纠错→保存→同类题少犯错，是目前唯一的经验积累机制。**

---

# 第三篇 全局参数速查

| 环节 | 参数 | 值 |
|---|---|---|
| 改写 | temperature | 0.1 |
| 向量 | 阈值 / vec_limit / 截断 | 0.45 / max(k*2,10) / 300 字 |
| RRF | k | 60 |
| rerank | 模型 / TOP_K | bge-reranker-v2-m3-q8_0 / 1 |
| 候选 | A/B/C temp | 0.0 / 0.2 / 0.7（env 可调） |
| EXPLAIN | timeout | 3s admit-or-abort |
| 裁判 | temp / timeout | 0 / 30s |
| 执行 | statement_timeout / fetch | 30s / 500 行 |
| 重试 | temp / model | 0.2 / LLM_RETRY_MODEL 或主模型 |
| 总结 | temp / 行窗口 | 0.3（multi 0.7）/ 50 行（multi 20/源） |
| 任务 | TTL / 僵尸阈值 | 7 天 / 1800s |
| 回退开关 | 多候选 | QA_MULTI_CANDIDATE=0 |

# 第四篇 已知局限（提分方向）

| 域 | 编号 | 局限 | 影响 |
|---|---|---|---|
| 检索 | A1 | rerank 只取 top-1，spec/参考SQL 单点押注 | spec 拿错全盘错 |
| 检索 | A2 | 实体闸门跨库回退≈不拦 | 跨数据集串扰 |
| 检索 | A3 | embedding 截 300 字，长 chunk 尾部不参与向量 | 语义召回损失 |
| SQL | B2 | 生成看不到真实样本值（gather_value_hints 只覆盖命中列） | WHERE 命中靠运气 |
| SQL | B3 | HAVING/WHERE、比率口径靠 prompt 无结构强制 | 结果错误主力 |
| SQL | B5 | spec 找不到静默"凭常识推断" | 无声退化 |
| 闸门 | C1 | DISTINCT 只查 tables[0]，JOIN 列无证据 | 空结果重试盲区 |
| 总结 | D2 | multi temp 0.7 偏高 | 汇总漂移 |
| 工程 | E | 每查询新建 PG 连接无池化；无并发上限 | 规模化瓶颈 |
| 噪声 | — | 同题多次生成 winner 不同（~34-38/50 题），judge ±3-5 题摆动 | 评测方差主因 |

当前真实水位：DuSQL 50 题 **~64%**（波动 62~72%）。三大提分杠杆：
1. spec 质量喂准（P1 链路已通，入库时《指标计算规则》写得越好越准）
2. 压 winner 选择方差（候选一致性/多数投票增强）
3. manual-qa 人工知识闭环逐题积累
