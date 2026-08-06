# Brainstorm Summary

- Change: excel-smart-qa-analysis2-workflow
- Date: 2026-08-06

## 确认的技术方案（4 步子工作流）

**Step A 说明书·结构骨架**（分析2.结构骨架.prompt.md）
- LLM 输出：整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理（6 章节）
- 校验：6 章节 key 齐全、表清单完整；修正 ≤3；写 analysis2-spec-structure-part.json

**Step B 说明书·字段细节**（分析2.字段细节.prompt.md）
- LLM 输出：字段说明与用户说法映射/指标计算规则/时间字段/业务词映射/SQL生成规则（5 章节）
- 校验：复用 _validate_spec_fields（字段存在、别名≥3）+ 5 章节 key 齐全；修正 ≤3；写 analysis2-spec-fields-part.json

**Step C schema/入库材料**（分析2.schema.prompt.md）
- LLM 输出：tables（含约束）+ 清洗规则
- 校验：复用 _validate_column_constraints + 源列存在；修正 ≤3；写 analysis2-schema-part.json

**Step D 检索Chunk**（分析2.chunk.prompt.md）
- LLM 输出：检索Chunk[]（含实体/同义词）
- 校验：复用 _validate_chunk_purity + 实体覆盖；修正 ≤3；写 analysis2-chunks-part.json

**合并**（scripts/merge_analysis2.py）
- 拼装 4 part 为 analysis2.json（四部分结构一致）；处理说明自动生成；jsonschema 自检

## 关键取舍与风险

- [说明书拆两步（表级/字段级）] → 每步 ≤2K token，11 章节完整覆盖
- [合并一致性] → jsonschema + 既有测试兜底，结构漂移即报错
- [子步骤间一致性] → 依赖顺序 + 各自校验 + 最终 validate_assets 兜底
- [处理说明自动生成] → 少一次 LLM 调用

## 测试策略

- merge_analysis2：合并结构正确（11 章节完整）、处理说明自动生成
- 子步骤校验：缺章节拦截、依赖顺序（Step A 失败则 B/C/D 不执行）
- 端到端：LNG 样例 4 步跑通 → 合并 → 渲染 → 一致性，下游无回归

## Spec Patch

无（open 阶段 delta spec 已覆盖 4 步子工作流/依赖顺序/合并一致）
