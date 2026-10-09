# 入库管线详解

入库由 `docker/backend/app/ingest_service.py::run_ingest`（async）编排，以 `python3 -m scripts.<模块>` 子进程方式驱动 `.opencode/skills/excel-smart-qa/` 下的脚本。阶段状态同步 Redis（前端 SSE 实时展示进度条）。

## 1. 阶段总览

```
parsing → analyzing1 → validating1 → analyzing2 → validating2 → materializing → vectorizing → done
```

每个阶段开始时 `store.update(task_id, stage=...)`；任一步异常 → `stage=failed, status=error, error=...`；finally 清理临时文件。

## 2. 阶段 1 — parsing（结构解析）

`scripts.parse_excel.py`，纯程序、零 LLM、只做客观提取。

- **格式支持**：`.xlsx` 用 openpyxl（`data_only=True`，图表/条件格式致读取失败时降级 `read_only=True`）；`.xls` 用 pandas `read_excel(engine="xlrd")`（xlrd 2.x 无格式信息，merged_cells 留空）；其他扩展名抛 `ValueError`
- **输出** `work/{uuid}/结构描述.json`：

```json
{
  "file": {"path": "...", "name": "原始文件名.xlsx"},
  "sheets": [{
    "name": "Sheet名", "header_row": 4, "header_candidates": [2, 4],
    "columns": [{"name": "列名", "col_idx": 0}],
    "data_range": {"start_row": 1, "end_row": 384, "start_col": 1, "end_col": 20},
    "merged_cells": [[1, 1, 2, 1]],
    "fields": {"列名": {画像}}
  }],
  "total_rows": 384
}
```

- **字段画像 fields profile**：`type`（text/number/date/boolean/mixed/empty，按单元格类型 + 正则推断）、`samples`（前 3 非空值）、`null_rate`、`unique_count`（不截断）、`min/max`（数值列）、`枚举判定`（text 且 unique≤100 → enum；text 且 >100 → free_text；其他 → skip）、`数值单位`（`_detect_unit_suffix`：≥90% 非空值形如「数字+单位后缀」且单一后缀覆盖 ≥80% 匹配值 → 记统一后缀，宁严勿松防误判编码列）、`含空值`、`枚举值`（enum 完整注入上限 200；free_text 排序后前 50）、`无效值`（仅**状态类枚举列**——列名含 状态/status/阶段/phase/审核/审批/生命周期/lifecycle——值命中否定词族 取消/删除/作废/失效/失败/拒绝/退货/撤销/拒付/吊销/注销/canceled/deleted/invalid/failed/returned/void/rejected 且不以 未/非/待/在 开头；背景是「质量问题退货」备注列误判教训）

- **表头检测**（`_header_heuristic`）：候选行 = 非空单元格 ≥2 且下方有数据且「表头特征分」>0.5（特征分 = 非空值中在下方行不重复的占比）；多候选按 `(likeness, 数据完整性)` 决胜；找不到回退第 1 行
- **未命名列**：表头空单元格命名为 `未命名列{列号}`（辅助说明区占位，后续分析禁止建模）

## 3. 阶段 2 — analyzing1（LLM 业务分析）

prompt 组装（`ingest_service.py`）：`分析1.prompt.md` 模板替换 `{结构描述 JSON}` + 双字段标识上下文 + jsonschema 结构提示 + `_ANALYSIS1_EXTRA_RULES` + JSON 输出指令。

**程序化容错 `_repair_analysis1`**（LLM 输出修复，减少修正轮次）：
1. **截断修复** `_repair_truncated_json`：正向扫描维护字符串状态与括号栈，字符串未闭合补 `"`，括号未闭合按栈补全；修复后再次 `json.load` 验证
2. 业务理解 dict → 拼接所有值为字符串
3. `数据处理方案[].参数`：缺「字段」用目标字段名补、缺「说明」用规则名补；字段为逗号/顿号分隔字符串或列表 → 拆成多条规则

## 4. 阶段 3 — validating1（逻辑校验 + 修正循环）

