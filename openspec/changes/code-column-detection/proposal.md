# code-column-detection

## Why

「编码列」指以数字存储、但语义是**标识符**而非可运算数值的列（学号、区码、电话分机、行政区划码、工号等）。这类列 LLM 正确地判为 text，但结构层按值形态推断为 number，`validate_logical` 要求两者一致 → 每轮报 TYPE_MISMATCH，LLM 无法两全 → **修正死循环**（3 轮 + opencode 兜底全失败），整库入库失败。

BIRD california_schools 触发的编码列：CDSCode / County Code / District Code / School Code / cds / NCESDist / NCESSchool / Ext / DOC / SOC。已提交的缺陷④用列名词法（含 code/id/no/编号…）只覆盖带这些词的列，漏掉缩写型编码列（NCESDist/DOC/SOC/Ext 等）。词法枚举不完，必须换判据。

不做的代价：任何含缩写编码列的表都无法入库；中文业务（身份证/邮编/行政区划码/工号/订单号）同样高频踩坑。

## What Changes

- **新增** parse_excel 字段统计项 `code_like`（bool）：parse 阶段全列扫描，若该列非空值满足「全为纯数字串」且「存在前导零值」则标记 `code_like=true`。这是编码列的强信号——真实数值不会以 0 开头。
- **修改** validate_logical 编码列判定：TYPE_MISMATCH 豁免条件从「仅列名词法」改为「列名词法 **或** 字段统计 `code_like=true`」。二者任一命中即允许 number→text。
- **保留** 既有安全边界：普通数值列（无前导零、列名无编码语义词）建议 text 仍报 TYPE_MISMATCH；注入防护不变。

## Impact
- 受影响的能力（capability）：code-column（本变更新增）、ingest-validation（消费方）
- 受影响的代码 / 配置：`.opencode/skills/excel-smart-qa/scripts/parse_excel.py`（产出 code_like）、`.opencode/skills/excel-smart-qa/scripts/validate_logical.py`（消费 code_like）
- 兼容性 / 迁移 / 回滚：code_like 为 structure 新增键，旧 structure 无此键时 validate 视为 False（退化为纯词法，等价缺陷④行为），向后兼容；回滚只需还原两文件，无数据迁移。
