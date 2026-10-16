# rank-and-distinct-sql-guidance 任务

## 1. 准备
- [x] 1.1 阅读 proposal 与 rag_pipeline._build_sql_prompt 既有规则 9/11(a)/11(b)/13，确认改动边界与冲突点
- [x] 1.2 补齐 delta spec 验收场景（全量排名/排名+前N/仅排序/NOT IN子查询不冲突；JOIN放大计数/占比去重/单表不过度DISTINCT/规则13互补）
- [x] 1.3 确认验收标准映射到 rank-and 两条 requirement

## 2. 实现 — T1 展示型排名名次列
- [x] 2.1 在 tests/test_rag_pipeline.py 写失败测试：断言 prompt 文本含「展示型排名需 RANK() OVER 名次列」关键指导；且不与规则 11(a) NOT IN 子查询禁窗口函数矛盾
- [x] 2.2 在 SQL_SYSTEM_PROMPT（非 _build_sql_prompt）插入规则 11c（展示型排名给名次列，显式声明不套用规则9的 LIMIT 1）
- [x] 2.3 跑 test_rag_pipeline.py 转绿（288 passed）+ TestComparisonOperatorConvention 守护 4 passed

## 3. 实现 — T2 去重计数 COUNT(DISTINCT)
- [x] 3.1 在 tests/test_rag_pipeline.py 写失败测试：断言 prompt 含「JOIN 后计数用 COUNT(DISTINCT 主键)」「占比分子分母均去重」「单表无展开不必 DISTINCT」指导
- [x] 3.2 在 SQL_SYSTEM_PROMPT 的 11c 之后插入规则 11d（计数先问会不会重复；声明与规则13互补）
- [x] 3.3 跑 test_rag_pipeline.py 转绿（296 passed）+ TestComparisonOperatorConvention 守护 4 passed
      注：11d 措辞避开 "→ \`" 字面序列，防止撑大 11c 段边界触发既有守护测试误报

## 4. 端到端验证
- [ ] 4.1 重启 backend 使 MAX_QUERY_ROWS=20000 生效并确认
- [ ] 4.2 清库重灌三库 → 重跑 BIRD 错题集 → 统计名次列/DISTINCT 命中率与 verdict 变化
- [ ] 4.3 记录新基线分数对比 46.67%

## 5. 收尾
- [ ] 5.1 跑 skill 全量测试套件并记录 passed/failed
- [ ] 5.2 勾选本文件所有任务并提交