`_fix_loop`（详见 §8）驱动 `scripts.validate_logical.py`（结构描述 + analysis1 → 错误清单），jsonschema 前置校验（`templates/schema_analysis1.json`）。

### 4.1 错误码全集（validate_logical）

| 错误码 | severity | 校验内容 |
|---|---|---|
| `UNKNOWN_COLUMN` | error | 字段语义引用不存在的源列 |
| `TYPE_MISMATCH` | error | 字段类型建议与结构推断不兼容（家族白名单 number↔integer/decimal、date↔datetime） |
| `UNKNOWN_SHEET` | warning | 来源Sheet 不存在 |
| `ENUM_NOT_IN_DATA` | warning | 枚举取值不在列实际 samples 中 |
| `UNKNOWN_SOURCE` | error | 候选表字段引用不存在的源列 |
| `PK_NOT_UNIQUE` | error | 主键列唯一值数 < 有效数据行数 |
| `UNKNOWN_TABLE` | error | 表关系引用不存在的表 |
| `RULE_NOT_WHITELIST` | error | 清洗规则不在白名单（trim/date_format/currency_unify/percent_convert/empty_policy/unit_unify/enum_map） |
| `UNKNOWN_CLEAN_FIELD` | error | 清洗规则作用列不存在 |
| `NO_BASIS_INFERENCE` | error | 业务含义含推断性关键词（推算/估计/假设/趋势外推/推测）但未在「无依据推断说明」标注 |

引用闭合基准：列名集合 = 结构描述全部列 + 表头确认「列名修正」的修正后列名（`_header_fix_map` 映射回原列名取统计）。

## 5. 阶段 4 — analyzing2（LLM 深度建模四步）

`_run_analysis2`，严格串行，每步「生成 → `validate_analysis2_parts` 校验 → 修正循环」通过后才进入下一步：

```
structure（结构骨架）→ fields（字段细节）→ schema（schema 与入库材料）→ chunks（检索 Chunk）
```

数据依赖：fields 依赖 structure、schema 依赖 fields、**chunks 不依赖前序产出**（只参考原始结构描述 + 分析1，保证纯净性）。每步通过后把产出注入下一步 prompt（「上一步的已确认产出」段），防止 LLM 幻觉。

prompt 注入内容：
- 全部步骤：双字段标识上下文 + `_ANALYSIS2_TABLE_RULES`（表名/字段名与 analysis1 完全一致、禁 dim/fact 前缀单 Sheet 单表、主键 0/1 个、源列纯 Excel 列名、字段引用纯字段名）
- chunks 步骤：**业务上下文**（`build_chunk_business_context`：分析1 业务理解 + Sheet 名 + 中文列名，不含表名/字段名——chunk 只做语义匹配但 LLM 必须知道数据域，防止凭空瞎猜）+ **真实业务实体词表**（`build_entity_vocab`：类型驱动 + 统计驱动提取实体枚举列，见下）+ 纯净性指令

### 实体词表提取（build_entity_vocab）

判断一列是否为「业务实体枚举列」（产品名/客户名/区域/渠道/状态）：
1. 类型信号：number/date/empty → 非实体
2. 统计信号：枚举为空 / 唯一值 ≥ 总行数（流水号）/ unique>200（自由文本）→ 非实体
3. 值信号：枚举值中超 30% 为业务字符串才保留（排除纯数字、≥4 位数字开头、编码模式 `^[A-Za-z]{1,3}[-_]\d{2,}$`）
4. 名称信号：`未命名列` 排除
5. 辅助 Sheet 黑名单：`数据说明/汇总看板/校验看板/测试问题/字段说明`

### part 校验错误码（validate_analysis2_parts）

| part | 错误码 |
|---|---|
| structure | `MISSING_SECTION`（缺 整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理 任一章节） |
| fields | `MISSING_SECTION`、`UNKNOWN_FIELD`（字段不在 analysis1 逻辑模型）、`FEW_ALIASES`（用户说法 <3 个） |
| schema | `CONSTRAINT_INVALID`（约束非正整数/索引非法，warning）、`CONSTRAINT_NULL`（长度/精度/标度为 null）、`UNKNOWN_SOURCE`（源列不在结构描述） |
| chunks | `CHUNK_SCHEMA_DETAIL`（纯净性，内容含 schema 术语）、`EMPTY_TOPIC`、`EMPTY_ANSWERABLE`（「可回答问题」必填——会拼进 embedding 文本提升命中） |

