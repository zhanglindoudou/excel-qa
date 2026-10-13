---
change: unit-normalize-consistency
role: verification
date: 2026-10-13
---

# unit-normalize-consistency 验证报告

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
