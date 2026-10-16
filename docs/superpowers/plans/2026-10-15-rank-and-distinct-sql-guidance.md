---
change: rank-and-distinct-sql-guidance
design-doc: openspec/changes/rank-and-distinct-sql-guidance/design.md
base-ref: 98fe96647cad8e80ee53c64b83cc1113a5f1cfa6
---

# 排名与去重计数 SQL 指导 实现计划

## 任务总览

| # | 任务 | 依赖 | 验收依据 |
|---|---|---|---|
| T1 | prompt 增规则 11c：展示型排名产出 RANK() 名次列 | - | spec: rank-and / 展示型排名产出名次列 |
| T2 | prompt 增规则 11d：JOIN 放大下用 COUNT(DISTINCT) | T1 | spec: rank-and / 去重计数使用 COUNT(DISTINCT) |
| T3 | 端到端验证（重启 backend + 清库重灌 + 重跑错题集） | T1,T2 | proposal 的测评口径修正与新基线 |

关键文件：`.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`。
**位置修正（T1 实测纠正）**：编号规则 9/10/11(a)/11(b)/12/13/15 位于模块级常量 **`SQL_SYSTEM_PROMPT`**（system prompt），**不在** `_build_sql_prompt` 函数体内——后者只产出 user prompt（问题+实体词+取值hint+说明书）。既有规则测试均断言 `SQL_SYSTEM_PROMPT`。新规则插入点在 `SQL_SYSTEM_PROMPT` 内紧跟 11(b) 之后（约 line 786）。
测试文件：`.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`（取完整 prompt 的方式：`SQL_SYSTEM_PROMPT + "\n" + _build_sql_prompt(...)`）。

## T1: 展示型排名名次列（规则 11c）

**目标**：让模型在「排名/名次」且无 Top-N 限定时输出 `RANK() OVER` 名次列。
**文件**：`scripts/rag_pipeline.py`（插入规则文本）、`tests/test_rag_pipeline.py`
**接口**：无函数签名变更，仅 `_build_sql_prompt` 返回文本中新增一段以 "11c." 开头的规则。
**必须遵守的兼容约束**：
- 不得改动既有规则 11(a)（NOT IN/IN 子查询禁用窗口函数）。
- 新规则须显式声明「此时不套用规则 9 的 LIMIT 1」，避免与规则 9 冲突。
- 不得引入任何比较算子映射（守护测试 TestComparisonOperatorConvention 锁死边界词唯一算子）。
**测试**（先失败）：断言 `_build_sql_prompt(...)` 返回串中包含排名指导关键片段（如 "RANK() OVER"、"名次列"），并断言规则 11(a) 的禁窗口函数表述仍存在于子查询语境。
**验收**：test_rag_pipeline.py 全绿；prompt 中新旧规则语义不打架（人工复读一遍）。

## T2: 去重计数 COUNT(DISTINCT)（规则 11d）

**目标**：JOIN 场景下的计数/占比强制走 COUNT(DISTINCT)。
**文件**：同 T1。
**接口**：`_build_sql_prompt` 返回文本新增以 "11d." 开头的规则段。
**内容要点**：
- 「多少个不同的X / 涉及几个X」→ `COUNT(DISTINCT X.主键)`，禁裸 COUNT(*)
- 「X 占 Y 的比例」→ 分子 `COUNT(DISTINCT CASE WHEN ... THEN 主键 END)`、分母 `COUNT(DISTINCT 主键)`
- 单表无一对多展开时不必强行 DISTINCT
- 声明与既有规则 13（比率分子分母独立聚合）互补
**测试**（先失败）：断言 prompt 含 COUNT(DISTINCT 相关指导关键词。
**验收**：test_rag_pipeline.py 全绿 + TestComparisonOperatorConvention 守护测试通过。

## T3: 端到端验证

**目标**：确认新规则实际生效并得到不被截断污染的新基线。
**步骤**：
1. 重启 qa-backend 使 `MAX_QUERY_ROWS=20000` 生效（env 已改，需 recreate 容器），curl 验证配置生效。
2. 清空 PG schema + public asset_* + redis(ingest:*/ask:*/task_index:*，勿动 bull:*)。
3. `EVAL_BASE_URL=http://172.20.0.7:8000 python3 -m scripts.eval.run_eval_bird --per 10`
4. `python3 -m scripts.eval.judge_bird --out scripts/eval/data/judge_bird_v2.json`；随后 `git checkout -- docs/superpowers/reports/2026-08-18-dusql-eval.md`
5. 对比新旧：A/B 类错题是否出现 RANK()/COUNT(DISTINCT)，verdict wrong→correct 数量，总分 vs 46.67%。
**验收**：产出新基线数字与命中率统计，写入 verification 报告。