**part 级程序化兜底**（修正超限后）：
- chunks：`_repair_chunks_purity` 机械清除 schema 术语（精确词组正则 `字段说明|表名|建表|主键|CREATE TABLE…` + 英文下划线标识符泄漏 `dim_hotel`，避免误删正常文本「市场字段预期」）
- fields：`_repair_fields_unknown` 把 LLM 简化字段名按子串包含/去下划线映射回 analysis1 真实字段名（唯一匹配才改，歧义不动）

### merge 与渲染

- `merge_analysis2.py`：合并四 part → `analysis2.json`（`数据库说明书` = structure+fields 合并、`检索Chunk`、`数据库schema与入库材料`、`处理说明` 自动生成），jsonschema（`schema_analysis2.json`）自检；merge 失败 → 带错误重写 fields part 重试 ≤3 轮
- merge 后 jsonschema 格式校验 + 修正循环（防英文键假通过；`_validate_json_schema` 对英文键给出「疑似 LLM 误用」提示，`_EN_CN_KEY_MAP` 覆盖两轮分析的全部英文键）
- `render_assets.py`：确定性渲染资产到 `data/knowledge-assets/{uuid}/`（重复执行覆盖；清理 analysis2 中不存在的孤儿 chunk topic）

### 渲染产物

| 文件 | 内容 |
|---|---|
| `database-spec.md` | 人读说明书，13 章节（双语），见 [data-model.md](data-model.md) §4 |
| `database_metadata.json` | LLM 版说明书 = analysis2["数据库说明书"] 原样 |
| `database_schema.json` | `{database_name, tables[{表名, 表说明, create_sql, columns, 表关系}], 清洗规则, 导入说明, 索引语句, schema约束回退警告}`；VARCHAR 缺长度回退 VARCHAR(255)、DECIMAL 缺精度回退 DECIMAL(18,2) 并记警告；`_safe_identifier` 防 SQL 标识符注入 |
| `assets-index.json` | 对应关系索引（dataset_id/数据集/来源Excel/说明书/说明书LLM版/schema/chunks[]） |
| `chunks/{topic}/chunk.json` | `{topic, 标题, 内容, 用途说明, 来源Excel, 关联说明书, 可回答问题[]}` |
| `校验报告.md` | 外部已生成则复用 |
| `处理报告.md` | 输入/阶段/修正轮次/资产清单（行数 = 表头修正后的有效行数） |

### 带单位列的类型感知标注（v20 通用修复）

`render_assets._build_field_annotations` 把 analysis2 `tables.columns.字段类型` 以 `_入库类型` 并入字段画像，
`_field_annotation` 按实际入库 DDL 分叉输出说明书标注：

| 字段画像 | 实际入库 DDL | 说明书标注 |
|---|---|---|
| 带 `数值单位` | DECIMAL/NUMERIC/INT/FLOAT/DOUBLE | 「本列在库中已按数值存储（{ddl}），单位已在入库时剥离，数值比较/聚合直接使用裸列，**禁止 CAST/REGEXP_REPLACE 包装**」 |
| 带 `数值单位` | VARCHAR/TEXT | 「带单位数值列…需先剥离单位 `CAST(REGEXP_REPLACE(...))`」（原指引） |

根因：旧版对 numeric 列仍指导剥单位 CAST，PG 报函数签名错误。问答侧 P3 单位换算与 SQL prompt
规则 15 三分法均消费此标注。守护测试：`test_render_assets.py`（numeric/VARCHAR 双分支）。


## 6. 层级序号表（hierarchy 段）

序号列编码上下级关系的报表式 Excel（任意深度/格式变体/叶子行序号可为空）由 `scripts/hierarchy.py` 程序化识别（不依赖 LLM），结构描述 sheet 内输出 `hierarchy` 段。设计见 [层级序号入库 spec](../superpowers/specs/2026-08-15-hierarchy-excel-ingest-design.md) 与 [plan](../superpowers/plans/2026-08-15-hierarchy-excel-ingest.md)。全流程：

