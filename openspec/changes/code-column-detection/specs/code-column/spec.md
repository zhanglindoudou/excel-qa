# code-column

## Purpose

识别「以数字存储但语义为标识符」的编码列（学号/区码/分机号/行政区划码等），使入库校验不再把 LLM 对这类列的 text 判定误报为类型冲突，避免修正死循环。

## ADDED Requirements

### Requirement: parse 阶段标记编码列

系统 SHALL 在字段统计中输出 `code_like` 布尔项：当某非空值集合全部由纯数字串组成，且其中存在至少一个「长度大于 1 且以 0 开头」的值时，标记该列为编码列（`code_like=true`）。

#### Scenario: 前导零定长编码列
- **WHEN** 一列非空值全为纯数字串，且多数值以 0 开头（如 NCESDist = '0691051'）
- **THEN** 该字段统计 `code_like` 为 true

#### Scenario: 混合前导零的短编码列
- **WHEN** 一列全为纯数字串，仅部分值有前导零（如 DOC 含 '00'/'01'…'78'）
- **THEN** 只要存在 ≥1 个前导零值，`code_like` 即为 true

#### Scenario: 普通数值列不标记
- **WHEN** 一列全为纯数字串但无任何前导零（如 Enrollment='1200'、AvgScrRead='450'）
- **THEN** 该字段统计 `code_like` 为 false

#### Scenario: 非纯数字列不标记
- **WHEN** 一列含非数字字符（如 'ABC'、'3.5%'、含字母）
- **THEN** `code_like` 为 false（非编码列形态）

### Requirement: 校验豁免编码列 number→text

系统 SHALL 在 validate_logical 的类型一致性检查中，当结构推断为 number、LLM 建议为 text，且该列满足「列名含编码语义词」**或**「字段统计 code_like=true」任一条件时，不报 TYPE_MISMATCH。

#### Scenario: 缩写编码列靠 code_like 豁免
- **WHEN** 列名为 'NCESDist'（词法不含 code/id）、结构推断 number、LLM 建议 text、code_like=true
- **THEN** 不产生 TYPE_MISMATCH 错误

#### Scenario: 词法命中仍豁免
- **WHEN** 列名为 'County Code'（词法含 code）、number→text
- **THEN** 不产生 TYPE_MISMATCH（与缺陷④行为一致，回归保护）

#### Scenario: 普通数值列仍报错
- **WHEN** 列名为 '运量'、无前导零、code_like=false、结构推断 number、LLM 建议 text
- **THEN** 仍报 TYPE_MISMATCH（防过度放宽）

#### Scenario: 旧 structure 无 code_like 键向后兼容
- **WHEN** 字段统计缺少 code_like 键（旧版 structure）
- **THEN** 视为 code_like=false，退化为纯词法判定，不抛异常
