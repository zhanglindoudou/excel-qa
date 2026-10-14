# 入库管线全参考手册（新 session 即用版）

> 目的：让新开 session **无需通读代码**即掌握入库全流程——每个阶段的执行者、子进程 CLI、
> 输入/输出文件、LLM 参数、校验错误码、容错逻辑、常量、目录布局与测试方式。
> 本文自包含；与其他 tech 文档的关系：本文是「参数与机制全量」，
> [ingest-pipeline.md](ingest-pipeline.md) 是「设计理念叙事版」，可互为补充。
> 代码基线：commit `fe92991`（2026-08-26 前后，main）。所有行号以此基线为准。
> 规模：skill 脚本 ≈4429 行 + 后端 app ≈3003 行 ≈ 7432 行。

## 0. 60 秒总览

- **架构**：FastAPI（`docker/backend`）只编排；全部业务逻辑在
  `.opencode/skills/excel-smart-qa/scripts/*.py`，以 `python3 -m scripts.<模块>`
  **子进程**方式在 skill 根目录执行（`run_script`，默认 timeout=600s，捕获 stdout/stderr）。
  LLM 调用（analysis1/analysis2/修正）由**后端进程内** httpx 直达，不走子进程。
- **7 阶段**（`STAGES` 常量，`ingest_service.py` L18）：
  `parsing → analyzing1 → validating1 → analyzing2 → validating2 → materializing → vectorizing`
- **每个任务最少 5 次外部 LLM 调用**（analysis1 + analysis2 四步），修正循环会追加；
  embedding 调用**每个 chunk 一次**（单线程、无重试）。
- 状态：Redis（`TaskStore`）→ 前端 SSE 实时推送；**严格 FIFO 单 worker** 串行入库。
- **双字段标识**：`dataset_id`=uuid（16 位小写 hex，**原样**用于 PG schema 名/MinIO 对象前缀/
  asset 表/向量表 dataset_id）+ `dataset_name`=中文展示名。历史 bug：旧 `normalize_dataset_id`
  对数字开头 uuid 加 `ds_` 前缀，导致级联删除删不到——现已全面不 normalize。

### 核心文件地图

| 文件 | 行数 | 职责 |
|---|---|---|
| `docker/backend/app/ingest_service.py` | 1771 | 主编排 `run_ingest`（L1066）+ 全部修正循环/兜底 |
| `docker/backend/app/ingest_queue.py` | 125 | FIFO 单 worker + 独立心跳线程 |
| `docker/backend/app/task_store.py` | 214 | Redis 任务存储/广播/僵尸清扫/队列 |
| `docker/backend/app/llm_client.py` | 100 | `chat()` OpenAI 兼容客户端 |
| `docker/backend/app/config.py` | 153 | 全部环境变量 → `settings` |
| `docker/backend/app/routers/ingest.py` | ~200 | 上传 API（md5 拒重）/任务列表/SSE |
| `scripts/parse_excel.py` | 411 | 阶段1：结构解析 |
| `scripts/validate_logical.py` | 348 | validating1 校验器 |
| `scripts/validate_analysis2_parts.py` | 134 | analysis2 每 part 校验 |
| `scripts/validate_assets.py` | 465 | validating2 校验器 |
| `scripts/merge_analysis2.py` | 105 | 四 part 合并 + jsonschema 自检 |
| `scripts/render_assets.py` | 789 | 确定性渲染知识资产（jinja2） |
| `scripts/hierarchy.py` | 473 | 层级序号表纯函数（识别/分级/草案/合计校验） |
| `scripts/materialize.py` | 90 | load→upload→relations 串行入口 |
| `scripts/load_to_db.py` | 752 | PG/SQLite 入库（PG 路径详见 §3.5） |
| `scripts/upload_assets.py` | 66 | MinIO 上传 |
| `scripts/save_relationships.py` | 146 | 4 张 asset 元数据表 |
| `scripts/vectorize_chunks.py` | 292 | chunk embedding + pgvector 写入 |
| `scripts/db_utils.py` / `common.py` | 239/41 | 连接配置（CLI>env>config.json>默认）/JSON IO |
| `scripts/check_deps.py` | 31 | 依赖检查（openpyxl/pandas/jsonschema/xlrd） |

---

## 1. 任务生命周期

### 1.1 上传 API（`POST /api/ingest`，routers/ingest.py）

1. 校验：`dataset`（中文名）匹配 `^[\w\u4e00-\u9fff-]+$`、无 `..`/`/`/`\`；文件必须 `.xlsx`/`.xls`。
2. `dataset_id = uuid.uuid4().hex[:16]`（程序标识）；`task_id = uuid.hex[:12]`。
3. 文件落盘 `work/uploads/{task_id}{ext}`（容器内 `WORK_DIR=/work`）。
4. **md5 防重**：`asset_datasets` 中 `source_file` 相同且 `file_md5` 相同 → 409
   （返回已有 `dataset_name/dataset_id/source_file`；PG 不可用时静默放行）。
   同名但 md5 不同 → 允许（新版本），旧数据集在向量/资产表标 `is_active=FALSE`。
5. `store.create("ingest", dataset, dataset_id, filename)` → `store.update(upload_path=...)` →
   `store.enqueue("ingest", tid)` → 返回 `{task_id, dataset_id}`。

### 1.2 TaskStore（Redis）

- key：`{kind}:{task_id}`（任务 JSON）+ `task_index:{task_id}`（→kind），TTL 7 天。
- 广播 channel `qa:tasks`（每次 create/update 发布全量 rec）；SSE 端点 20s 空闲发 `: ping`。
- 记录字段：`task_id, kind, stage, status(pending/running/success/error), error,
  artifacts, meta(含 fix_rounds), created_at, updated_at, dataset, dataset_id, filename, upload_path`。
- **僵尸清扫** `sweep_stale`：`list/get` 触发，进程内节流 30s，`running/pending` 超
  `task_stale_seconds=1800`s 无 `updated_at` → 标 `error/failed`（文案「任务进程已中断…」）。
  服务启动另有 `sweep_after_restart` 把全部在途任务标失败。

### 1.3 IngestWorker（ingest_queue.py）

- **单 daemon 线程**，严格 FIFO：`BLPOP {ingest}:queue`（poll 1s）→ 取不到跳过；
  取出后 `status!=pending`（已删/已清扫）则跳过。
- **独立心跳线程**： worker 线程被 asyncio.run(run_ingest) 阻塞（单阶段可 >30min），
  故每 60s 由心跳线程 `touch_pending("ingest")`（刷新全部排队任务）+ `touch(当前任务)`
  （只写 updated_at 不广播）防误杀。
- Redis 故障（ConnectionError）catch → 日志 + 1s 后重试，worker 不退出。
- app 启动时 `ensure_started()`（幂等）。

### 1.4 run_ingest 主流程（ingest_service.py L1066–1210，逐条命令）

```
work  = {WORK_DIR}/{dataset_id}      assets = {ASSETS_DIR}/{dataset_id}
structure = work/结构描述.json        a1 = work/analysis1.json
dataset_ctx = build_dataset_identity_context(dataset_id, dataset_name)   # L755，恒注入所有 prompt
t_start = time()