1. **解析（阶段 1）**：`detect_hierarchy` 识别序号列（列名候选 → 层级形态验证 → 特征评分）→ `classify_rows` 按行序推断级别/父级/路径（合计/总计/小计行剔除）→ `sum_check` 程序合计校验（上级行数值列 ≈ 全部叶子后代之和判 `total`，否则 `attribute`）
2. **草案固定（阶段 1 产物）**：`hierarchy.draft` 固定两表的表名/字段名/类型——**层级表** `{sheet}_groups`（每个上级行一行：id/序号/名称/层级级别/父级名称/路径 + 该级行非空列并集）与**明细表** `{sheet}`（叶子行全部数据，含 `父级名称`/`路径` 派生列）；分析2 只填字段说明/口径。源自原始列名的字段名确定性清洗为 SQL 合法标识符（空格/全角括号 → `_`、重名追加 `_2`、全非法字符回退 `列N`），**源列保持原始列名**（装载按源列映射单元格），`sum_check` 键亦为原始列名
3. **强制校验（阶段 5）**：`draft_errors` 检查分析2 表集合与草案一致——表缺失/字段缺失/源列或类型与草案不一致/多出草案外字段 → `HIER_TABLE_MISSING`/`HIER_COL_MISSING`/`HIER_COL_MISMATCH`/`HIER_COL_EXTRA`（error）
4. **两表装载（阶段 6/7）**：`database_schema.json` 嵌入 `hierarchy` 段——**列表**，每层级 sheet 一个元素（seq_col/sheet/两表名/rows/sum_check/data_start_row，多层级 Sheet 逐 sheet 嵌入；无层级 sheet 不输出该键），`load_to_db.load_postgres` 遍历列表逐 sheet 两表分流装载（层级表 = 上级行，明细表 = 叶子行；id 自增、父级名称/路径按层级行信息派生填充；sheet 按名取，找不到明确报错；表头按 `data_start_row` 定位，不依赖首条存活行）
5. **说明书标注（阶段 4 渲染）**：说明书追加「层级结构」章节——逐 sheet 输出（每个层级 sheet 一节，标题带 sheet 名），含层级说明/强制口径（序号列、两表语义）/合计校验标注/重名分组提示

## 7. 阶段 5 — validating2（一致性校验 + 修正循环）

`_fix_loop` 驱动 `scripts.validate_assets.py`。每轮修正后 `_post_fix` 重渲染 chunks。

### 7.1 错误码全集（validate_assets）

| 错误码 | severity | 校验内容 |
|---|---|---|
| `SPEC_FIELD_UNKNOWN` | error | 说明书「字段说明与用户说法映射」字段不在确认逻辑模型 |
| `METRIC_UNKNOWN_FIELD` | error | 指标「涉及字段」引用未知字段 |
| `RELATION_TABLE_UNKNOWN` | error | 表关系引用 schema 表清单之外的表 |
| `RELATION_INCONSISTENT` | error | 说明书表关系与 schema 表关系双向集合不一致 |
| `CHUNK_TOPIC_MISMATCH` | error | chunk.json 的 topic 不在 analysis2「检索Chunk」 |
| `CHUNK_SPEC_LINK` | error | chunk 的「关联说明书」≠ "database-spec.md" |
| `CHUNK_SCHEMA_DETAIL` | error | **Chunk 纯净性**：内容含 CREATE TABLE/字段/表名/SQL/建表/主键/schema/VARCHAR/DECIMAL |
| `CONSTRAINT_INVALID` | warning | 列约束长度/精度/标度非正整数；索引不在 none/index/unique |
| `ENUM_NOT_DOCUMENTED` | warning | 结构描述枚举值（≤50）在说明中提及数 < 一半 |
| `STAT_TIME_MISSING` | warning | 指标缺统计时间范围（列名时间线索 + 通用时间词 + `\d{2,4}[年月日]` 正则） |
| `STAT_SCOPE_MISSING` | warning | 指标缺统计口径范围（维度列名 + 通用范围词 + 「按X」模式） |
| `STAT_UNIT_MISSING` | warning/error | 指标缺计量单位；**额/收入/成本/利润/费用/值/量/金额 类 → error**，其余 warning；率/比/指数/系数/倍数/占比/百分比 类天然不需单位 |

