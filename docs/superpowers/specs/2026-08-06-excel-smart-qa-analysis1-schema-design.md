---
comet_change: excel-smart-qa-analysis1-schema
role: technical-design
canonical_spec: openspec
archived-with: 2026-08-06-excel-smart-qa-analysis1-schema
status: final
---

# 分析1 扩写提示词与 Schema 对齐 技术设计

## 1. 背景与目标

`prompts/分析1.prompt.md` 已扩写为业务语义层（Business Semantic Layer）定位的完整提示词（六项任务：业务理解/表头确认/字段语义/候选逻辑模型/数据处理方案/无依据推断说明），要求 LLM 输出更丰富的字段信息。但 `templates/schema_analysis1.json` 仍为旧结构，LLM 按新提示词输出时无法通过 jsonschema 校验。本设计将 schema 与程序校验对齐到扩写提示词。

## 2. 现状约束

- 架构：opencode + skill 编排，LLM 输出经 jsonschema 校验 + validate_logical.py 业务校验
- 现有 schema_analysis1.json：字段语义 items 5 属性（列名/业务含义/字段类型建议/单位/枚举取值），字段类型建议 enum = text/number/date/boolean/mixed；候选模型字段 6 属性（字段名/来源列/字段类型/字段说明/单位/主键）
- 扩写 prompt 要求：来源Sheet、业务角色（identifier/dimension/measure/attribute/time）、类型细化（integer/decimal/datetime）
- 校验现状：validate_logical.py 的 TYPE_MISMATCH 按精确类型比对（number vs text 等）

## 3. 设计方案

### 3.1 字段语义 items 扩展（D1，全部可选）

`templates/schema_analysis1.json` 的 `properties.字段语义.items.properties` 追加：
```json
"来源Sheet": { "type": "string", "description": "字段来源的 Sheet 名，必须真实存在于结构描述" },
"业务角色": { "enum": ["identifier", "dimension", "measure", "attribute", "time"] },
"字段类型建议": { "enum": ["integer", "decimal", "text", "date", "datetime", "boolean", "mixed"] }
```
- `字段类型建议` enum **替换**（非追加）为 7 值——旧值 text/number/date/boolean/mixed 全保留，新增 integer/decimal/datetime
- 新字段均 optional（不加入 required），向后兼容

### 3.2 候选逻辑模型字段扩展（D2，全部可选）

`properties.候选逻辑模型.items.properties.字段.items.properties` 追加：
```json
"业务角色": { "enum": ["identifier", "dimension", "measure", "attribute", "time"] },
"来源Sheet": { "type": "string" }
```
- `来源列` 保持 required——引用闭合校验的基准不变

### 3.3 validate_logical 类型映射（D3）

`_validate_semantics` 的 TYPE_MISMATCH 判定改为家族兼容：
```python
TYPE_FAMILIES = {
    "number": {"number", "integer", "decimal"},
    "date": {"date", "datetime"},
}
def _type_compatible(inferred, suggested):
    if inferred == suggested:
        return True
    fam = TYPE_FAMILIES.get(inferred)
    return fam is not None and suggested in fam
```
- 结构推断 number ↔ 建议 integer/decimal → 兼容
- 结构推断 date ↔ 建议 date/datetime → 兼容
- text/mixed/boolean/empty：不在此白名单，按原逻辑（suggested != inferred 且非 mixed/empty 即报错）

### 3.4 来源Sheet 校验（D4，warning 级）

`_validate_semantics` 新增：字段语义项含 `来源Sheet` 时，校验其存在于 `_all_sheet_names(structure)`，否则 warning（UNKNOWN_SHEET）；缺失该字段不检查。候选逻辑模型字段含 `来源Sheet` 时同样校验（warning）。

## 4. 数据流

```
扩写分析1.prompt.md → LLM 输出（含 来源Sheet/业务角色/细化类型）
  → schema_analysis1.json jsonschema 校验（新字段可选，合法通过）
  → validate_logical.py（类型家族兼容 + 来源Sheet warning）
  → 通过 → analysis1.json（新结构）
```

## 5. 测试策略

| 层级 | 覆盖 | 断言 |
|---|---|---|
| schema | 新字段合法通过 | 来源Sheet/业务角色/integer 等通过 |
| schema | 业务角色非法 | enum 校验失败 |
| schema | 旧输出兼容 | 无新字段仍通过 |
| validate | 类型家族兼容 | number↔integer 不报错 |
| validate | 类型不兼容仍报错 | text↔number 报错 |
| validate | 来源Sheet warning | 不存在的 Sheet 报 warning |
| 端到端 | LNG 样例重跑分析1 | jsonschema + validate 通过 |

## 6. 风险与对策

- [新字段可选导致弱校验] → 核心字段（列名/业务含义/类型建议）保持 required
- [类型家族放宽过度] → 白名单仅 number/date 两族，text/mixed/empty 不放宽
- [业务角色下游未消费] → 本 change 只保证 schema 承载，消费在 Analysis2 Workflow（独立 change）落地

## 7. Spec Patch 记录

无——open 阶段 delta spec（logical-modeling-analysis MODIFIED）已覆盖。

## 8. 验收标准

1. schema_analysis1.json 支持 来源Sheet/业务角色/细化类型，且旧输出兼容
2. validate_logical 类型家族映射正确（number/date 家族兼容，其他不兼容）
3. 来源Sheet 存在性 warning 生效
4. 全量测试通过（93 + 新增）
5. LNG 样例重跑分析1 jsonschema + validate 通过