① store.update(stage="parsing")
   run: scripts.parse_excel --input {excel} --outdir {WORK_DIR} --name {dataset_id}
        --original-name {upload_name}
② stage="analyzing1"
   prompt = 分析1.prompt.md 模板{结构描述 JSON→真实JSON} + dataset_ctx
            + _build_schema_structure_hint(schema_analysis1.json)
            + _ANALYSIS1_EXTRA_RULES + _JSON_INSTRUCTION
   text = chat("你是企业级数据分析专家", prompt, json_mode=True, max_tokens=32000, temperature=0.1)
   写 a1 → _repair_analysis1(a1)
③ stage="validating1"
   await _fix_loop(目标=a1, validate_cmd=[scripts.validate_logical --structure --analysis],
                   schema_path=schema_analysis1.json, extra=_ANALYSIS1_EXTRA_RULES+dataset_ctx)
④ stage="analyzing2"
   a2_path = await _run_analysis2(...)        # 详见 §3.3
⑤ stage="validating2"
   _post_fix(轮次) = 重渲染 chunks（render_assets 子进程）
   _programmatic_fallback() = 剥离表名前缀→重merge→_repair_stat_units→重渲染→重校验
                              → _error_count(out2)==0 即通过
   await _fix_loop(目标=a2_path, validate_cmd=[scripts.validate_assets --structure --analysis1
                --analysis2 --chunks-dir {assets}/chunks], report_dir=assets,
                extra=_build_schema_structure_hint(schema_analysis2.json)+dataset_ctx,
                post_fix_hook=_post_fix, programmatic_fallback=上面)
⑥ stage="materializing"
   run: scripts.materialize --dataset {uuid} --excel {excel}
        --assets-dir {ASSETS_DIR}/{uuid} --dataset-name {中文名}
⑦ stage="vectorizing"
   run: scripts.vectorize_chunks --dataset {uuid} --assets-dir {ASSETS_DIR}/{uuid}
        --embed-url {EMBED_URL} --model {EMBED_MODEL} --dim {EMBED_DIM}
