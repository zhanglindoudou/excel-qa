# logical-modeling-analysis Specification

## Purpose
定义 LLM 第一次分析的行为契约：基于程序产出的 Excel 客观结构，输出业务理解、字段语义、候选逻辑模型与数据处理方案四类产物，供程序校验，形成可信逻辑模型的基础。
## Requirements
### Requirement: 业务理解输出
系统 SHALL 让 LLM 输出对数据集的业务理解，包括数据主题、数据用途、每个 Sheet 的业务职责、数据粒度（每一行表示什么）、业务对象与数据覆盖范围。

#### Scenario: 典型销售数据集
- **WHEN** 结构描述显示为包含地区、产品、日期与销量的多 Sheet 工作簿
- **THEN** 业务理解说明每行记录对应的业务粒度（如"某地区某产品某日期的销售记录"）及各 Sheet 职责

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

### Requirement: 清洗方案输出
系统 SHALL 让 LLM 输出数据处理方案（Cleaning Plan），仅含规则名称与参数（如去除空格、日期格式转换、金额统一、百分比转换、空值处理、单位统一、枚举值映射）；MUST NOT 生成任何程序代码。

#### Scenario: 清洗方案内容限制
- **WHEN** LLM 输出数据处理方案
- **THEN** 方案仅描述规则名称与参数，不含代码实现

### Requirement: 逻辑模型 schema 数据完整准确
候选逻辑模型 MUST 为每张候选表输出完整准确的 schema 数据：表名、表结构（完整字段列表）、每个字段的字段名与字段说明；该数据经程序校验确认后成为数据库说明书生成的字段级数据基础，MUST NOT 遗漏字段或含糊描述。

#### Scenario: 表 schema 完整性
- **WHEN** LLM 输出候选逻辑模型
- **THEN** 每张候选表包含完整字段列表（字段名 + 字段说明），与 Excel 客观结构中的列一一对应，无遗漏

#### Scenario: 校验后作为说明书基础
- **WHEN** 候选逻辑模型通过程序校验确认
- **THEN** 后续数据库说明书基于该 schema 数据生成，表名/表结构/字段名/字段说明与其保持一致

### Requirement: 分析结果结构化返回
系统 SHALL 要求 LLM 第一次分析结果以可解析的 JSON 结构返回（业务理解、字段语义、候选逻辑模型、清洗方案四部分），供程序校验。

#### Scenario: 结果可解析性
- **WHEN** 第一次分析完成
- **THEN** 返回结果为合法 JSON，且四部分内容完整可解析，无遗漏

