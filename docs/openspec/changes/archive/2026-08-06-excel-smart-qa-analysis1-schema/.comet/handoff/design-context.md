# Comet Design Handoff

- Change: excel-smart-qa-analysis1-schema
- Phase: design
- Mode: compact
- Context hash: e0f7cf3310a2b2d290b81d4dbb870619db9c770fa52ceca77af804ac24fa1525

Generated-by: comet-handoff.sh

OpenSpec remains the canonical capability spec. This handoff is a deterministic, source-traceable context pack, not an agent-authored summary.

## docs/openspec/changes/excel-smart-qa-analysis1-schema/proposal.md

- Source: docs/openspec/changes/excel-smart-qa-analysis1-schema/proposal.md
- Lines: 1-26
- SHA256: c276e71a65a69f56c2c2608d47f78f49ba7d0486811b40f5d18de094a0e51b2c

```md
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

```

## docs/openspec/changes/excel-smart-qa-analysis1-schema/design.md

- Source: docs/openspec/changes/excel-smart-qa-analysis1-schema/design.md
- Lines: 1-51
- SHA256: 916cf7a6fdd5d3043374c2cb285e94a8940a4cb82663d54e55b1ac351b662a7e

```md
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

```

## docs/openspec/changes/excel-smart-qa-analysis1-schema/tasks.md

- Source: docs/openspec/changes/excel-smart-qa-analysis1-schema/tasks.md
- Lines: 1-17
- SHA256: 1b6a0a37039941eea38f25370167acae986f4356564bffb93561e29f02148316

```md
## 1. schema 扩展

- [ ] 1.1 扩展 `templates/schema_analysis1.json`：字段语义 items 新增可选 `来源Sheet`、`业务角色`（enum identifier/dimension/measure/attribute/time）；`字段类型建议` enum 细化为 integer/decimal/text/date/datetime/boolean/mixed
- [ ] 1.2 扩展候选逻辑模型字段 items：新增可选 `业务角色`、`来源Sheet`
- [ ] 1.3 更新 `tests/test_schemas.py`：新字段合法输出通过校验、业务角色非法 enum 校验失败、细化类型可接受

## 2. 程序校验适配

- [ ] 2.1 修改 `scripts/validate_logical.py`：类型一致性校验支持 number↔integer/decimal、date↔date/datetime 兼容映射
- [ ] 2.2 新增 `来源Sheet` 存在性校验（warning 级，可选字段缺失不报错）
- [ ] 2.3 更新 `tests/test_validate_logical.py` 相关测试

## 3. 验证与收尾

- [ ] 3.1 用 LNG 样例重新跑分析1（扩写 prompt 输出经 jsonschema 校验通过）
- [ ] 3.2 全量测试 `python -m pytest tests/ -q` 全绿
- [ ] 3.3 代码审查（review_mode standard 最终轻量审查）

```

## docs/openspec/changes/excel-smart-qa-analysis1-schema/specs/logical-modeling-analysis/spec.md

- Source: docs/openspec/changes/excel-smart-qa-analysis1-schema/specs/logical-modeling-analysis/spec.md
- Lines: 1-27
- SHA256: a886bee1b71f5e224b0eada71d600a768bb22f78743bf8bf949327957c3f72f1

```md
## MODIFIED Requirements

### Requirement: 字段语义输出
系统 SHALL 让 LLM 对每个字段输出：真实名称、来源 Sheet、字段说明、别名、单位、数据类型建议（细化至 integer/decimal/text/date/datetime/boolean/mixed）、业务角色（identifier/dimension/measure/attribute/time）、指标/维度分类、时间字段标记与主键候选，用于统一字段语义。字段语义的结构化输出 SHALL 包含来源 Sheet 与业务角色字段。

#### Scenario: 命名混乱的字段
- **WHEN** 原始列名含糊（如"amt"、"dt"）
- **THEN** 字段语义给出规范真实名称、说明、别名与单位建议，消除命名歧义

#### Scenario: 字段语义含来源与角色
- **WHEN** LLM 输出字段语义
- **THEN** 每个字段包含来源 Sheet 与业务角色（identifier/dimension/measure/attribute/time），且来源 Sheet 真实存在于结构描述

#### Scenario: 字段类型建议细化
- **WHEN** 结构描述推断字段为 number
- **THEN** 字段类型建议可细化为 integer 或 decimal，与结构描述推断类型兼容

### Requirement: 候选逻辑模型输出
系统 SHALL 让 LLM 输出候选逻辑模型（Candidate Logical Schema），包括：是否拆分多表、是否需要维表、主外键关系候选、是否需要宽表转长表、每张表包含的字段、主键候选、唯一键候选与表间关系候选。候选逻辑模型字段 SHALL 包含业务角色与来源 Sheet 信息。

#### Scenario: 宽表包含重复维度
- **WHEN** 单 Sheet 中维度信息随事实行重复出现
- **THEN** 候选逻辑模型给出拆分事实表与维表的方案及主外键候选

#### Scenario: 模型字段含业务角色
- **WHEN** LLM 输出候选逻辑模型
- **THEN** 每个字段包含业务角色（identifier/dimension/measure/attribute/time）与来源 Sheet，来源 Sheet 真实存在于结构描述

```
