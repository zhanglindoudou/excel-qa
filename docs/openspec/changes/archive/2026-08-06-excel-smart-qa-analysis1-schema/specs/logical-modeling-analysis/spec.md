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