done: stage="done", status="success"（日志含总耗时）
```

- 任一异常 → `stage="failed", status="error", error=str(exc)`（异常栈进日志）。
- finally：`_cleanup_ingest_temp`:
  - **成功**：删 `work/{uuid}` + 上传的原始 excel（数据已在 PG/MinIO）；
  - **失败**：删 `work/{uuid}` + `assets/{uuid}`，**保留 excel**（可重试）。
  - 清理失败只记日志。
- `run_script`（L718）：`python3 -m` 在 skill 根执行，check 时 rc≠0 抛
  `RuntimeError(含 stderr[-800:])`；check=False 返回 stdout+stderr 合并。

---

## 2. LLM 基础设施

### 2.1 chat()（llm_client.py L32–100）

签名：`chat(system, user, *, url=None, model=None, api_key=None, temperature=None,
max_tokens=16000, json_mode=False, no_think=None, timeout=180) -> str`
- url 缺省 `settings.llm_url`（自动补 `/v1`）；api_key 非空加 `Authorization: Bearer`。
- `temperature` 缺省 `settings.llm_temperature`（默认 0.2；入库生成都显式传 0.1）。
- `no_think=True`（默认 `LLM_NO_THINK`）→ body 加 `"thinking": {"type": "disabled"}`。
- `json_mode=True` → `response_format: {json_object}` + `_strip_markdown_fence`
  （处理成对围栏与「只有开头围栏」的截断形态）。
- **重试：最多 3 次**，线性退避 `attempt*2`（2s/4s），任何异常（含 4xx）都重试；
  耗尽抛 `LLMError(f"LLM 调用失败: {last_exc}")`。**没有按错误类型路由、没有换模型重试**
  （`retry_llm_model` 配置项是问答管线用的，入库修正循环未使用）。
- 每次调用前后有 debug 日志（输入字节数/耗时/返回长度）——排「慢」时先看这些。

### 2.2 各阶段 LLM 用法对照

| 调用点 | max_tokens | temperature | json_mode | system |
|---|---|---|---|---|
| analyzing1（L1101） | **32000** | 0.1 | ✓ | 你是企业级数据分析专家 |
| validating1 修正（_fix_loop L1473） | **32000** | 0.1 | ✓ | 你是数据建模专家 |
| analyzing2 四步生成（L1591） | **16000（默认）** | 0.1 | ✓ | 你是数据知识资产生成专家 |
| analyzing2 part 修正（L1639） | 16000 | 0.1 | ✓ | 同上 |
| merge 失败重写 fields（L1722） | 16000 | 0.1 | ✓ | 同上 |
| post-merge jsonschema 修正（L1752） | 16000 | 0.1 | ✓ | 同上 |
| opencode 诊断 | 内部 | — | — | opencode serve 自管（modelID=`settings.llm_model`, provider=openai，超时 300s） |

修正循环全部是**整份 JSON 全量重出**（当前 JSON 全文进 prompt）——大文件时这是主要成本。

### 2.3 配置全表（config.py，环境变量 > config.json > 默认）

| 字段 | env | 默认 | 说明 |
|---|---|---|---|
| work_dir / assets_dir / skill_old / skill_search | WORK_DIR/ASSETS_DIR/SKILL_OLD/SKILL_SEARCH | /work、/assets、/skills/excel-smart-qa、/skills/excel-smart-qa-search | 容器内路径 |
| pg_host…pg_maintenance_db | PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE/PGMAINTENANCE_DB | localhost:5432 postgres/postgres excel_qa/postgres | |
| redis_url | REDIS_URL | redis://localhost:6379/1 | |
| minio_endpoint/access/secret/bucket | MINIO_* | localhost:9000 / excel-assets | |
| llm_url / llm_model / llm_api_key | LLM_URL/LLM_MODEL/LLM_API_KEY | https://api.deepseek.com / deepseek-chat / 空 | |
| llm_temperature / llm_max_tokens / llm_timeout / llm_no_think | LLM_* | 0.2 / 16000 / 180 / True | |
| embed_url / embed_model / embed_dim | EMBED_* | http://llama_embed:8006 / Qwen3-Embedding-0.6B-Q8_0 / **dim=1024** | |
| rerank_* | RERANK_* | llama-router:8081 / bge-reranker-v2-m3-q8_0 / top_k=1 | 问答用 |
| opencode_url / opencode_server_password | OPENCODE_* | **http://qa-opencode:4096**（默认已配 → 兜底默认开启）/ 空 | |
| **fix_max_rounds** | FIX_MAX_ROUNDS | **3**（1..10） | 每个修正循环的轮次上限 |
| max_query_rows | MAX_QUERY_ROWS | 500 | 问答用 |
| task_stale_seconds | TASK_STALE_SECONDS | 1800 | 僵尸阈值 |
| retry_llm_model | LLM_RETRY_MODEL | ""（=不启用换模型重试） | 问答用 |

---

## 3. 各阶段细节

### 3.1 parsing — parse_excel.py（零 LLM）

**CLI**：`--input`（xlsx/xls）`--outdir`（work 根）`--name`（=dataset_id uuid）`--original-name`（中文名）。
输出：`{outdir}/{uuid}/结构描述.json`。

- xlsx：openpyxl `data_only=True`；读取失败降级 `read_only=True` 重试。
  xls：pandas `read_excel(engine="xlrd")`（merged_cells 留空）。其他扩展名 ValueError。
- 输出结构：
  ```json
  {"file": {"path","name"}, "total_rows": N,
   "sheets": [{"name", "header_row", "header_candidates",
               "columns": [{"name", "col_idx"}],
               "data_range": {"start_row","end_row","start_col","end_col"},
               "merged_cells": [[r1,c1,r2,c2]],
               "fields": {"列名": {字段画像}},
               "hierarchy": {…仅层级表 sheet…}}]}
  ```
- **字段画像 keys**：`type`(text/number/date/boolean/mixed/empty)、`samples`(前3非空)、
  `null_rate`、`unique_count`(不截断)、`min/max`(数值)、`含空值`、`枚举判定`
  （text 且 unique≤`ENUM_JUDGE_LIMIT`(100)→`enum`；>100→`free_text`；其他→`skip`）、
  `枚举值`（enum 全量截断到 `MAX_PARSE_ENUM_VALUES`(200)；free_text 排序取前
  `FREE_TEXT_ENUM_PREVIEW`(50)）、`无效值`（仅**状态类列**——列名含
  `_STATUS_COLUMN_WORDS`(状态/status/阶段/phase/审核/审批/lifecycle…) 且值命中
  `_INVALID_VALUE_WORDS`（取消/删除/作废/失效/失败/拒绝/退货/撤销/拒付/吊销/注销/
  canceled/deleted/invalid/failed/returned/void/rejected 等 18 词，前缀 未/非/待/在 豁免））。
- 字符串单元格统一 strip（与 load_to_db._adapt_value 两端对齐）。
- 表头检测 `_header_heuristic`：候选行 = 非空≥2 且下方有数据且「非空值在下方行不重复占比」>0.5；
  多候选按 (likeness, 下方数据完整性) 决胜；失败回退第 1 行。
- 空表头单元格 → `未命名列{列号}`（后续 LLM 禁止建模，规则写死在 prompt）。

### 3.2 analyzing1 + 程序化容错

- prompt 组装、chat 参数见 §1.4②/§2.2。
- `_strip_markdown_fences`（ingest_service L67；llm_client 侧同名更严）去围栏后写盘。
- **`_repair_analysis1`（L121）三步**（写盘后立即执行，减少修正轮次）：
  1. `_repair_truncated_json`（L80）：正向扫描维护字符串内/外状态 + 括号栈；
     字符串未闭合补 `"`、栈未空按序补全；修复后必须再 `json.load` 通过才采用。
  2. 「业务理解」若是 dict → 各值拼成字符串。
  3. `数据处理方案[].参数`：缺「字段」用目标字段名补、缺「说明」用规则名补；
     「字段」是逗号/顿号分隔字符串或列表 → 拆成多条规则。

### 3.3 validating1（validate_logical.py）

`_fix_loop`（§4）驱动，每轮：jsonschema（`schema_analysis1.json`）→ 子进程
`validate_logical --structure --analysis --round N --out {work}/校验报告-N.log` →
读 `[ERROR]` 行（无则报告前 50 行/stdout `_extract_error_lines`）。

**错误码全集**（severity 以 `[]` 标注）：

