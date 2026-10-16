# rank-and-distinct-sql-guidance 技术方案

## 上下文

SQL 生成集中在 `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py` 的 `_build_sql_prompt`（约 line 1478），以拼接字符串常量形式给出编号规则（规则 9/10/11/12/13/15…）。既有相关规则：

| 现有规则 | 内容 | 与本次关系 |
|---|---|---|
| 规则 9 | 「排名/前N/最高最低」→ 加 GROUP BY+ORDER BY+LIMIT；单榜单答案外层 `LIMIT 1` | **部分冲突**：只讲排序，未讲名次列；「LIMIT 1」纪律会压制全量排名 |
| 规则 11(a) | NOT IN/IN 子查询里的 Top-N：最简 GROUP BY+ORDER BY+LIMIT N，**禁用 RANK()/窗口函数** | 必须保留，新规则不得覆盖它 |
| 规则 11(b) | 外层主查询要 Top-N 时可用 `RANK() OVER + WHERE rank<=N` 保留并列 | 已覆盖「Top-N with filter」，未覆盖「全量标名次」 |
| 规则 13 | 比率分子分母各自独立聚合，禁止 JOIN 后直接 SUM | 互补：本变补「计数去重」，不重叠 |

约束：
- 项目有守护测试 `tests/test_rag_pipeline.py::TestComparisonOperatorConvention` 锁死「每个边界词全 prompt 只出现一种算子」——新增文本不得引入矛盾算子映射。
- Prompt 长度影响成本与注意力，新增须精炼。
- 已知局限 B3（qa-pipeline.md §16）：比率口径靠 prompt 规则、无结构性强制 → 本就是"结果错误主力"，本次是增量改善而非彻底解决。

## 方案

### 改动点：`_build_sql_prompt` 规则文本

在规则 11 之后插入两条新规则（编号顺延为 11c、11d，避免打乱既有 12/13/15 引用）：

```
11c. **展示型排名要给名次列**：问题要求「排名/名次/排出名次/rank」且未限定「前N/top N」时，
     SELECT 必须包含 `RANK() OVER (ORDER BY <指标> DESC)` 名次列，返回全量带名次的结果；
     仅 ORDER BY 不算完成排名（用户看不到名次）。此时不要加 LIMIT，也不套用规则 9 的「LIMIT 1」。
     若同时要求前N，则在外层用该名次列过滤（保留并列），见 11(b)。

11d. **计数先问会不会重复**：凡经 JOIN 的统计，先判断被计数的实体是否会被一对多展开成多行。
     - 「多少个不同的X / 涉及几个X / X 的数量」→ `COUNT(DISTINCT X.<主键>)`，禁止裸 COUNT(*)。
     - 「X 占 Y 的比例/百分比」→ 分子 `COUNT(DISTINCT CASE WHEN <条件> THEN <主键> END)`、
       分母 `COUNT(DISTINCT <主键>)`；不得对 JOIN 后的行数直接求比（会被放大）。
     - 单表且无一对多展开时不必强行 DISTINCT。
```

### 为什么不改代码逻辑

Prompt 层引导是用户选定方案。理由：确定性校验/后处理需枚举自然语言触发词并改写 SQL，误伤面大且难覆盖中文多样表达；而这两类模式本质是「模型不知道该产出什么结构」，用明确规则提示是最小有效改动。

### 验证策略

1. **单元级**：在 `tests/test_rag_pipeline.py` 断言 prompt 文本含新规则关键片段，且不与既有规则 11(a) 的禁窗口函数表述矛盾（守护测试风格对齐 TestComparisonOperatorConvention）。
2. **端到端**：清库重灌三库 → 重跑原错题集 → 对比名次列/DISTINCT 是否出现、judge verdict 是否由 wrong→correct。

## 备选方案与取舍

| 方案 | 否决原因 |
|---|---|
| 确定性检测+SQL 改写 | 需枚举中英触发词并解析改写 SQL，误伤风险高、维护成本大 |
| 改规则 9 内联进去 | 规则 9 已有「LIMIT 1」纪律，混入全量排名会产生自相矛盾；独立编号更安全 |
| 移除规则 11(a) 禁窗口 | 该约束源自真实踩坑（并列吞值致外层 0 行），移除会回归旧 bug |

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| 新规则与规则 9「LIMIT 1」冲突致模型困惑 | 11c 显式声明「此时不套用规则 9 的 LIMIT 1」，划清适用边界 |
| 过度使用 DISTINCT 致性能下降 | 规则明确「单表无展开不必 DISTINCT」，只在 JOIN 场景要求 |
| Prompt 变长影响注意力/成本 | 两条规则控制在 ~10 行内，不展开论述 |
| 与守护测试冲突 | 不引入任何比较算子映射，仅涉及结构与聚合函数 |
| LLM 仍不遵守（prompt 非硬保证） | 端到端测评量化实际命中率；未命中项记录为已知局限 B3 延续 |
