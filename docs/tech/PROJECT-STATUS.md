# 项目状态与进展记录（excel-smart-qa）

> 本文是滚动更新的项目实况看板：环境、最新测评、当前问题、优化思路。
> 技术细节以 [qa-pipeline.md](qa-pipeline.md) / [ingest-pipeline.md](ingest-pipeline.md) 为准，本文只记「现在怎么样、卡在哪、下一步做什么」。
> 最近更新：2026-10-12

---

## 1. 一句话现状

全链路（入库 → 检索 → SQL → 执行 → 总结）已跑通，**DuSQL 50 题锁定直连基线 80%（40/50）**。
基础设施零失败；剩余失败经逐条终局归因：**有效天花板约 80~84%**，差距主要是 DuSQL 基准质量问题
（gold 自矛盾/歧义），非系统缺陷。详见诊断报告 §11。
✅ 测评方法已修干净（commit d68f60c）：`EVAL_ROUTING=locked` + `ask_existing()` 消除跨库路由抖动，
每项 SQL 层修复可得到 ~2 分钟出结果、可复现、可归因的干净 A/B（见 §9）。

### ⚠️ 重大部署脱节修复（2026-10-13，本轮最关键发现）
运行中的 `qa-backend` 镜像 `/app`（含 `ask_service.py`）是 **烤进镜像的旧 baked 代码**，
**根本不调用 `generate_candidates`**——即 v9~v26 引入的**多候选架构 + P1–P4 确定性纠错层从未在生产服务中运行过**。
skill 目录（rag_pipeline）虽是 bind-mount 最新，但 backend 编排层停留在升级前版本，导致：
- 离线/新进程能命中的 P4 等规则，线上全部不生效；
- 之前各版测评的「多候选收益」实际从未被真实服务兑现。
**修复**：运行时 compose（`/data/docker/docker-compose.yaml`，备份 `.bak.20261013_012313`）给 qa-backend
增加 bind-mount `仓库 docker/backend/app:/app/app`，重启后 backend 加载当前多候选+P1–P4 代码。
验证：日志出现「多候选完成 candidates=3 judge=True」「确定性纠错 notin_inner 生效」。
**教训**：改 skill 会随 bind-mount 热更新，但改 backend app 必须重建镜像或加 mount 才生效。

### 本轮新增确定性规则（commit 74699c1）
- **P5 极值单数 LIMIT 1**：「哪个X最Y」单数意图 + winner 有 ORDER BY 无 LIMIT → 补 LIMIT 1；
  复数（哪些/前N/排名）与已有 LIMIT 不触发。修好「中小学假期平均最多」Top1。
- **P6 双重否定方向**：「不属于…不到/不足/少于N…」= NOT IN(HAVING COUNT(*) < N)；内层 >=/> 反向纠正为严格 <。
- 守护测试 TestExtremeSingularLimit(4)+TestDoubleNegationDirection(3)，skill pytest 262→269 passed 零回归。
- 锁定直连测评：部署对齐 76% → 加 P5/P6 **78%（39/50）**，0 副作用。

### P7 带单位列换算（commit 346675a）
- 带单位列被 `CAST(REGEXP_REPLACE(col,...))` 剥皮后与未换算裸数比较（'1000万'→1000），
  按问题显式「数字+万/亿」阈值换算右值（→1e7）。gate 严格：仅 spec 声明万/亿 + 问题含单位词
  + 字面量明显未换算时触发。守护测试 TestCastUnitScale(4)，skill pytest 269→273 passed 零回归。
- 锁定直连测评：**80%（40/50）**，达工业目标线。






---

## 2. 运行环境（实测可用，2026-10-12 确认）

| 组件 | 容器 | 说明 |
|---|---|---|
| backend | `qa-backend` | 直连 `http://172.20.0.7:8000`，health ok |
| frontend | `qa-frontend` | — |
| PG | `pgvector-demo` | user `vector_admin` / db `excel_qa` |
| Redis | `my_redis` | db1 = 任务存储 |
| MinIO | `my_minio` | S3 API 在 **:9001**，console 在 :9000 |
| Embedding | `my_llmama_emb` | bge-m3-q8_0 |
| Rerank | `my_tei_rerank` | bge-reranker-base |
| LLM | DeepSeek 公网 | deepseek-v4-flash |

