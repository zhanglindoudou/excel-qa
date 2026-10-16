# rank-and-distinct-sql-guidance

## Why

BIRD Mini-Dev 测评（三库×10题，剔除行数截断干扰后）暴露两类高频 SQL 语义缺陷，共 6 道错题：

**A. 「排名」类问题不产出名次列（3 题）**
- "Rank heroes by height" → 系统只 `ORDER BY height DESC`，缺 `RANK() OVER(...) AS HeightRank`
- "Rank schools by average Writing score" → 同上，且误加 GROUP BY+AVG 改变粒度

现有 prompt 规则 11(b) 只覆盖「Top-N **带过滤**」场景（`WHERE rank <= N`），未覆盖「给每行标注名次、返回全量排名」这一常见意图。属规格缺口。

**B. 「多少个不同的X」不去重（3 题）**
- "percentage of carbon in double-bond molecules" → 用 `COUNT(CASE WHEN...)` 而非 `COUNT(DISTINCT CASE WHEN ... THEN id END)`，JOIN 放大导致 81.36% vs 金标 38.81%
- "least numerous element" → 用 `COUNT(atom_id)` 而非 `COUNT(DISTINCT molecule_id)`，选出错误元素
- "how many schools ... Math > 400" → 用 `COUNT(*)` 而非 `COUNT(DISTINCT School)`

现有规则 13 只讲「比率分子分母各自独立聚合」，未明确「计数去重」这一独立模式。

### 为什么值得修（通用性）

中文业务同样高频命中：
- A 类："按销量排名""给我排出名次""第几名" —— 要求结果里带名次列，不是只要排序
- B 类："有多少个不同的客户""涉及几个产品""覆盖率/占比" —— JOIN 后 COUNT(*) 必然虚高

这两类的错误模式与语言无关，是 SQL 语义理解问题，修复对生产中文场景直接有效。

## What Changes

- **新增** prompt 规则：当问题要求「排名/名次/排序并显示名次」时，SELECT 中必须包含窗口函数名次列（`RANK() OVER (ORDER BY <指标> DESC)`），不得仅用 ORDER BY 代替；无 Top-N 过滤时不加 `WHERE rank <= N`，返回全量带名次结果。
- **新增** prompt 规则：当问题为「多少/数量/占比」且统计对象可能因 JOIN 产生重复行时，必须使用 `COUNT(DISTINCT <实体主键>)`；计算比例时分子分母均须 `COUNT(DISTINCT ...)` 或各自子查询，禁止 JOIN 后裸 `COUNT(*)`。
- **保留** 既有规则 11(a) NOT IN 子查询禁窗口函数的约束不变；新规则与之并存但适用场景不同（展示型排名 vs 子查询取集合）。
- **修正** 测评口径：`MAX_QUERY_ROWS` 由 500 提升至 20000，使超过 500 行的金标结果不再被截断误判。

## Impact
- 受影响的能力（capability）：rank-and（本变更新增，涵盖排名与去重计数两类 SQL 生成指导）
- 受影响的代码 / 配置：
  - `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py` — `_build_sql_prompt` 规则文本
  - `scripts/eval/_scratch/backend.env` — MAX_QUERY_ROWS=20000（已改）
- 兼容性 / 迁移 / 回滚：纯 prompt 文本增量 + 一个环境变量调大，无数据结构变更、无迁移；回滚还原文件即可。风险为 prompt 变长与规则冲突，需守护测试锁死不与既有规则矛盾。
