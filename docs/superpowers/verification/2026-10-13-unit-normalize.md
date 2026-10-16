---
change: unit-normalize-consistency
role: verification
date: 2026-10-13
base-ref: feb943139a00c2a0b52d1ab04151919f1f288694
result: PASS
status: archived
archived: 2026-10-16
canonical-spec: openspec/specs/unit-normalize/spec.md
---

# unit-normalize-consistency 验证报告

## 测试执行（真实命令输出）

| 命令 | 结果 | 覆盖 |
|---|---|---|
| `pytest tests/test_load_to_db_postgres.py -q` | **17 passed** | T1/T2 折算+回滚 |
| `pytest tests/test_render_assets.py -q` | **47 passed** | T3 DECIMAL 强制 |
| `pytest tests/test_rag_pipeline.py -q` | **275 passed** | T4 不二次换算不变量 |

端到端实证（重入库后 PG 实查）：`revenue_ratio`=numeric `0.100000`、`registered_capital`=numeric `50000000.00 / 100000000.00`。

## 逐条核验

| # | requirement / scenario | 结论 | 证据 |
|---|---|---|---|
| unit-normalize/R1/S1 | '10%' → 0.1 | PASS | test_adapt_value_unit_normalize_percent_wan_yi + PG 实值 0.100000 |
| unit-normalize/R1/S2 | '5000万' → 50000000 | PASS | 同上 + PG 实值 50000000.00 |
| unit-normalize/R1/S3 | '288亿' → 28800000000 | PASS | 同测断言 |
| unit-normalize/R1/S4 | 非数字→NULL 不断表 | PASS | load 既有 None 用例未回归 |
| unit-normalize/R2/S1 | 未达标自由文本列不换算 | PASS | 度/米/千米仍走前导数字不缩放（load 测试） |
| unit-normalize/R3/S1 | spec 声明已标准化禁 CAST | PASS | prompt 分类指导 + render 标注 numeric 裸列禁包装 |
| unit-normalize/R4/S1 | 已标准化列跳过剥皮/二次换算 | PASS | TestStandardizedNumericNoDoubleScale（numeric 裸列 P7 模式不匹配） |
| rollback | QA_UNIT_NORMALIZE_ON_LOAD=0 恢复旧行为 | PASS | test_adapt_value_unit_normalize_rollback_switch |

## 发现的问题

| 级别 | 问题 | 处理 |
|---|---|---|
| minor | LLM draft 仍给单位列 VARCHAR，不靠 AI 自觉 | 已由 _coerce_unit_numeric 确定性兜底为 DECIMAL |
| 规格级发现 | 「对齐 gold 提升准确率」目标被证伪 | 见下 |

## 关键诚实结论：能力 PASS，但对 DuSQL 分数中性

新集 judge：标准化前 68% → 标准化后 66%（噪声内持平）。逐题 diff：变好 0、变差 1。

根因：DuSQL gold sqlite 把 `'10%'`/`'5000万'` 存为 TEXT，gold SQL `<= 0.1` 触发 sqlite
「TEXT 恒 > INTEGER」类型副作用返空；系统标准化后做真实数值比较返正确行，反与坏 gold 不符。
**即系统做了真正正确的计算，但基准不可信，judge 忠实于 gold 故判错。**

## 判定
- **实现 vs spec**：PASS —— 四条 requirement + 回滚全部有强证据（自动化测试 + PG 实值）。
- **原始动机（提分）**：证伪 —— gold 非有效数值基准；该目标应放弃，本能力保留为"真实语义正确"的工业做法。
- 无 FAIL、无未解释 UNVERIFIED → result = PASS。
## 实现核验（对照 spec）

| Requirement | 实现 | 测试 | 结论 |
|---|---|---|---|
| R1 入库按单位换算标准数值 | load_to_db._adapt_value + _maybe_unit_scale | test_adapt_value_unit_normalize_percent_wan_yi | PASS |
| R2 只作用达标列 | 沿用 parse 门槛；仅 %/万/亿 | 同上(度/米不缩放) | PASS |
| R3 说明书声明已标准化 | prompt 分类指导 + render DECIMAL | test_coerce_unit_numeric_* (render 47 passed) | PASS |
| R4 问答层不二次换算 | numeric 裸列无 CAST，P3/P7 模式天然不匹配 | TestStandardizedNumericNoDoubleScale | PASS |
| 回滚开关 | QA_UNIT_NORMALIZE_ON_LOAD | test_..._rollback_switch | PASS |

**端到端实证**：重入库后 PG 存储 `revenue_ratio`=numeric `0.1`、`registered_capital`=numeric `50000000/100000000`。系统对裸数值做真实比较，语义正确。测试全绿（load+render 64、rag 275）。

## 准确率影响（关键诚实结论）

新集 judge：标准化前 **68%** → 标准化后 **66%**（噪声内持平，未提升）。逐题 diff：变好 0、变差 1（医院老年占比，gold 边界类型怪癖）。

### 根因：gold 不做真数值比较
DuSQL gold sqlite 把 `'10%'`/`'5000万'` 存为 TEXT。gold SQL `利润占比 <= 0.1` 在 sqlite 中
「TEXT 与 INTEGER 比较，文本恒大于数字」→ 该条件对所有行 false → gold 返空。
系统标准化后 `0.1 <= 0.1` 命中真实数据 → 返 2 行 → 与 gold 空集不符 → judge 判 wrong。

即：**系统做了真正正确的数值计算，反而与"靠 sqlite 类型副作用得到空/全集"的 gold 不一致。**

## 判定

- **能力实现**：PASS —— 入库标准化按规格完整落地，是工业正确做法。
- **对 DuSQL 分数**：中性（无法提升，因基准不可信）。
- **spec 目标"对齐 gold"**：证伪——gold 非有效数值基准，此目标应放弃。

## 后续建议（供决策）
1. 保留本能力（真实语义正确），但**不以复现 gold 为目标**。
2. 若要"可评分的准确性"，需换用**数值自洽的评测集**（gold 用真数值存储/计算），或自建带可信金标的业务集。
3. 现有 DuSQL 的单位/百分比类题目属**坏标**，应从"待优化"清单剔除。