领域线索自适应提取（`_extract_domain_hints`）：不硬编码领域词——从列名括号后缀（「金额(万元)」→ 万元）与列名模式提取单位/时间粒度/维度线索。

### 7.2 修正循环兜底（_programmatic_fallback）

最后一轮失败后执行：
1. `_strip_table_prefixes`：剥离 fields part 指标「涉及字段」的表名前缀（`fact_x.xxx → xxx`）→ 重 merge（`check=False`）
2. `_repair_stat_units`：对 STAT_UNIT_MISSING 指标注入单位（analysis1 字段语义单位 → 列名括号后缀 → 兜底「（计量单位待确认）」）；必须 merge 之后执行（否则被覆盖）
3. 重渲染 + 重校验，`error=0` 即通过

## 8. 修正循环与三级兜底（_fix_loop）

```
for round in 1..FIX_MAX_ROUNDS(默认3):
  ① jsonschema 格式校验（schema_path 存在时）→ 错误列表
  ② 逻辑校验脚本：run_script(validate_cmd + [--round, --out 报告])
     错误明细优先读报告文件 [ERROR] 行，缺失回退 stdout
  ③ 无错误 → 通过 return
  ④ 有错误 → 构建修正 prompt（修正.prompt.md：上下文信息/错误清单/当前 JSON + 结构提示 + 规则 + 保留指令）
     LLM 重写 → 写回 → post_fix_hook（如重渲染 chunks）
  ⑤ 最后一轮失败 → programmatic_fallback 程序化兜底
所有轮次 + 程序化兜底失败 → opencode 深度诊断兜底（§9）
```

## 9. OpenCode 兜底诊断

所有自动手段耗尽后，请求 `qa-opencode:4096`（OpenCode serve HTTP API）：

1. `POST /session` 创建 session
2. `POST /session/{id}/message` 发送诊断 prompt（`_OPENCODE_DIAGNOSE_PROMPT`：需修正文件 + 结构描述 + 分析1 + 错误文本截断 8000 字符；**禁止 prompt 含 python -m / cd / bash 命令**——opencode 容器无 Python；告知后端会自动重新校验）
3. `_extract_opencode_result` 兼容多版本响应格式（v1.18+ `parts[]`、旧版 `content[]` 优先取最后一个 text block 跳过 thinking、纯文本字段、字符串），剥离 markdown 围栏
4. 写回文件 → `_repair_analysis1` 程序化补全 → 重新校验（`validate_cmd` 或 `validate_func` 函数式校验）

未配置 `OPENCODE_URL` 或全部失败 → `RuntimeError("...修正超限...")` → 任务 failed。

## 10. 阶段 6/7 — 落地与向量化

### materializing（materialize.py 一键串行）

1. **load_to_db.py（PG 路径）**：`ensure_database` 自动建库 → `CREATE SCHEMA IF NOT EXISTS "{uuid}"` → 每表：`qualify_create_sql` 加 schema 限定 + 列名双引号 → **约束降级 `_demote_nonunique_constraints`**（主键/UNIQUE 列数据不唯一或含 NULL 时回退该列约束，防 duplicate key 整批中止）→ `DROP TABLE IF EXISTS` → CREATE → `executemany` 批量 INSERT → 回读 COUNT → 输出 `load-stats.json`
   - 类型适配 `_adapt_value`：空→None；VARCHAR strip；数字→字符串；DECIMAL/INT 接收字符串强转（失败→提取**前导数字**，'30度'/'10万'/'3.5千米' → 30/10/3.5，与无类型文本库的隐式语义一致；无前导数字→None）
   - 表定位 `_read_table_rows`：表名≠sheet 名时遍历选「源列覆盖最多 → 行数最少」最优 sheet；`_find_header_row` 扫前 10 行找含 ≥半数源列的作表头
   - 行过滤：汇总行（合计/总计/小计/Grand Total、「—」）剔除；装饰行（有效值 <2）跳过；**合并单元格向下填充**（空值沿用上一行同源列值）
   - **unpivot 透视展开**：schema 含 `unpivot` 指令时宽表（年份列头）自动转长表；`_auto_detect_unpivot` 在 LLM 未生成时兜底检测（多字段指向同一源列 + 表头含 1900-2100 年份列）