| 错误码 | sev | 校验内容 |
|---|---|---|
| `UNKNOWN_COLUMN` | error | 字段语义引用不存在的源列 |
| `TYPE_MISMATCH` | error | 类型建议与结构推断不兼容（`TYPE_FAMILIES`：number↔integer/decimal，date↔datetime） |
| `UNKNOWN_SHEET` | warning | 来源Sheet 不存在 |
| `ENUM_NOT_IN_DATA` | warning | 枚举取值不在 samples |
| `UNKNOWN_SOURCE` | error | 候选表字段引用不存在源列 |
| `PK_NOT_UNIQUE` | error | 主键列唯一值数 < 有效行数（层级序号列豁免） |
| `UNKNOWN_TABLE` | error | 表关系引用不存在的表 |
| `RULE_NOT_WHITELIST` | error | 清洗规则不在白名单（trim/date_format/currency_unify/percent_convert/empty_policy/unit_unify/enum_map） |
| `UNKNOWN_CLEAN_FIELD` | error | 清洗规则作用列不存在 |
| `NO_BASIS_INFERENCE` | error | 业务含义含 推算/估计/假设/趋势外推/推测 但未在「无依据推断说明」标注 |

引用闭合基准 = 结构描述全部列 + 表头确认「列名修正」的回映射列名（`_header_fix_map`）。

### 3.4 analyzing2 — _run_analysis2（L1503–1771，最贵阶段）

**四 part 严格串行**，每 part：生成 → `validate_analysis2_parts --part P --data …
--structure … --analysis1 …` → ≤`fix_max_rounds` 轮修正 → part 级程序化兜底 →
opencode 兜底 → 通过后产物**注入下一 part prompt**（`prev_outputs`）。
`_DEPENDS_ON = {fields: structure, schema: fields}`；**chunks 无依赖**（只吃原始
结构描述 + analysis1，保纯净性）。

| part | prompt 模板 | 生成时额外注入 |
|---|---|---|
| structure | 分析2.结构骨架.prompt.md | dataset_ctx + _ANALYSIS2_TABLE_RULES + field_context（层级表时改 _hierarchy_model_context） |
| fields | 分析2.字段细节.prompt.md | 同上 + 前序 structure 产出（层级表：模型上下文+草案名清单，**不注入 field_context**——会诱导英文名） |
| schema | 分析2.schema.prompt.md | 同上 + 前序 fields 产出 + `_hier_blocks`（程序草案 JSON + 层级行路径前 4000 字符，「必须逐字段一致」） |
| chunks | 分析2.chunk.prompt.md | dataset_ctx + _ANALYSIS2_TABLE_RULES + `_chunk_biz_ctx`（业务上下文）+ 前序无 + `_entity_vocab_text`（实体词表） |

- `build_chunk_business_context`（L773）：analysis1 业务理解 + sheet 名 + 中文列名清单
  + 单位线索（**不含表名/字段英文名**）。
- `build_entity_vocab`（L987）：判断「业务实体枚举列」——5 信号：① type 非
  number/date/empty；② 枚举非空、unique_count < 总行数、≤200；③ 枚举值中 ≥30% 为
  业务字符串（排除纯数字、≥4 位数字开头、`^[A-Za-z]{1,3}[-_]\d{2,}$` 编码）；
  ④ 列名非 未命名列；⑤ sheet 不在黑名单（数据说明/汇总看板/校验看板/测试问题/字段说明）。
- part 修正 prompt 组成（L1608–1638）：`_build_fix_prompt`（修正.prompt.md +
  `_build_fix_context` + 错误清单 + 当前 JSON 全文）+ dataset_ctx +（chunks? 纯净性指令
  _CHUNKS_PURITY_INSTRUCTION + 业务上下文 + 词表；否则 field_context/层级上下文）+
  前序产出 + **本 part 模板全文**（输出结构要求，刻意不用 schema_analysis2.json——
  那会让 LLM 输出合并结构而非 part 结构）+ _ANALYSIS2_TABLE_RULES。
- **part 级程序化兜底**（超限后、opencode 前）：
  - chunks：`_repair_chunks_purity`（L207）——`_SCHEMA_TERM_RE`（建表/主键/CREATE TABLE/
    字段说明 等精确词组）+ `_EN_IDENTIFIER_RE`（`[a-z]+_[a-z_]{2,}` 下划线英文标识符）
    机械清除；替换后必须复校验通过才计入。
  - fields：`_repair_fields_unknown`（L284）——LLM 简写字段名 → analysis1 真实字段名
    （子串包含 / 去下划线归一化，**唯一匹配才改**，歧义不动）。
- 兜底后仍失败 → `_trigger_diagnose`（opencode）→ 通过则 **`continue`**（注释：
  break 会跳出 parts 循环跳过未生成 part 直接 merge 死循环）；不过 → RuntimeError。
- **merge**（L1686–1741，≤3 轮）：`merge_analysis2 --structure… --fields… --schema…
  --chunks… --name --out analysis2.json`；成功标志 = stdout 含「analysis2 已合并」。
  失败先试 `_repair_merge_fields`（L251：fields part「时间字段.类型」int/number → text
  等确定性修复）→ 免 LLM；不过再让 LLM 重写 **fields part**（带 merge 错误）。
  3 轮尽 → opencode（target 必须是 fields part——重跑 merge 会读 4 part 覆盖 opencode
  对 analysis2.json 的直接修复）。
  `merge_analysis2` 另有 `--skip-schema`：**降级模式**（产物无 `数据库schema与入库材料`
  键，处理说明标【降级模式】，render/validate 自动识别）。
- **post-merge jsonschema 循环**（L1744–1764）：`_validate_json_schema(a2,
  schema_analysis2.json)` ≤3 轮 LLM 修（英文键提示用 `_EN_CN_KEY_MAP`，L464，~20 键）→
  尽则 opencode（`validate_func` 函数式校验，不重跑 merge）。
- **render**：`render_assets --structure --analysis1 --analysis2 --output {ASSETS_DIR}
  --name {uuid} --dataset-name {中文名}` → `assets/{uuid}/`（确定性、可重跑覆盖；
  清理 analysis2 中不存在的孤儿 chunk topic）。

**part 校验错误码**（validate_analysis2_parts.py）：

