# Text-to-SQL 语义匹配优化设计(站名命名差异)

日期: 2026-08-13
状态: 已获用户批准(含澄清: 问答不用 opencode,按 L1+可选 L2 实施)

## 背景与案例

用户问:「2026年LNG接收站进口量预测新天唐山接收站和河北省中石油唐山曹妃甸LNG接收站」
生成的 SQL: `WHERE year = '2026' AND station_name IN ('新天唐山接收站', '河北省中石油唐山曹妃甸LNG接收站')`
库内实际值: `新天唐山LNG接收站`、`中石油唐山曹妃甸LNG接收站`
结果: 精确匹配失败 → 0 行 → 返回「未找到相关数据」。

典型 Text-to-SQL 命名差异(Naming Gap): LLM 把用户口语化实体词当成数据库精确字段值。

## 根因分析(现状)

1. **说明书枚举值注入缺失**: `render_assets.py::_build_enum_map` 的 noise_cols 含「名称」,
   站名/产品名等实体字段被跳过;且只注入 2-20 个值,超过 20 直接跳过。
   → SQL 生成时 LLM 看不到站名标准写法,只能用用户原话精确匹配。
2. **SQL 生成 prompt 无强约束**: `SQL_SYSTEM_PROMPT` 规则 8 只说「不确定确切值时优先
   LIKE 模糊匹配」,没有「禁止用用户原话做 = / IN」的强制要求,也没有「提取核心关键词
   ILIKE」的操作指引。
3. **执行后无纠错**: `ask_service.run_ask` 中 `execute_query` 返回 0 行 → 直接返回
   「未找到相关数据」。现有校验(`validate_select_sql`/`validate_sql_semantics`/
   `validate_sql_tables` + 一次带原因重生成)全部是**生成期静态校验**,SQL 语法/表名
   合法时全部绕过——失败发生在数据语义层,没有任何执行期纠错。

## 方案(用户已确认)

- **Part A**: 入库侧说明书枚举值扩展(站名/名称类字段注入全量枚举,上限 200,截断标注)
- **Part B**: SQL 生成 prompt 增加模糊匹配强制规则
- **Part D**: 执行 0 行 → 证据闸门(查真实取值 + n-gram 重叠判断)→ 有证据才 LLM 重试
  (L1,注入真实值 + 强约束);L2 可选: 更强模型重试(可配置,默认同模型)
- **不用 opencode**: 延迟(agentic 分钟级 vs 用户在线等待)、成本、资源争用
  (qa-opencode 已是入库流水线深度修复兜底)。问答保持 LLM 重试;入库侧 opencode 机制不变。

## Part A: 入库侧说明书枚举值扩展

### 改动文件
- `/data/excel-smart-qa/.opencode/skills/excel-smart-qa/scripts/parse_excel.py` — **新增**(枚举值源头)
- `/data/excel-smart-qa/.opencode/skills/excel-smart-qa/scripts/render_assets.py`

### 枚举值数据链(先看清源头再改)

```
parse_excel.py(读 Excel 全列去重,当前上限 50)→ 结构描述.json 的 fields[].枚举值
  → analysis1/2(LLM 读枚举值做字段画像)
  → render_assets._build_enum_map(当前上限 20,跳过「名称」类)→ 说明书「(取值:)」
```

**关键**: parse_excel 的枚举值上限(50)小于 render 上限(20→200),站名超过 50 个时
枚举值直接为 None,render 再放宽也拿不到数据。因此必须**两级上限一起调**。

### 改动内容

**parse_excel.py**(`fields[col]` 的「枚举值」):
```
上限 50 → MAX_PARSE_ENUM_VALUES(常量 = 200)
(全列扫描本身完整,只是截断;200 与 render 对齐,analysis1 prompt 增加 ~2-5KB,可接受)
```

**render_assets.py**(`_build_enum_map`):

```
1. noise_cols 移除「名称」(站名/产品名/公司名等实体字段现在也注入枚举值)
2. 值数上限: 2-20 → 2-MAX_ENUM_VALUES(常量 = 200)
3. 超过 200: 截断注入前 200 个,并在字段说明中标注「(取值:前200个,共N个)」
4. 仍跳过: 纯数字、日期/年份(前 4 位为数字)、空值、未命名列、编号/ID/价格/金额等
   非实体列(保留 noise_cols 其余项)
```

