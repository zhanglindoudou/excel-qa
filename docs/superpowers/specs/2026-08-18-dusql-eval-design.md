# DuSQL 试点测评设计 — 找弱点改进管线

日期：2026-08-18
状态：已确认
规模：试点（5 库 / ~50 题）

## 1. 背景与目的

对 excel-smart-qa 查数系统做一次基于公开测试数据的准确率测评，**目的是定位管线弱点并驱动改进**，不是产出对外宣传的分数。

判定口径：以 LLM judge 对「系统查询结果 vs 金标查询结果」的语义等价判定为准（不依赖列名一致），辅以系统自身 meta 标记做环节归因。

前置条件：测评前已清空全部历史数据（PG 20 schema + 元数据表、本地资产、MinIO 305 对象、Redis 242 键），系统处于空白状态，从零开始走全链路。

## 2. 数据源：DuSQL

- 出处：百度 EMNLP 2020（LIC 2020 语义解析任务），200 库 / 813 表 / ~23,800 题，覆盖 164 领域
- 特点：表名/列名为**中文**，多表 JOIN 与行/列计算类问题多——与系统中文业务调优场景最匹配
- 下载渠道优先级：OpenI 启智镜像（openi.pcl.ac.cn）→ GitHub 镜像仓库 → HuggingFace 整合版（lorinma/NL2SQL_zh，仅作兜底，需自行还原表数据文件）
- 不可达时：报告渠道验证失败与备选（CSpider Google Drive / 天池追一数据集），由用户决定换源

### 选库标准（5 库）

复杂度覆盖三档，保证环节诊断有区分度：

| 档位 | 形态 | 选库数 |
|---|---|---|
| 简单 | 单表，简单聚合/过滤（COUNT/SUM/WHERE） | 2 |
| 中等 | 2-3 表 JOIN + 分组/排序 | 2 |
| 复杂 | 多表 JOIN + 行列计算/嵌套/多条件（DuSQL 特色） | 1 |

每库取 ~10 题（优先简单到中等的常见业务问题，保留全部所需表）。

## 3. 总体流程

```
① 数据准备        ② 入库全链路       ③ 跑题收集         ④ 判定与诊断
DuSQL 下载         POST /api/ingest    POST /api/ask      LLM judge
选 5 库 × ~10 题   每库 1 个多sheet    （不带 dataset，    拿 gold 结果集
表→Excel           Excel 正常上传      走 RAG 全链路）     vs 系统结果
+ gold SQL 装载     记录入库结果        收集 sql/answer     判 对/错
到本地 sqlite                          + meta 标记         归类失败环节
```

### 3.1 数据准备

1. 下载 DuSQL，解析 5 个选定库的表数据（CSV）+ 问题 + gold SQL
2. 每库生成 1 个多 sheet Excel（一表一 sheet，sheet 名 = 表名，首行为列名）——对应系统「一 Sheet 一表」规则
3. gold SQL 与表数据装载进**本地 sqlite**（`scripts/eval/data/`），供执行 gold SQL 拿标准结果集；不动系统 PG

### 3.2 入库全链路

- 调 `POST /api/ingest`（multipart，file + dataset 名），轮询 `GET /api/ingest/{task_id}` 至终态
- 记录：每库入库成功/失败、耗时、修正轮数（`meta.fix_rounds`）
- 入库失败：报告该库「入库阶段失败」，记录错误，不再跑题（计入诊断：入库环节问题）

### 3.3 跑题

- 每题调 `POST /api/ask`（**不带 dataset**，测完整 RAG 检索路径），轮询至终态
- 收集：`artifacts.sql / answer / columns / rows / topic / source_excel` + 全部 `meta` 标记
- 超时策略：单题轮询超 5 分钟记 `timeout` 重试一次，仍超时按失败计

### 3.4 判定与诊断

- gold SQL 在本地 sqlite 执行拿标准结果集（失败/超时的 gold 题剔除并注明，不算系统错）
- 系统 SQL 在系统 PG（对应 dataset schema）执行拿结果集；系统 SQL 为空（未生成）则结果集为空
- LLM judge（DeepSeek）：输入 = 问题 + gold SQL + gold 结果集 + 系统 SQL + 系统结果集 + 系统 answer → 输出四分类 + 一句理由