**访问注意**：宿主机有 `http_proxy=192.168.124.14:7890`，会劫持 Docker 内网 IP 导致 502。
从宿主机跑测评脚本必须先设 `no_proxy=...,172.16.0.0/12`。

**compose 位置**：运行时配置在 `/data/docker/docker-compose.yaml`（不是仓库里的 `docker/docker-compose.yml`）。
该目录在会话工作区外，改动需 `danger-full-access` 权限。

---

## 3. 最新测评结果（v24，2026-10-12 全新清库重跑 + 判定）

- 样本：5 库 × 10 题 = 50 题（gold SQL 均经 sqlite 预校验可执行）
- 代码基线：**v24**（含 v23 两块修复 + O3 证据闸门多表探测）
- 测评方法：清空 PG(5 schema+asset_*)/Redis db1/MinIO → 从源 Excel 重新入库 5 库 → 逐题问答 → judge（deepseek-v4-flash，temp=0，3判取2）
- 报告：[2026-08-18-dusql-eval.md](../superpowers/reports/2026-08-18-dusql-eval.md)；逐条诊断 [2026-10-12-v21-failure-diagnosis.md](../superpowers/reports/2026-10-12-v21-failure-diagnosis.md)

| 指标 | v24 |
|---|---|
| **正确率** | **76%（38 / 50）** |
| 空结果闸门 | 9 |
| 结果错误 | 10 |
| SQL 生成失败 | 0 |
| 入库/检索/总结/超时失败 | **0** |

### 准确率演进（诚实口径）
- typed 金标早期：48% → v6：62% → v21：68% → v22（跨库污染）：72% → v23：74% → v24：76% → **v25：72%**
- ⚠️ v24→v25 的 -4 全部来自 RAG 跨库路由抖动（idx5/9 落到不同 schema/选错表），**与本轮比率规则无关**；v23~v25 在同一水平带内波动，真实正确率约 74%±。judge 为推理模型同题复跑 ±1~2 题属正常。**总分已不足以分辨单项修复，须用 dataset 锁定直连测**。

### 修复要点（v23 + O3）
- **A 类算子去重**（v23）：规则15 设为唯一真源，删规则16 重复边界块；采用 DuSQL 惯例 最少→>、最多→<=。
- **列类型注入**（v23）：`load_column_types()` 读 schema.json 存储类型，真实列清单标注裸数值列[禁CAST] vs 带单位文本列[需剥]，根治 idx10 `regexp_replace(numeric)` 崩溃。
- **O3 证据闸门多表探测**（本轮）：`gate_empty_result` 改用 `_fetch_distinct_values_per_table` 逐表探测，JOIN 场景 WHERE 文本列在非首表时也能取到证据触发重试（治局限 C1）。
  - ⚠️ 诚实标注：本批 50 题里**无直接命中 O3 的空结果 JOIN 案例**（唯一空结果 JOIN 题 idx29 是 age CAST 问题，非首表文本列）。v24 相对 v23 的 +1 UP（idx5）经核查是 RAG 路由到正确中小学表所致，**非 O3 功劳**。O3 定位为健壮性/通用性改进，其正确性由单元回归保证，本测评未验证到直接分数收益。
- 守护测试 TestComparisonOperatorConvention(4)+TestColumnTypeInjection(3)+O3 gate 用例(1)，skill pytest 349→357 passed 零回归。


---

## 4. 本次解决的问题（基础设施类，已全部修复）

### 4.1 MinIO 端点解析错误（曾致入库全灭）✅ 根治
- **根因**：`qa-backend` 的 compose `extra_hosts` 写死 `myminio → 172.20.0.21`，而那是 **qa-frontend** 的 IP（9001 未开）→ 入库 materialize 阶段 `Connection refused`。
- **真正 MinIO**：`my_minio` = `172.20.0.13`，S3 API 在 :9001。
- **修复**（持久化进 `/data/docker/docker-compose.yaml`，备份 `docker-compose.yaml.bak.20261011_161735`）：
  - 删除 `qa-backend` 的 `extra_hosts: myminio→172.20.0.21`
  - 给 `my_minio` 加网络别名 `aliases: [myminio]`