### 说明书渲染改动(`_render_database_spec_md`)

```
字段说明追加「(取值:值1、值2、…、值200,共N个)」格式;
截断时: 「(取值:值1、…、值200,共N个,仅展示前200)」——让 LLM 知道取值可能不全,
应对方式: ILIKE 模糊匹配(Part B 规则)。
```

### 测试(`excel-smart-qa/tests/test_parse_excel.py` + `test_render_assets.py`)

parse_excel:
1. 列 51-200 个去重值: 枚举值完整注入(当前代码 50 上限会返回 None)
2. 201+ 值: 截断为 200

render_assets:
1. 名称类字段(如「站名」)现在注入枚举值(更新 test_build_enum_map_skips_noise_columns)
2. 2-20 上限测试改为 2-200;31 个值(原超长跳过用例)现在应注入 31 个
3. 201+ 值: 截断为 200 且标注「共N个,仅展示前200」
4. 纯数字/年份/编号仍跳过
5. 说明书渲染: 截断标注出现在 md 中

## Part B: SQL 生成 prompt 模糊匹配规则

### 改动文件
- `docker/.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py` — 实际路径
  `/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`

### 改动内容(SQL_SYSTEM_PROMPT,强化规则 8 并新增规则)

```
8. WHERE 中的文本实体词(站名/名称/公司名/产品名等)是用户口语化表达,与库内存储值
   存在命名差异(可能多了/少了"LNG/接收站/省/市"等词):
   a) **优先使用说明书「(取值:…)」段中的标准写法做精确匹配(= / IN)**——精确匹配
      不被禁用,禁用的只是"用用户原话做精确匹配"(必然失败)
   b) 用户说法与标准值不一致,或说明书未给出取值时:
      - 禁止直接用用户原话做 = 或 IN 精确匹配
      - 必须提取核心关键词(去掉「省/市/县/接收站/LNG/公司」等通用词),
        用 ILIKE '%关键词%' 模糊匹配;一个实体词拆成一个 ILIKE 条件,
        多个实体词用 OR 连接
      - 禁止把完整用户短语塞进 ILIKE(如 '%新天唐山接收站%' 无法匹配
        '新天唐山LNG接收站',必须用 '%新天唐山%')
   c) 说明书取值标注「仅展示前N」时,取值可能不全,一律走 ILIKE
   (性能说明: 物化资产表为单个 Excel 数据,数千~数万行,ILIKE 全表扫描毫秒级;
   执行已有 30s statement_timeout 与 max_rows=500 双兜底,无需索引)
```

### 测试(`excel-smart-qa-search/tests/test_rag_pipeline.py`)

1. SQL_SYSTEM_PROMPT 含新规则关键词(「ILIKE」「核心关键词」「禁止」等)
2. (可选)generate_sql mock call_chat 后断言 user_prompt 包含说明书取值段

## Part D: 空结果证据闸门 + LLM 重试

### 改动文件
- `docker/.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`(新函数)
- `docker/backend/app/ask_service.py`(接线: 单数据集 + 多数据集路径)
- `docker/backend/app/config.py`(L2 配置,可选)

### 闸门与重试流程

```
execute_query 返回 0 行(rows 为空)时:

1. 证据收集 gate_empty_result(sql, question, schema, tables, pg_params):
   ① _extract_text_where_columns(sql): 正则提取 WHERE 子句中的文本比较列
      (col = '...' / col IN (...)/ col ILIKE '...';排除比较值为纯数字、
       ^\d{4} 年份格式、数字运算的列)
   ② 对每列 _fetch_distinct_values: SELECT DISTINCT "col" FROM "schema"."表"
      WHERE "col" IS NOT NULL LIMIT 50;列→表 用 SQL 的 FROM/JOIN 表引用
      (复用 _TABLE_REF_RE 思路)+ tables 参数;对每张表依次尝试,
      列不存在/执行异常 → 跳过;返回 {col: [值...]}
   ③ 无文本列 → 不重试;有值 → n-gram 重叠判断:
      _has_entity_overlap(question, values, min_span=3):
      - 取问题所有 ≥3 字符连续片段(3/4-gram),任一片段是某个取值的子串 → 重叠
      - 跳过纯数字 value、跳过含「省/市/县/年/月」的片段(防 "2025"vs"2026"、
        「接收站」泛词误触发)
   返回 (should_retry: bool, evidence: {col: [值]})

2. should_retry=False → 直接返回「未找到相关数据」(原路径,零额外 LLM 调用)

3. should_retry=True → 一次 LLM 重试:
   retry_prompt = 原用户问题 + 原 SQL + 「查询返回空结果」+ 该列真实取值列表 +
   「重新生成 SQL: 只放宽文本匹配条件为 ILIKE 核心关键词(参照 Part B 规则 b),
   其余 WHERE 条件必须原样保留;禁止删除过滤条件返回全表;只输出 SQL」
   → call_chat(可配置更强模型,见 L2)→ validate_select_sql + validate_sql_tables
   → 校验通过则执行;仍 0 行或校验失败 → 返回「未找到相关数据」(原路径)

4. L2(可选,本次实现): config 新增 retry_llm_model(env LLM_RETRY_MODEL,默认空 =
   同模型);非空时重试用 db_utils.call_chat(model=retry_llm_model) 覆盖。
```

