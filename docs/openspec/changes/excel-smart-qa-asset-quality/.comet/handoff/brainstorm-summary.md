# Brainstorm Summary

- Change: excel-smart-qa-asset-quality
- Date: 2026-08-06

## 确认的技术方案

**Q1 输出目录调整**
- `render_assets.py`：`--output` 默认值改为 `data/knowledge-assets`（保留参数覆盖）
- `SKILL.md`：路径约定改 `data/knowledge-assets/<数据集名>/`
- `.gitignore`：加 `data/knowledge-assets/`
- 测试断言新路径

**Q2 schema 建表定义增强**
- `schema_analysis2.json` columns 增加可选约束：`长度`（VARCHAR）、`精度`/`标度`（DECIMAL）、`索引`（none|index|unique）
- `_render_create_sql` 渲染 VARCHAR(n)/DECIMAL(p,s)/UNIQUE/INDEX；缺约束回退默认（VARCHAR 255、DECIMAL 18,2）并记警告
- 测试断言约束渲染与回退

**Q3 处理报告行数**
- `render_processing_report` 复用 `corrected_total_rows(structure, analysis1)` 显示修正后有效行数
- 测试断言表头修正场景行数正确

**Q4 表头程序化兜底**
- `_build_sheet` 增加 `header_candidates`（1-based 候选表头行列表）
- `_header_heuristic` 增强：多候选时优先选「其后连续数据行非空率高」者
- `validate_logical.py` 可选读取 header_candidates（不存在维持现状）
- 测试断言候选正确、字段画像不污染

**Q5 质量回归测试**
- 新增 `tests/test_quality_regression.py`：内置 query 集合 + 业务问题集合
- 对样例资产断言命中率 ≥ 80%、SQL 缺字段 = 0
- 注意：query 集合按数据集专属，新数据集需换 query

**Q6 纳入未归档修改**
- 验证 `d8a824a`（表头修正修复）、`017b5f5`（分析2 prompt 增强）正确生效，作回归基线

## 关键取舍与风险

- [schema 约束依赖 LLM 给长度/精度] → 程序回退默认值 + 警告，不阻塞
- [header_candidates 不改选中逻辑] → 仅增强可确认性，不引入新误判
- [输出路径 BREAKING] → proposal 已标注，SKILL.md 更新说明
- [回归测试 query 按数据集专属] → 新数据集需人工换 query 集合，属合理预期

## 测试策略

- 单元：render/parse/validate 各自新增/更新断言
- 回归：质量回归测试（命中率 ≥ 80% + SQL 可达缺字段 = 0）
- 端到端：重新生成样例资产验证全流水线

## Spec Patch

无（open 阶段 3 个 delta spec 已覆盖全部需求）