| part | 错误码 |
|---|---|
| structure | `MISSING_SECTION`（缺 整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理 任一项） |
| fields | `MISSING_SECTION`、`UNKNOWN_FIELD`（字段不在 analysis1 逻辑模型）、`FEW_ALIASES`（用户说法 <3 个）、`HIER_TABLE_NAME`/`HIER_COL_NAME`（层级草案一致性） |
| schema | `CONSTRAINT_INVALID`（warning：长度/精度/标度非正整数、索引非法）、`CONSTRAINT_NULL`、`UNKNOWN_SOURCE`、`draft_errors`（见下） |
| chunks | `CHUNK_SCHEMA_DETAIL`（内容含 schema 术语）、`EMPTY_TOPIC`、`EMPTY_ANSWERABLE`（「可回答问题」必填，会被拼进 embedding 文本） |

### 3.5 validating2（validate_assets.py）+ 程序化兜底

每轮回调 `_post_fix`（重渲染 chunks）；最后一轮失败走 `_programmatic_fallback`
（ingest_service L1135）：① `_strip_table_prefixes`（L336：fields part 指标「涉及字段」
`fact_x.xxx → xxx`）→ 重 merge(check=False)；② `_repair_stat_units`（L361，**必须在
merge 后**）：对 STAT_UNIT_MISSING 指标注入单位——优先级 analysis1 字段语义单位 →
列名括号后缀 → 兜底「（计量单位待确认）」；重要指标判定 `UNIT_IMPORTANT_RE=
(额|收入|成本|利润|费用|值|量|金额)`，单位词表 `UNIT_KW={元,%,个,条,笔,次,家,户,件,万,
吨,公里,米,小时,天,人}`（列名+语义文本中任一命中即写结构化「单位」字段）；
③ 重渲染 + 重校验，`_error_count(out2)==0` 即判过（完全绕开 LLM）。

**错误码全集**：