### ask_service 接线

```
单数据集路径(rows 为空分支):
    before: 直接返回「未找到」
    after:  gate = rag_pipeline.gate_empty_result(sql, rewritten, schema, all_tables, pg_params)
            if gate.should_retry:
                sql2 = rag_pipeline.regenerate_sql_with_values(rewritten, spec, sql,
                       gate.evidence, task_id, llm_cfg, schema, tables)
                if sql2: 重新执行;仍空 → 走原「未找到」分支
            else: 走原「未找到」分支
多数据集路径: 同样在每个 schema 的 rows 为空时应用(改动较小,复用同一函数)

meta 记录: 重试发生与否写入 meta(如 meta__sql_retried_empty=True)便于观测
```

### 测试策略(`excel-smart-qa-search/tests/test_rag_pipeline.py`)

1. `_extract_text_where_columns`: 提取 `station_name IN (...)` / `col = 'x'` /
   `ILIKE` 列;排除 `year = '2026'`(纯数字字符串)、`num > 5`、BETWEEN
2. `_fetch_distinct_values`: mock psycopg 断言 SQL 形态与异常跳过(列不存在 → 空)
3. `_has_entity_overlap`: 「新天唐山接收站」vs [新天唐山LNG接收站…] → True;
   「2025年」vs [2026] → False;「接收站」泛词 vs 多站名 → False(含通用词片段跳过);
   纯数字 value 跳过
4. `gate_empty_result`: 集成三函数(monkeypatch psycopg 返回固定值);
   无文本列 / 无重叠 → (False, {});有重叠 → (True, evidence)
5. `regenerate_sql_with_values`: mock call_chat 返回 ILIKE SQL → 校验通过;
   校验失败 → None;prompt 含真实取值与「只放宽文本匹配」约束
6. ask_service 接线测试(docker/backend/tests/): 0 行 + 无证据 → 直接未找到;
   0 行 + 有证据 + mock 重试成功 → 返回数据;重试仍空 → 未找到;
   正常有数据路径不受影响(回归)

### 性能与边界(已确认)

- 正常路径零影响(闸门只在 0 行触发)
- 无证据空结果: 增加 1-3 次毫秒级 DISTINCT,不调 LLM
- 有证据: 一次 LLM 重生成 + 一次执行(几秒,换取正确结果)
- 最多一次重试,不循环

## 部署

- 改动文件全部在 `.opencode/skills/`(容器挂载 `/skills` 只读)与 docker/backend
- skill 改动: 更新宿主文件 + 重启 qa-backend 容器即生效(无需重建镜像)
- 数据已清空: 新上传的数据集才带完整枚举值说明书;重新上传即可
- L2 模型: LLM_RETRY_MODEL 环境变量(默认不配置 = 同模型)

## 已知测试基线(与本次无关,如实记录)

- search skill: 99 passed / 3 failed — `test_execute_query_success_with_rows`
  (期望 fetchmany(200),代码已改 500)、`test_validate_sql_semantics_metric_mismatch_fails`
  与 `test_generate_sql_retries_on_semantic_fail`(期望旧语义校验行为)——旧断言漂移
- 后端: 132 passed / 2 failed(ingest_service keyword 漂移)
- 前端: 42/42
