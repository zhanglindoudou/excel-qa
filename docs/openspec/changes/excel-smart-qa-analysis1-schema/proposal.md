## Why

`prompts/分析1.prompt.md` 已扩写为业务语义层（Business Semantic Layer）定位的完整提示词（六项任务、核心原则、硬性约束），要求 LLM 输出更丰富的字段信息：来源 Sheet、业务角色（identifier/dimension/measure/attribute/time）、细化类型建议（integer/decimal/datetime）。但 `templates/schema_analysis1.json` 仍是旧结构（字段语义仅 5 属性、候选模型字段仅 6 属性、字段类型建议 enum 仅 text/number/date/boolean/mixed），导致 LLM 按扩写 prompt 输出时无法通过 jsonschema 校验、结构化信息丢失。本 change 将扩写 prompt 与 schema 对齐。

## What Changes

- 扩展 `templates/schema_analysis1.json`：字段语义 items 新增 `来源Sheet`、`业务角色`；候选逻辑模型字段新增 `业务角色`；`字段类型建议` enum 细化为 `integer/decimal/text/date/datetime/boolean/mixed`
- 保持向后兼容：新字段可选（非 required），旧 LLM 输出仍通过校验
- 同步检查 `scripts/validate_logical.py` 类型一致性校验是否需适配细化类型（number→integer/decimal 映射）
- 更新 `tests/test_schemas.py` 与相关测试覆盖新字段

## Capabilities

### New Capabilities

<!-- 无：不引入新能力 -->

### Modified Capabilities

- `logical-modeling-analysis`: LLM 第一次分析的结构化输出扩展——字段语义含来源 Sheet 与业务角色、字段类型建议细化，与扩写 prompt 对齐

## Impact

- **代码**：`.opencode/skills/excel-smart-qa/templates/schema_analysis1.json`、`scripts/validate_logical.py`（如需）、`tests/test_schemas.py` 及分析1 相关测试
- **兼容性**：新字段可选，向后兼容；字段类型建议 enum 扩展不影响已通过校验的旧输出
- **范围边界**：不涉及分析2、schema_analysis2、Chunk、渲染；Analysis2 子工作流为独立 change
