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

# 1. 数据准备：下载 DuSQL → 导出 5 库子集（csv + questions.json）→ 转 Excel → 建 gold sqlite
$PY -m scripts.eval.fetch_dusql
$PY -c "import json, pathlib; from scripts.eval import convert_to_excel as c; from scripts.eval import config
for db in config.SELECTED_DBS:
    t = config.EVAL_DIR/'subset'/db/'tables'
    c.build_excel(db, t, config.EVAL_DIR/'excel'/f'{db}.xlsx')"
$PY -c "from scripts.eval import db_gold, config
for db in config.SELECTED_DBS:
    t = config.EVAL_DIR/'subset'/db/'tables'
    db_gold.build_sqlite(db, t, config.EVAL_DIR/'gold'/f'{db}.db')"

# 2. 跑题：5 库入库（真实 API，每库 5-15 分钟）→ 每库抽 ~10 道 gold 可执行题 → 逐题 ask
#    （ask 不带 dataset，走完整 RAG 检索路径）；断点续跑，结果写 data/eval_results.json
$PY -m scripts.eval.run_eval

# 3. 判定与报告：LLM 四分类判定 + 环节归因 + 统计，写 docs/superpowers/reports/2026-08-18-dusql-eval.md
$PY -c "import json; from scripts.eval import judge
judge.run(json.load(open('scripts/eval/data/eval_results.json')))"
```

说明：
- 第 1 步产物已在 `data/`（gitignore），重跑测评可跳过；`fetch_dusql` 的 `explore` 参数可探查题目格式。
- 第 2 步会真实调用系统 API（入库 + 50 次 ask），耗时约 30-60 分钟。
- 第 3 步每次全量 50 次 LLM 判定调用（temperature=0，重试 3 次），可重复执行；报告含每题明细、
  环节归因、自动典型案例与统计。

## 产物

| 路径 | 说明 |
| --- | --- |
| `data/eval_results.json` | 全量原始结果：每库每题的 gold SQL、ask 返回（artifacts.sql/rows/answer、meta） |
| `data/subset/{库}/` | 5 库子集：`tables/*.csv` + `questions.json`（DuSQL 金标 SQL） |
| `data/excel/{库}.xlsx` | 库表转多 sheet Excel（入库用） |
| `data/gold/{库}.db` | gold sqlite（金标 SQL 执行用） |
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

- 金标 sqlite 建表无类型声明（BLOB affinity），文本列与数字字面量比较按存储类序（TEXT > 数字），
  与数值语义/MySQL 语义不一致，影响 17/50 题金标结果；修复方向见测评报告「金标口径问题与已知局限」
  （用官方 schema.sql typed 重建 + 单位剥离 cast）。
- judge 模型为推理模型，temperature=0 下同题复跑仍有小幅波动（三次全量 correct 19/18/19）。
- 测试：`python3 -m pytest scripts/eval/tests/ -v`（35 个，全绿）。