- **验证**：重建后 `myminio` 经 Docker DNS → 172.20.0.13，S3 读写正常，端到端问答通过。**重启不再复发。**
- 注：`my_minio` 的 `hostname: myminio` 不生效于 Docker DNS（DNS 认容器名/别名），且 MinIO 拒绝带下划线主机名，故必须用无下划线别名。

### 4.2 测评脚本打不通系统 ✅
- 宿主机代理劫持 Docker 内网 IP → 加 `no_proxy` 绕过，直连 backend 正常。

---

## 5. 当前核心问题：SQL 语义层质量

入库、检索、rerank 已零失败，**瓶颈完全在 SQL 生成质量**。两类症状：

### 症状 A：空结果闸门（10 题，45.5%）
SQL 语法对、能执行，但返回 **0 行**。用户口语与库里实际存的值对不上，证据闸门重试也救不回。
- 深层原因（见 qa-pipeline §9.2 / C1–C3）：
  - 生成时 LLM **看不到库里真实样本值**，WHERE 取值靠说明书猜
  - 证据闸门只查 `tables[0]` 首表列，JOIN 其他表无证据
  - n-gram 子串启发式对别名/型号变体无感知

### 症状 B：结果错误（11 题，50%）
SQL 跑出数据，但数字与 gold 不一致。
- 深层原因（见 qa-pipeline B2/B3/C5）：
  - 比率/完成率口径靠 prompt 规则约束，无结构性强制（JOIN 放大分母等）
  - 聚合多聚/漏聚、HAVING vs WHERE 混淆
  - 执行成功后无合理性回检（比率>100%、维度缺失却返回单行等）
  - 过度收窄：如问「哪个省最多」只回 Top1 并自称「其他未查询无法提供」

---

## 6. 优化思路（下一轮候选，按性价比排序）

| # | 方向 | 治什么 | 落点 |
|---|---|---|---|
| O1 | **SQL 生成注入真实样本取值** | 空结果闸门 10 + 部分结果错 | `generate_sql`/`generate_candidates` prompt 组装前，按候选表列拉 DISTINCT 样本注入 |
| O2 | **比率/聚合口径结构化校验 + 执行后合理性回检** | 结果错误 11 | 新增执行后检查层：比率域、GROUP BY 完整性、TopN 是否被截断 |
| O3 | 证据闸门扩展到 JOIN 全表列 | 空结果 C1 | `_fetch_distinct_values` 支持多表 |
| O4 | 实体变体/别名词典增强 | 空结果 C2 | 改写/闸门的重叠判定引入同义映射 |
| O5 | 总结层「过度收窄」抑制 | 结果错误观感 | SUMMARY prompt：TopN 明确边界，不得自称「其他无法提供」当答案不完整 |

> 建议优先 O1 + O2：直接覆盖 21/22 失败项，且不引入数据特定硬编码（保持 v20/v21 通用性原则）。

---

## 7. 待办 / 风险清单

### 已完成（v23，commit 2d8cf04 / be55645）
- [x] A 类算子去重 + 向 DuSQL 惯例对齐（最少→>、最多→<=），守护测试锁死
- [x] 列类型注入（load_column_types），根治 regexp_replace(numeric) 崩溃
- [x] 「最少→>」通用化改造：评估后**不做**——无数据驱动信号，取舍固化于 qa-pipeline §7.4b
- [x] v23 全新清库重跑验证：74%，三失败环节全降

### 下一项优化候选（按性价比）
| # | 方向 | 治什么 | 落点 | 备注 |
|---|---|---|---|---|
| O1 | 比率型复合指标「每X平均Y」分子/分母识别 | B 类比值口径 | prompt 规则 + spec | ✅ **复活并部分落地**（commit 5a56c97），见 §6b |
| O2 | RAG 跨库路由稳定性 | DOWN 主因（测评噪声） | rerank top-k / 检索阈值 / 实体闸门收紧 | 部分属测评方法问题，可考虑锁定 dataset_id 直连做干净 A/B |
| O3 | 证据闸门扩展到 JOIN 全表列 | 空结果 C1 | `_fetch_distinct_values` 支持多表 | ✅ 已做（gate 改用 per_table 逐表探测）；本批测评无直接命中案例，属健壮性改进 |
| O4 | 总结层「过度收窄」抑制 | 结果错误观感 | SUMMARY prompt TopN 边界明确 | 小改 |