2. **upload_assets.py**：递归上传资产目录 → `bucket/{uuid}/{相对路径}`（bucket 不存在自动创建），输出 `minio-objects.json`（`{"数据集": uuid, "bucket", "objects": {rel_path: s3://...}}`）
3. **save_relationships.py**：单事务先删后插 4 张元数据表（`asset_datasets` ← assets-index 来源Excel；`asset_tables` ← database_schema 表名 + load-stats counted 行数；`asset_files` ← minio-objects objects（`chunks/` 前缀 → file_type=chunk，否则按扩展名）；`asset_chunks` ← assets-index chunks）

### vectorizing（vectorize_chunks.py）

1. `CREATE EXTENSION IF NOT EXISTS vector` → `CREATE TABLE IF NOT EXISTS public.asset_chunk_vectors`（`id BIGSERIAL PK, dataset_id, topic, chunk_id, content, embedding vector({dim}), tables JSONB, files JSONB, source_excel, answer_sql, raw JSONB, UNIQUE(dataset_id, topic, chunk_id)`）
2. **老表迁移**：`ALTER TABLE ... ADD COLUMN IF NOT EXISTS answer_sql TEXT, ADD COLUMN IF NOT EXISTS raw JSONB`（幂等；README 部署注意中的手工迁移即此）
3. 每个 chunk：embedding 文本 = `topic + " " + content + "。可回答的问题：q1；q2；q3"`（最多 3 条，提升检索命中）→ `INSERT`（chunk_id=topic，raw=chunk.json 原文，answer_sql 恒 NULL）
4. **先删后插**：DELETE 仅删 `answer_sql IS NULL OR = ''` 的 Excel chunk 行——**保留人工知识行**（answer_sql 非空），单事务幂等

## 11. 临时数据清理（_cleanup_ingest_temp）

- **成功**：删 `work/{uuid}` 中间产物 + 上传的原始 excel（数据已在 PG/MinIO）
- **失败**：删 `work/{uuid}` + `assets/{uuid}` 不完整资产，**保留原始 excel 供重试**
- 清理失败只记日志不影响任务状态

## 12. 断点续跑

skill 各脚本设计为幂等/可重跑：
- 表 DROP→CREATE→重插；元数据先删后插；MinIO 同名覆盖；向量表先删后插
- `materialize.py --only load|upload|relations` 可部分重跑
- 处理报告记录断点续跑状态

## 13. 提示词资产一览

| 文件 | 用途 |
|---|---|
| `prompts/分析1.prompt.md` | 分析1 主 prompt（业务理解/字段语义/候选逻辑模型 + JSON 输出协议） |
| `prompts/分析2.结构骨架.prompt.md` | Step A：说明书结构骨架（表级概览 + 字段角色归类 + 业务口径） |
| `prompts/分析2.字段细节.prompt.md` | Step B：字段级章节（字段说明/用户说法/指标规则/时间字段/业务词/SQL 规则） |
| `prompts/分析2.schema.prompt.md` | Step C：schema/入库材料（贴紧 Excel 原始结构：一 Sheet 一表、禁 dim/fact 拆分、英文小写下划线、年份字段 y2023） |
| `prompts/分析2.chunk.prompt.md` | Step D：检索 Chunk（问题-线索式内容范式、实体词前置且密度过半、数量 6-10、可回答问题 2-3 条、纯净性） |
| `prompts/修正.prompt.md` | 校验失败修正协议（仅修错误位置、完整 JSON、双字段约束） |
| `prompts/分析2.prompt.md` | **DEPRECATED** 旧版一阶段 prompt，已被四步子 prompt 替代 |
| `prompts/CHANGELOG.md` | Prompt 版本变更记录 |
