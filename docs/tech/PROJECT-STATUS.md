# 项目状态与进展记录（excel-smart-qa）

> 本文是滚动更新的项目实况看板：环境、最新测评、当前问题、优化思路。
> 技术细节以 [qa-pipeline.md](qa-pipeline.md) / [ingest-pipeline.md](ingest-pipeline.md) 为准，本文只记「现在怎么样、卡在哪、下一步做什么」。
> 最近更新：2026-10-12

---

## 1. 一句话现状

全链路（入库 → 检索 → SQL → 执行 → 总结）已跑通，**DuSQL 50 题测评正确率 76%（v24，全新清库重跑）**。
基础设施（入库/MinIO/PG/Redis/检索/rerank）**零失败**；剩余失败集中在 **SQL 语义层 + RAG 跨库路由抖动**。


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
- typed 金标早期：48% → v6：62% → v21：68% → v22（跨库污染）：72% → v23：74% → **v24：76%**
- judge 为推理模型，同题复跑 ±1~2 题波动属正常，取最后一次全量为准。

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
| ~~O1~~ | ~~入库侧派生指标识别~~ | B 类复合口径 | — | **调查后放弃**：didi「等待时间」类题在 DuSQL 全量有 4 种不同 gold 公式（乘/除/裸avg/sum），同语义无一致规则，不可从数据或问题推导。见下 §6b |
| O2 | RAG 跨库路由稳定性 | DOWN 主因（测评噪声） | rerank top-k / 检索阈值 / 实体闸门收紧 | 部分属测评方法问题，可考虑锁定 dataset_id 直连做干净 A/B |
| **O3** | 证据闸门扩展到 JOIN 全表列 | 空结果 C1 | `_fetch_distinct_values` 支持多表 | ✅ 已做（gate 改用 per_table 逐表探测）；本批测评无直接命中案例，属健壮性改进 |
| O4 | 总结层「过度收窄」抑制 | 结果错误观感 | SUMMARY prompt TopN 边界明确 | 小改 |

### 6b. O1 为何放弃（2026-10-12 调查结论）
didi 库 B 类失败题的 gold 用复合公式（如 `日订单数量/人均打车次数`、`日订单数量*平均等待时间`）。核查发现：
- Excel 原始列是普通的人均值列，**无任何结构信号**指示"这两列该相除/相乘"；
- 全 DuSQL 数据集里「平均等待时间最短/最长」这类**同语义问题映射到 4 种不同公式**（乘、除以另一列、裸 avg、sum），gold 自身不一致；
- 故入库阶段 LLM 无可依赖信号可靠产出这些公式，即便猜中一种约定也与其他 gold 矛盾。**O1 无法命中目标，放弃。**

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