| 错误码 | sev | 校验内容 |
|---|---|---|
| `SPEC_FIELD_UNKNOWN` | error | 说明书字段映射字段不在确认逻辑模型 |
| `METRIC_UNKNOWN_FIELD` | error | 指标「涉及字段」引用未知字段 |
| `RELATION_TABLE_UNKNOWN` | error | 表关系引用 schema 之外的表 |
| `RELATION_INCONSISTENT` | error | 说明书 vs schema 表关系双向不一致 |
| `CHUNK_TOPIC_MISMATCH` | error | chunk.json topic 不在 analysis2「检索Chunk」 |
| `CHUNK_SPEC_LINK` | error | chunk「关联说明书」≠ database-spec.md |
| `CHUNK_SCHEMA_DETAIL` | error | 内容含 CREATE TABLE/字段/表名/SQL/建表/主键/schema/VARCHAR/DECIMAL |
| `CONSTRAINT_INVALID` | warning | 长度/精度/标度非正整数；索引 ∉ none/index/unique |
| `ENUM_NOT_DOCUMENTED` | warning | 枚举值（≤50）在说明中提及 <一半 |
| `STAT_TIME_MISSING` | warning | 指标缺统计时间范围 |
| `STAT_SCOPE_MISSING` | warning | 指标缺口径范围 |
| `STAT_UNIT_MISSING` | warning/**error** | 缺单位；命中 `额/收入/成本/利润/费用/值/量/金额` → error；率/比/指数/系数/倍数/占比/百分比 天然豁免 |

`draft_errors`（schema part，层级表）：`HIER_TABLE_MISSING`/`HIER_COL_MISSING`/
`HIER_COL_MISMATCH`/`HIER_COL_EXTRA`（error）——分析2 表集合必须与 hierarchy.draft 完全一致。

### 3.6 materializing — materialize.py（`--only load|upload|relations` 可断点部分重跑）

1. **load_to_db.load_postgres**（L610；PG 路径；`--engine sqlite` 是遗留单表路径）：
   - `ensure_database`（maintenance 库 autocommit 建库）→ `CREATE SCHEMA IF NOT EXISTS
     "{uuid}"` → 逐表：
     - **层级分支**（schema 含 `hierarchy` 段，**列表**每层级 sheet 一元素）：
       `_read_hierarchy_table_rows` 按 `hierarchy.rows` 行号分流——层级行（非叶子）→
       `..._groups` 表，明细行（叶子）→ 明细表；id 自增派生；表头定位
       `data_start_row`（缺省 `min(row)-2`）。
     - **普通分支**：`_read_table_rows`——表名≠sheet 名时全 sheet 选「源列覆盖最多→
       行数最少」最优；`_find_header_row`（扫前 `max_scan=10` 行，匹配 ≥**50%** 源列数
       的最大者）；汇总行剔除（含 合计/总计/小计/Grand Total 或为 «—»/«-»）；装饰行
       （原始非空 <2）跳过；**合并单元格向下填充**（同列空值沿用上一行值）。
     - `qualify_create_sql`（db_utils：加 schema 限定 + 双引号标识符）→
       `_demote_nonunique_constraints`（L556：主键/unique 列存在 NULL（PK 隐式 NOT NULL）
       或重复值 → 从 CREATE 中剥离该列级 PRIMARY KEY/UNIQUE，打警告）→
       `DROP TABLE IF EXISTS` → CREATE → 执行「索引语句」→ `executemany` INSERT。
     - `_adapt_value`：空→None；VARCHAR strip；数字→字符串；INT/DECIMAL 收字符串强转
       （失败→None）。
     - **unpivot**：schema 含 `unpivot` 指令（year_columns/year_field/value_field/key_columns）
       → `_unpivot_rows` 宽转长（年份列头 → 行）；LLM 未生成时 `_auto_detect_unpivot`
       兜底（多指标指向同一源列 + 表头含 1900–2100 年份列）。
     - 回读 `SELECT COUNT(*)` 对账 → `assets/{uuid}/load-stats.json`
       （`{数据集, tables: {表名: {inserted, counted}}}`）。
   - `DATA_START_ROW = 5`（L26）**仅 sqlite 遗留路径**使用；PG 路径全部动态找表头。
2. **upload_assets.upload**：递归 `fput_object` 逐文件串行（无并发/无 multipart）→
   `s3://{bucket}/{uuid}/{相对路径}`；bucket 不存在自动建；写
   `minio-objects.json`（`{数据集, bucket, objects: {rel_path: s3url}}`）。
3. **save_relationships.save**：4 张 public 元数据表，单事务**先删后插**：
   - `asset_datasets(dataset_id PK, dataset_name, source_file, file_md5, is_active,
     inactive_reason, created_at)`（老表幂等迁移加后三列）；
   - `asset_tables(dataset_id, table_name, row_count ← load-stats counted)`；
   - `asset_files(dataset_id, rel_path, object_key, file_type)`（`chunks/` 前缀→chunk，
     否则按扩展名）；
   - `asset_chunks(dataset_id, topic, chunk_file, chunk_count=1)`。
   MD5 = excel 文件哈希（版本管理依据）。

### 3.7 vectorizing — vectorize_chunks.py（L155–265 主流程）

1. `collect_chunks`：遍历 `chunks/<topic>/chunk.json`（topic 排序），
   `chunk_content = data[内容]/[content]`，非空 `可回答问题` 数组 →
   `content += "。可回答的问题：" + "；".join(qs[:3])`；**raw = 文件原文逐字读取**
   （不重序列化）。chunk_id = topic。
2. **embedding**（瓶颈与脆弱点）：`text = topic + " " + content` →
   `call_embedding`（L47）：**urllib 单线程、每 chunk 一次 POST
   `{EMBED_URL}/v1/embeddings`、timeout=30s、零重试零退避**；
   文本超 `MAX_EMBED_CHARS=300`（L44；因 llama-server physical batch 256 tokens，
   中文≈2 字符/token，截断是**从头部截、尾部整段丢弃**——「可回答问题」最容易被切光）→
   截断。任何 RuntimeError 直接抛出：**全部 embed 完之后才动数据库**（L187–197 先攒
   rows 再连接），所以中途失败 = 本任务一条向量都没写（但 materializing 已完成：
   资产表有数据、向量表还是旧状态；事务回滚保持旧数据不坏）。
3. 单事务写库：`CREATE EXTENSION IF NOT EXISTS vector` →
   `CREATE TABLE IF NOT EXISTS public.asset_chunk_vectors(id BIGSERIAL PK,
   dataset_id, topic, chunk_id, content, embedding vector({dim}), tables JSONB,
   files JSONB, source_excel, answer_sql, raw JSONB, is_active BOOLEAN DEFAULT TRUE,
   UNIQUE(dataset_id,topic,chunk_id))` → 老表迁移 `ADD COLUMN IF NOT EXISTS
   answer_sql/raw/is_active` → `DELETE WHERE dataset_id=%s AND (answer_sql IS NULL OR
   = '')`（**保留 answer_sql 非空的人工知识行**）→ `executemany INSERT`
   （chunk_id=topic、tables/files/snapshot 来自 asset 目录、answer_sql=NULL）→
   **同名失效**：`UPDATE ... SET is_active=FALSE WHERE dataset_id IN (SELECT … FROM
   asset_datasets WHERE source_file=%s AND dataset_id<>%s)` + 同步
   `asset_datasets.is_active=FALSE, inactive_reason='同名文件新版本已上传（…）'`
   → commit。
4. `tables`/`files`/`source_excel` = 资产目录快照（database_schema.json 表名 /
   minio-objects.json keys / assets-index.json 来源Excel，缺失给空值）。
5. 注意：`vector({dim})` 按**首次**建表时的 dim 固化（dim 来自
   `settings.embed_dim=1024`）；换 embedding 模型改 dim 不会自动 ALTER，INSERT 会报错。

### 3.8 hierarchy（层级序号表，hierarchy.py，零 LLM）

序号列编码层级的报表式 Excel，5 步（spec 见 `docs/superpowers/specs/2026-08-15-*`）：
1. **parse**：`find_seq_col`（列名候选 序号/序/编号/no./# → 层级形态验证 → 特征评分；
   验证 = 模式族占比 ≥80% 且存在真实父子关系；模式族
   `pattern_of`：CHINESE 一(二)/PAREN 1.1/PLAIN 1/DOT/CIRCLED ①/LETTER A）→
   `classify_rows`（栈式按行序推断 level/parent/path；合计/总计/小计/Grand Total/—/-
   行剔除；**最深级别行统一标 is_detail**，叶子 path 含自身名，查询一律 `LIKE '组/%'`）
   → `sum_check`（上级行数值 ≈ 全部叶子后代之和 → `total`，否则 `attribute`）。
2. **draft 固定**（结构性约束，非提示）：`build_draft` 冻结两表——
   层级表 `{sheet}_groups`（id/序号/名称/层级级别/父级名称/路径 + 该级行非空并集列）
   + 明细表 `{sheet}`（叶子全数据 + 父级名称/路径 派生列）；LLM 只填字段说明/口径。
   字段名确定性清洗为 SQL 标识符（空格/全角括号→`_`，重名 `_2`，全非法 `列N`）；
   **「源列」保持中文原始列名**（load 按源列映射单元格）；类型固定（文本 VARCHAR /
   数值——裸类型 + 独立约束键，`_TYPE_MAP`；曾因内联 VARCHAR(200) 与 LLM 产物
   VARCHAR+长度键 校验死锁）。
3. **强制校验**：v2 阶段 `draft_errors`（§3.5 表）。
4. **两表装载**：`database_schema.json` 嵌 `hierarchy` **列表** → load 分流
   （§3.6 层级分支）。
5. **渲染标注**：说明书追加「层级结构」章节（逐 sheet）。

---

## 4. _fix_loop 通用契约（L1419–1499）

```
for round 1..settings.fix_max_rounds(3):
  ① schema_path 存在 → _validate_json_schema → error_lines（"缺少必填字段: …" +
     "⚠ 发现英文键（疑似 LLM 误用）" 提示，_EN_CN_KEY_MAP ~20 键）
  ② run_script(validate_cmd + ["--round", N, "--out", {report_dir}/校验报告-N.log], check=False)
  ③ _error_count(out)=stdout 里 `error=(\d+)` 计数 >0：
     优先读报告文件 [ERROR] 行；无 [ERROR] 前缀 → 报告前 50 行；文件缺失 →
     _extract_error_lines（逐行 re.search("error", line, IGNORECASE)）
  ④ error_lines 空 → 通过 return
  ⑤ _build_fix_prompt（修正.prompt.md：{上下文信息}=structure(+a1) + {错误清单} +
     当前 JSON 全文 + (schema 结构提示 if schema_path) + extra_rules + _PRESERVE_INSTRUCTION
     （只改错误处、不引入新错误）+ _JSON_INSTRUCTION）
     → chat(max_tokens=32000, temp 0.1) → 写回 → store.update(meta.fix_rounds=N)
     → post_fix_hook(N)（如重渲染 chunks）
  ⑥ round == 末轮 且 programmatic_fallback() 返回 True → 通过 return
循环尽 → _trigger_diagnose(opencode) → 通过则 post_fix_hook(0) return；否则
raise RuntimeError(f"{label} 修正超限（{n} 轮 + opencode 兜底均失败）")
```

**opencode 兜底**（`_trigger_diagnose` L1255，所有循环共用）：`opencode_url` 为空 →
直接 False（未开启）。`POST {url}/session` → `POST /session/{id}/message`
（parts=[{type:text,text:prompt}]，modelID=`settings.llm_model`，provider=openai，
HTTP 超时 **300s**）→ `_extract_opencode_result`（兼容 v1.18+ `parts[]`、旧版
`content[]`（取最后一个 text block）、纯 text/message/output/response 字段、字符串；
剥 markdown 围栏）→ 写回 **target 文件** → 文件名含 analysis1 时再过
`_repair_analysis1` → 重校验（`validate_func` 优先于 `validate_cmd`；cmd 追加
`--out 诊断修复报告.log`）→ 通过 True。
诊断 prompt（L1214）含：需修正文件路径 + 结构描述路径 +（analysis1 路径）+
**错误文本 `[:8000]`**；明示 opencode 容器无 Python、禁止 prompt 含 shell 命令、
后端会自动重校验。

---

## 5. 硬编码 prompt 块（ingest_service.py 常量）

- `STAGES`（L18）：7 阶段名列表。
- `_JSON_INSTRUCTION`（L21）：直接输出 JSON、键名严格用模板中文键。
- `_PRESERVE_INSTRUCTION`（L59）：逐条对照、只改错误位置、不得引入新错误。
- `_ANALYSIS1_EXTRA_RULES`（L49）：表头行号单整数或 null；枚举取值字符串数组
  （数字也转字符串）；表名/字段名英文小写下划线 + 单 Sheet 单表；「来源列」保持
  中文列名；所有含数据 Sheet 都要建模；未命名列不入字段语义。
- `_ANALYSIS2_TABLE_RULES`（L39）：表名/字段名与 analysis1 完全一致（禁中文/自造/
  dim_/fact_ 前缀）；主键 0/1 个（联合主键标 false+表说明注明）；表关系引用同名；
  schema「源列」=纯中文列名（禁 Sheet 前缀）；**所有字段引用禁表名前缀**（纯字段名）。
- `_CHUNKS_PURITY_INSTRUCTION`（L23）：chunk 内容禁表名/字段名/"字段"字样/SQL；
  「字段说明/数据字典」类 chunk **直接删除**不尝试改写；附 违规→合规 改写示例。

---

## 6. 常量速查表（全部数值）

| 常量 | 值 | 位置 | 作用 |
|---|---|---|---|
| `fix_max_rounds` | 3（env 1..10） | settings | 每个修正循环轮次 |
| `run_script` timeout | 600s | ingest_service L718 | 每个子进程脚本 |
| chat 重试 | 3 次，退避 2s/4s | llm_client | 任何异常都重试 |
| llm_timeout | 180s | settings | 单次 LLM 请求 |
| analyzing1/修正 max_tokens | 32000 | L1101/L1473 | 大 JSON 重出 |
| analysis2 各步 max_tokens | 16000（chat 默认） | settings | — |
| temperature | 生成 0.1 / 默认 0.2 | L1101 等 / settings | — |
| opencode 诊断 timeout | 300s | L1275 | — |
| 诊断 prompt 错误截断 | 8000 字符 | L1249 | — |
| embedding timeout | 30s / chunk | vectorize L64 | 零重试 |
| `MAX_EMBED_CHARS` | 300 | vectorize L44 | 截断（头部保留，尾部丢） |
| embed dim | 1024 | settings | 建表固化 |
| `ENUM_JUDGE_LIMIT` / `MAX_PARSE_ENUM_VALUES` / `FREE_TEXT_ENUM_PREVIEW` | 100 / 200 / 50 | parse_excel L28–30 | 枚举判定阈值/注入上限/自由文本示例 |
| `MAX_ENUM_VALUES` | 200 | render_assets L57 | 说明书枚举注入上限（超出标注「共N个仅展示前200」） |
| `DATA_START_ROW` | 5 | load_to_db L26 | 仅 sqlite 遗留 |
| `_find_header_row` | 前 10 行 / ≥50% 源列 | load_to_db L109 | PG 表头定位 |
| 汇总行剔除词 | 合计/总计/小计/Grand Total/—/- | load_to_db L158 | 行过滤 |
| 层级模式族占比 | ≥80% | hierarchy `_validate` | 序号列验证 |
| 实体词表 unique 上限 | 200 / ≥30% 业务字符串 | `build_entity_vocab` | 实体枚举列判定 |
| 层级行路径注入 | 前 4000 字符 | L1551 | schema part draft 块 |
| 僵尸清扫 | 1800s 阈值 / 30s 节流 | task_store | sweep_stale |
| 心跳 | 60s | ingest_queue | pending + current |
| 队列 poll | 1s（BLPOP）；Redis 错 1s 重试 | ingest_queue | FIFO |
| Redis TTL | 7 天 | task_store | 任务记录 |
| SSE 空闲 ping | 20s | routers/ingest | 防代理断连 |
| type 家族 | number:{number,integer,decimal}；date:{date,datetime} | validate_logical | TYPE_MISMATCH |
| `UNIT_IMPORTANT_RE` / `UNIT_KW` | `(额\|收入\|成本\|利润\|费用\|值\|量\|金额)` / {元,%,个,条,笔,次,家,户,件,万,吨,公里,米,小时,天,人} | ingest_service L409/411 | 单位缺失 → error 判定与注入 |
| render 回退 | VARCHAR→(255)，DECIMAL→(18,2) + 回退警告 | render_assets | 缺长度/精度 |
| unpivot 年份窗 | 1900–2100 | load_to_db | 自动检测 |

---

## 7. 目录布局与产物

**容器内**（backend settings）：
```
/work/uploads/{task_id}{.xlsx|.xls}        上传原件（成功/失败-重试前保留规则见 §1.4）
/work/{uuid}/                              work（中间产物，结束时删）
  结构描述.json  analysis1.json
  analysis2-{structure|fields|schema|chunks}-part.json
  analysis2.json（merge 产物）
  校验报告-{N}.log（validating1，每轮一份）
  诊断修复报告.log（opencode 兜底时）
/assets/{uuid}/                            assets（知识资产，成功保留）
  database-spec.md  database_metadata.json  database_schema.json
  assets-index.json  minio-objects.json  load-stats.json
  校验报告.md（validate_assets --out）  处理报告.md
  chunks/{topic}/chunk.json
```
- skill 侧 `DEFAULT_ASSET_OUTPUT` = 仓库根/`data/knowledge-assets`
  （scripts 上 4 级；容器内由 `--assets-dir` 明确指向 /assets）。
- 本仓库 `data/{5 个 uuid}/` 是 5 份真实数据集资产样本（中国景点 11 sheet/53 行/11 表/7
  chunk；企业融资 15 行/6 chunk；运动员 13 行；各学校假期 10 行；用户出行用车 5 行）
  ——全部「修正轮次 0、校验通过」，可当排查对照物。
- `chunks/{topic}/chunk.json` 字段：`topic/标题/内容/用途说明/来源Excel/关联说明书/可回答问题[]`。
- `database_schema.json` 字段：`database_name/tables[{表名,表说明,create_sql,
  columns[{源列,字段名,字段类型,长度?,精度?,标度?,主键?,索引?,枚举/单位 等}],表关系},
  清洗规则,导入说明,索引语句,schema约束回退警告,hierarchy?（列表）]`。
- `assets-index.json`：`dataset_id/数据集/来源Excel/说明书/说明书LLM版/schema/chunks[]`。

**幂等/断点续跑**：schema DROP→CREATE→重插；asset 表先删后插；MinIO 同名覆盖；
向量先删后插（但保留 answer_sql 非空行）；`materialize --only load|upload|relations`。
DB 全删后重跑 = 全量重算（**每次重新 embedding 全部 chunks**，无内容指纹跳过）。

---

## 8. 测试与调试

- **skill 侧**（改入库/检索逻辑先跑）：
  `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/ -v`
  （本地 python3 缺 openpyxl/pandas/xlrd/psycopg/minio → 先
  `python3 scripts/check_deps.py` 查看；容器内已装）。
- **backend 侧**：`test_ingest_delete_api`/`test_stats_api` 需真实 PG/MinIO/embedding，
  纯本地环境预期失败（已知）；检索 skill `locate_spec`/`quality_regression` 同理。
- 调试入口：
  - 日志：`logger.info("入库开始 task=… dataset_id=… file=…")`、每阶段一行、
    `run_script 耗时`（debug）、`LLM 调用 耗时/长度`（debug）、`入库成功/失败 … 总耗时`。
    排失败先 `docker logs` 里按 task_id grep。
  - work 目录失败时已删——复现建议临时保留（改 `_cleanup_ingest_temp`）或直接看
    `/assets/{uuid}` 是否残存。
  - opencode 兜底命中标志：`opencode 诊断: 创建 session …` / `修复后校验通过`。
  - 断点续跑：`python3 -m scripts.materialize --only load …` 等单步重跑（CLI 见各脚本
    `--help`；本仓库缺依赖时 parse/load/render 的 --help 起不来，看源码 argparse 段）。
- 提交约定：`feat:`/`fix:`/`docs:` + 中文；入库/检索逻辑改动放 skill 内（backend 只编排）。
- Comet：动代码前 `comet resume-probe . --stdin --json`（本 session 已执行，`none`）。

## 9. 已识别、未实施的优化点（讨论稿存档）

按影响排序，供下个 session 直接开干：
1. **A1 向量化**：`/v1/embeddings` input 支持数组 → 批量 + 2–3 次退避重试 + 单条失败
   可降级跳过；顺带 dim 变更告警（vector({dim}) 固化问题）。
2. **A2 chunks 并行**：`_run_analysis2` 里 chunks 无依赖，与
   structure→fields→schema 链并行，analysis2 墙钟省约 25%。
3. **A3 截断策略**：「可回答问题」挤在最尾部、共享 300 字符预算，内容一长问题被切光
   → 问题前置（或独立预算）。
4. **B1 修正全量重出**：大 JSON 每轮 32k token 重出；可试增量 patch 或加 finish_reason
   观测（当前截断无显式信号，靠 _repair_truncated_json 救）。
5. **B2 同内容重入跳过**：md5 已算（asset_datasets.file_md5），可前置指纹比对：
   文件+schema+chunks 指纹未变 → 只刷 relations，跳 load/upload/embed。
6. **B3 worker 并发**：单 FIFO 串行，大任务堵全队列；PG 每任务独立 schema，
   外部服务并发安全 → N worker（配置项）。
7. **B4 阶段计时**：run_ingest 只有总耗时 + fix_rounds，无每阶段耗时 → 进
   store.meta/处理报告；是 1/2/3 决策的数据前提。
8. 细节项：opencode_url 默认已配（兜底默认开启，config 语义需明示）；
   llm_retry_model 未用于入库链路；成功也删 excel（复跑需重传）；
   MinIO fput 串行；MAX_EMBED_CHARS/UNIT_KW 等硬编码。