### 6b. O1 比率型复合指标——推翻旧结论后复活（2026-10-12）
**旧结论作废**：曾判「B 类复合口径不可修（gold 公式不自洽）」是以偏概全——只看了等待时间那几道确实矛盾的题。

**新证据**：DuSQL train+dev 全量统计，「每〔分母单位〕平均〔分子指标〕」句式共 231 例一致映射为 `度量列 / 计数列` 逐行相除：
- 每个城市平均服务用户 → `服务用户数量 / 覆盖城市数`（~12 例零变体）
- 每人每次骑车距离 → `人均骑车距离 / 人均骑车次数`
- 每栋楼户数 → `户数 / 楼栋数`；每场进球 → `进球次数 / 出场次数` …

**修复**：prompt 原只有公式形状 `SUM(A/B)`，缺「怎么定分子/分母」。新增子规则 + 三示例。实机（dataset 锁定消噪）验证 idx15/16 公式已正确改为 `AVG(avg_ride_distance / avg_ride_count)`。

**残留局限（诚实）**：
- idx15 数据 tie（秋/冬均 50000）仍判错，非公式问题；
- idx11/12「每日每人打车次数」因列名 `avg_taxi_count` 碰撞未转——prompt-only 在此遇瓶颈，若要根治需入库侧把比值关系写进 spec《指标计算规则》（未做）。

### 长期风险
- [ ] compose 改动仅在运行时 + 手工备份，建议纳入版本管理策略讨论
- [ ] 已知局限池详见 qa-pipeline §16（A1/A2/A3/B2/B3/C1–C5/D1/E1–E3）

---

## 8. 快速复现命令

```bash
cd /data/excel-smart-qa
export no_proxy="$no_proxy,172.16.0.0/12" NO_PROXY="$NO_PROXY,172.16.0.0/12"
export EVAL_BASE_URL="http://172.20.0.7:8000"
PY=/data/tianjin/searchapi/y/bin/python3

# 清库（PG schema + 注册表 + 向量 + Redis + MinIO）后再入库+跑题
$PY -m scripts.eval.run_eval            # 5 库入库 + 50 题问答，结果写 eval_results.json
$PY -c "import json;from scripts.eval import judge;judge.run(json.load(open('scripts/eval/data/eval_results.json')))"
```

---

## 9. 测评方法论：路由噪声与 dataset 锁定直连（关键，已落地）

**问题**：`run_eval` 走全 RAG 跨库检索（不指定 dataset），每次清库重跑都新建 schema，
RAG 对同一问题的落库随之抖动。实测 v23/v24/v25 每题可能命中不同 schema，导致 ±2 题
verdict 翻转，**完全淹没单项修复的真实信号**——总分升降大多不可归因于代码改动。

**已修（commit d68f60c）**：新增路由模式开关 + 锁定重问工具。

```bash
# 干净 A/B（默认 locked）：复用已入库 dataset，免重入库，逐题带 dataset_id 直连
EVAL_ROUTING=locked $PY -c "from scripts.eval import run_eval; \
  run_eval.ask_existing({'各学校假期':'<id>', '用户出行用车':'<id>', ...})"
# 端到端路由质量测法：走完整跨库检索
EVAL_ROUTING=routed $PY -m scripts.eval.run_eval
```

- `config.ROUTING_MODE`（env `EVAL_ROUTING`，默认 `locked`）控制是否透传 dataset_id；
- `run_eval.ask_existing({db: dataset_id})` 复用活着的 dataset 不重入库，~2 分钟出全部 50 题结果；
- 验证：locked 模式全 50 题命中正确目标库、跨库泄漏 0。

**锁定直连基线 = 72%（36/50，judge_v26_locked_stats.json）**：消除路由变量后的真实 SQL 层水平，
可复现、可归因。后续每项 SQL 层修复都用此法对比，不再被路由噪声误导。


