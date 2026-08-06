## Context

扩写的 `prompts/分析1.prompt.md`（业务语义层定位）要求 LLM 输出来源 Sheet、业务角色、细化类型，但 `templates/schema_analysis1.json` 仍是旧结构，LLM 输出无法通过 jsonschema 校验。本 change 对齐 prompt 与 schema。

## Goals / Non-Goals

**Goals:**
- schema_analysis1.json 支持扩写 prompt 的全部新字段（来源Sheet/业务角色/细化类型）
- 向后兼容：新字段可选，旧 LLM 输出仍通过校验
- 程序校验（validate_logical）适配细化类型

**Non-Goals:**
- 不涉及分析2/schema_analysis2/Chunk/渲染
- 不重写分析1 的业务逻辑

## Decisions

### D1: 字段语义 items 扩展（可选字段，向后兼容）
- `来源Sheet`: string（可选）
- `业务角色`: enum [identifier, dimension, measure, attribute, time]（可选）
- `字段类型建议`: enum 扩展为 [integer, decimal, text, date, datetime, boolean, mixed]
- **备选**：强制 required——破坏既有输出兼容，否决

### D2: 候选逻辑模型字段扩展
- 字段 items 新增 `业务角色`（可选）、`来源Sheet`（可选）
- **保持**：`来源列` 仍为必填（引用闭合校验基准）

### D3: validate_logical 类型一致性适配
- 结构描述推断 number ↔ 建议 integer/decimal 视为兼容（number 家族）
- 结构描述推断 date ↔ 建议 date/datetime 视为兼容
- 其余不匹配仍报 TYPE_MISMATCH

### D4: 校验新增可选检查
- 字段含 `来源Sheet` 时，校验其真实存在于结构描述（warning 级）
- 业务角色 enum 由 jsonschema 保证

## Risks / Trade-offs

- [扩写 prompt 与 schema 同步后仍需验证 LLM 实际输出] → 用 LNG 样例重新跑分析1 验证 jsonschema 通过
- [向后兼容字段为可选，弱校验] → 核心字段（列名/业务含义/类型建议）保持 required

## Migration Plan

1. 扩展 schema_analysis1.json（D1/D2）
2. validate_logical.py 类型映射（D3）+ 来源Sheet 校验（D4）
3. 更新测试（test_schemas.py 加新字段用例）
4. LNG 样例重新跑分析1 验证

## Open Questions

- 业务角色是否需要在后续分析2/渲染中透传并消费——可在 build 阶段结合 Analysis2 Workflow 确定，不影响本 change 的 schema 扩展
