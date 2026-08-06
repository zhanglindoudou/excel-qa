# Brainstorm Summary

- Change: excel-smart-qa-analysis1-schema
- Date: 2026-08-06

## 确认的技术方案

**D1 字段语义 items 扩展**（schema_analysis1.json，全部可选）：
- `来源Sheet`: string（可选）
- `业务角色`: enum [identifier, dimension, measure, attribute, time]（可选）
- `字段类型建议`: enum 扩为 [integer, decimal, text, date, datetime, boolean, mixed]
- 向后兼容：新字段非 required，旧输出仍通过校验

**D2 候选逻辑模型字段扩展**：
- 字段 items 新增 `业务角色`、`来源Sheet`（均可选）
- `来源列` 保持 required（引用闭合基准不变）

**D3 validate_logical 类型映射**（TYPE_MISMATCH）：
- number 家族：结构推断 number ↔ 建议 integer/decimal 兼容
- date 家族：结构推断 date ↔ 建议 date/datetime 兼容
- 其他不匹配仍报错

**D4 来源Sheet 校验**（warning 级）：
- 字段含来源Sheet 时校验真实存在；缺失不报错

## 关键取舍与风险

- [向后兼容优先（新字段可选）] → 旧输出不破，弱校验但核心字段仍 required
- [类型映射为白名单（仅 number/date 家族放宽）] → 防过度宽松

## 测试策略

- test_schemas.py：新字段合法通过、业务角色非法 enum 失败、integer/decimal 可接受
- test_validate_logical.py：类型映射兼容 + 不兼容仍报错、来源Sheet warning
- LNG 样例重跑分析1 验证 jsonschema 通过

## Spec Patch

无（open 阶段 delta spec 已覆盖 MODIFIED 字段语义 + 候选逻辑模型）
