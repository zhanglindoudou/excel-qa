# DuSQL 试点测评工具集（scripts/eval）

## 用途

对系统（qa-backend 的真实 API）做端到端中文 NL2SQL 试点测评：下载 DuSQL 数据 → 选 5 库转多 sheet
Excel → 走系统真实 `ingest`/`ask` 全链路跑题 → gold SQL 在本地 sqlite 执行 → DeepSeek LLM 四分类
判定（correct/partial/wrong/unclear）→ 环节归因 → 生成 Markdown 测评报告。

被测对象是**系统真实行为**（跨库检索/rerank、SQL 生成、执行、总结），脚本不侵入系统代码，只通过
HTTP API 交互。

选库（`config.SELECTED_DBS`）：各学校假期（简单）、用户出行用车（简单）、运动员比赛记录（中等 JOIN）、
企业融资（中等 JOIN）、中国景点（复杂多表）。

## 前置

1. **系统在跑**：`EVAL_BASE_URL`（默认 `http://172.20.0.30:8000`）可访问，`/api/datasets/ingest`
   与 `/api/ask` 可用。
2. **LLM 判定 key**：在 `scripts/eval/.env` 配置 `LLM_API_KEY`（从 qa-backend 容器获取：
   `docker exec qa-backend env | grep LLM_API_KEY`），参考 `.env.example`；judge 用 DeepSeek
   （`EVAL_LLM_URL` / `EVAL_LLM_MODEL`，默认 deepseek-v4-flash）。
3. **Python 3.10+**：本仓库运行环境 `/data/tianjin/searchapi/y/bin/python3`；依赖仅标准库
   + `openpyxl`（转 Excel 用）。
4. 网络可访问 DuSQL 官方 CDN（仅首次 fetch 需要，已下载可跳过）。

## 三步用法

```bash
cd /data/excel-smart-qa
PY=/data/tianjin/searchapi/y/bin/python3

# 1. 数据准备：下载 DuSQL → 导出 5 库子集（csv + questions.json）→ 转 Excel → 重建 typed 金标 sqlite
$PY -m scripts.eval.fetch_dusql
$PY -c "import json, pathlib; from scripts.eval import convert_to_excel as c; from scripts.eval import config
for db in config.SELECTED_DBS:
    t = config.EVAL_DIR/'subset'/db/'tables'
    c.build_excel(db, t, config.EVAL_DIR/'excel'/f'{db}.xlsx')"
# typed 金标重建：官方 schema.sql 原文建表 + CSV 原样入库（README 默认路径）
$PY -m scripts.eval.db_gold rebuild
$PY -m scripts.eval.db_gold check   # 确认 5 库 typed sqlite 已生成

# 2. 跑题：5 库入库（真实 API，每库 5-15 分钟）→ 每库抽 ~10 道 gold 可执行题 → 逐题 ask
#    （ask 不带 dataset，走完整 RAG 检索路径）；断点续跑，结果写 data/eval_results.json
$PY -m scripts.eval.run_eval

# 3. 判定与报告：LLM 四分类判定 + 环节归因 + 统计，写 docs/superpowers/reports/2026-08-18-dusql-eval.md
$PY -c "import json; from scripts.eval import judge
judge.run(json.load(open('scripts/eval/data/eval_results.json')))"
```

说明：
- **typed 金标**：`db_gold.build_typed_gold` 逐条执行 DuSQL 官方 db_build 包的
  `schema.sql` 原文建表（`data/dusql/db_build/database/{库}/schema.sql`，
  `fetch_dusql` 下载的 Gyyz/DuSQL_DB_build 官方构建产物；同目录另有官方 typed
  `.sqlite` 作对账基准），保留列类型声明与表级 primary key / foreign key 约束；
  CSV 值**原样入库**、由 SQLite affinity 自动转换——纯数字串转数值、带单位串
  （'30度'/'35天'）保持 TEXT，与官方 typed sqlite 语义一致（含行序）。重建幂等
  （先删后建），可随时重跑；`rebuild --dbs 库名... --out 目录` 可指定子集与输出。
  旧无类型 `build_sqlite` 保留仅供测试/历史对比，不再作为金标路径。
- 第 1 步产物已在 `data/`（gitignore），重跑测评可跳过；金标重建（`db_gold
  rebuild` + `check`）随时可重跑以自检。
- 第 2 步会真实调用系统 API（入库 + 50 次 ask），耗时约 30-60 分钟。
- 第 3 步每次全量 50 次 LLM 判定调用（temperature=0，重试 3 次），可重复执行；报告含每题明细、
  环节归因、自动典型案例与统计。

## 产物

| 路径 | 说明 |
| --- | --- |
| `data/eval_results.json` | 全量原始结果：每库每题的 gold SQL、ask 返回（artifacts.sql/rows/answer、meta） |
| `data/subset/{库}/` | 5 库子集：`tables/*.csv` + `questions.json`（DuSQL 金标 SQL） |
| `data/excel/{库}.xlsx` | 库表转多 sheet Excel（入库用） |
| `data/gold/{库}.db` | typed 金标 sqlite（官方 schema.sql 建表 + CSV 原样入库，含表级 PK/FK；judge 执行金标 SQL 用） |
| `data/dusql/` | DuSQL 官方包与 db_build（含官方 typed sqlite/schema.sql） |
| `data/run.log` | run_eval 过程日志 |
| `docs/superpowers/reports/2026-08-18-dusql-eval.md` | 测评报告（judge 生成） |

## 成本量级

- **judge（LLM 判定）**：全量 50 次调用 × ~1-2k token ≈ 10 万 token 量级，DeepSeek 价约 1 元内；
  按题判定可拆（`judge.judge_one`），复查单题成本 <0.1 元。
- **run_eval**：50 次 ask + 5 次 ingest 走系统 API，LLM 成本由服务端承担；时长为主成本
  （ingest 每库 5-15 分钟，共约 30-60 分钟）。
- **fetch/convert/gold**：纯本地，无外部调用成本。
- 全部代码量小、无外部服务依赖（除被测系统与 DeepSeek），可随时重跑。

## 已知局限

- **typed 金标语义**：金标按官方 sqlite 引擎语义构建（affinity 原样入库），带单位文本列
  （'30度'/'19岁'）存储为 TEXT——「数字字面量 vs 带单位串」比较按 SQLite 存储类序
  （如 `年龄 >= 25` 对 '19岁' 恒假），这是 DuSQL 官方数据/引擎的固有限制，非本流程伪影；
  系统侧按 MySQL 语义做单位剥离 cast 反而可能与 typed 金标不一致（详见测评报告「金标口径」）。
- **judge 波动**：judge 模型为推理模型，temperature=0 下同题复跑仍有小幅波动（无类型金标下
  三次全量 correct 19/18/19；typed 金标全量重判 24/50）。复跑正确率 ±1-2 题（46%-50%）均属
  已知波动，报告以最后一次全量结果为准并附判定明细。
- **最终口径**：typed 金标全量判定 correct 24/50 = 48%（环节分布：检索失败 7 / SQL 生成失败
  8 / 结果错误 16）；无类型金标 38% 为历史伪影口径，已被替换。
- 测试：`python3 -m pytest scripts/eval/tests/ -v`（39 个，全绿）。