## 4. 判定协议

### 4.1 judge 四分类

| 判定 | 定义 |
|---|---|
| `correct` | 结果集语义等价（同集合/同聚合值，顺序无关）；或结果集一致且 answer 表述无误 |
| `partial` | 数字对但口径简化（如只答了问题的一部分维度/漏了并列项）；或结果集一致但 answer 数字有误 |
| `wrong` | 结果集与 gold 实质不符（值/集合/聚合口径错） |
| `unclear` | judge 无法判定（gold 本身歧义/数据不足），不计入正确率分母 |

「部分正确」明确规则：**结果集至少包含 gold 结果的子集且无错误值** → partial；其余实质不符 → wrong。

### 4.2 judge prompt 要点

- 系统角色：严格的中文数据比对裁判
- 指令：先逐条比对两个结果集（数字/集合/聚合口径），再比对 answer 表述与数字，最后给四分类 + 理由
- 禁止：凭印象判定，禁止忽略结果集只看 answer
- 温度 0（判定确定性任务）

## 5. 环节归因（核心产出）

每题按以下优先级归因到失败环节（仅失败题参与分布统计）：

| 优先级 | 环节 | 归因依据 |
|---|---|---|
| 1 | 入库失败 | 该库入库任务 failed |
| 2 | 检索失败 | 任务 failed「无相关命中」/ 检索 0 候选（`meta.error` 无 SQL） |
| 3 | SQL 生成失败 | `sql_semantic_warning`（校验不过）或 `sql_retried_error`（执行失败重试后仍败）且无结果 |
| 4 | 空结果闸门 | `no_data`（有 SQL 但 0 行）/ `sql_retried_empty` |
| 5 | 结果错误 | judge = wrong / partial |
| 6 | 总结问题 | `answer_ok=false`；或 judge 判结果集一致但 answer 错误（抽检） |
| 7 | 超时 | 轮询超时 |

正确率分母：全部跑题数（剔除 `unclear` 与 gold 自身失败的题）。

## 6. 输出物

1. 测评报告 `docs/superpowers/reports/2026-08-18-dusql-eval.md`：
   - 总览：正确率（correct / (总 - unclear - gold失败)）、失败率、各环节失败占比
   - 明细表：每题（库/问题/judge 判定/归因环节/系统 SQL 摘要/gold SQL 摘要/meta 标记）
   - 典型案例集：按环节分组，每题含系统 SQL vs gold SQL 对照 + 一句话根因 + 修复方向
2. 评测脚本入库 `scripts/eval/`（可复跑）：
   - `fetch_dusql.py` 下载与选库
   - `convert_to_excel.py` 表转多 sheet Excel
   - `run_eval.py` 入库 + 跑题 + 收集（走 API）
   - `judge.py` LLM 判定 + 归因 + 报告生成
3. 数据文件 `scripts/eval/data/`（DuSQL 子集 + sqlite 文件，gitignore 或不入库）

## 7. 成本与时间

- 入库 5 次：每次约 5-15 分钟（LLM 分析 + 修正循环），共约 1 小时
- 跑题 50 次：每次约 1-2 分钟，共约 1-2 小时（串行，可并发加速）
- judge 50 次：约 15 分钟
- 合计约 2-4 小时（大部分为等待）；DeepSeek 成本估计几块钱

## 8. 风险与缓解

| 风险 | 缓解 |
|---|---|
| DuSQL 下载渠道不可达 | 实施第一步验证，备选镜像多；不可达则报告由用户定夺 |
| 多 sheet 入库外键关系推断不准 | 属被测环节，归因「入库说明书质量」，不绕过系统 |
| judge 主观性 | 四分类规则明确 + 温度 0；对存疑案例人工抽查（≤10 题） |
| 系统 SQL 在系统 PG 执行失败 | 归因 SQL 生成/执行环节，与 judge 无涉 |
| 入库 LLM 成本超预期 | 试点 5 库可控；若某库修正轮数异常多，记录后允许跳过该库 |

## 9. 完成标准

- 5 库全部入库尝试完成（含失败记录）
- ~50 题全部跑完并完成判定与归因
- 报告生成：总正确率 + 环节分布 + 典型案例 + 修复方向建议
