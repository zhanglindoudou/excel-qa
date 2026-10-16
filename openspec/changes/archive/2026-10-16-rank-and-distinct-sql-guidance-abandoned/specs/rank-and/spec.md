# rank-and

## Purpose

在 SQL 生成提示中补齐两类高频语义模式：展示型排名（结果需带名次列）与去重计数（COUNT DISTINCT），使生成的 SQL 在这两类问题上与标准口径一致。

## ADDED Requirements

### Requirement: 展示型排名产出名次列

系统 SHALL 在问题要求「排名 / 名次 / 排序并显示名次」且未限定只取前 N 时，在 SELECT 列表中包含窗口函数名次列（`RANK() OVER (ORDER BY <指标> DESC|ASC)`），而非仅使用 ORDER BY 排序。

#### Scenario: 全量排名展示
- **WHEN** 问题形如「按身高给 X 排名」「rank heroes by height」且不含「前N/top N/最X的N个」限定
- **THEN** 生成的 SQL 的 SELECT 中含 `RANK() OVER (ORDER BY <指标> ...)` 形式的名次列，且不附加 `WHERE rank <= N` 过滤

#### Scenario: 排名同时限定前N
- **WHEN** 问题既要求排名又限定「前5名」
- **THEN** SELECT 含名次列，且外层用该名次列过滤到 N 行（保留并列）

#### Scenario: 仅排序不要求名次
- **WHEN** 问题只说「按X排序列出Y」，未出现排名/名次语义
- **THEN** 仅使用 ORDER BY，不引入窗口函数（避免过度加列）

#### Scenario: 与既有 NOT IN 子查询规则不冲突
- **WHEN** 「前N」出现在 IN / NOT IN 子查询内部
- **THEN** 仍遵循既有规则 11(a)：子查询用最简 GROUP BY + ORDER BY + LIMIT，不使用窗口函数

### Requirement: 去重计数使用 COUNT(DISTINCT)

系统 SHALL 在统计「多少 / 数量 / 占比」且统计对象可能因 JOIN 一对多关系产生重复行时，使用 `COUNT(DISTINCT <实体主键>)`；计算比例时分子与分母均须基于去重后的实体集合。

#### Scenario: JOIN 放大下的元素计数
- **WHEN** 问题问「某类中有多少个不同的X」且 X 所在表需 JOIN 明细表（一次 JOIN 产生多行）
- **THEN** 计数使用 `COUNT(DISTINCT X.<主键或实体列>)`，不使用裸 `COUNT(*)`

#### Scenario: 占比分子分母均去重
- **WHEN** 问题问「X 占全部 Y 的百分比」且统计经 JOIN
- **THEN** 分子为 `COUNT(DISTINCT CASE WHEN <条件> THEN <实体主键> END)`、分母为 `COUNT(DISTINCT <实体主键>)`，禁止 JOIN 后直接对行数求比

#### Scenario: 单表无重复时不过度 DISTINCT
- **WHEN** 统计仅涉及单表且不存在一对多展开
- **THEN** 允许普通 `COUNT(*)` / `COUNT(col)`，不强制 DISTINCT（避免无谓开销与语义漂移）

#### Scenario: 既有比率规则保持有效
- **WHEN** 问题为完成率/达成率等跨表比率
- **THEN** 既有规则 13（分子分母各自独立聚合、禁止 JOIN 后直接 SUM）继续生效，本要求与之互补不矛盾
