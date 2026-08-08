# rag-qa-answer Specification

## Purpose
端到端自然语言问答：用户用自然语言提问，系统经改写、检索、重排、SQL 生成与查询执行，返回带数据的业务回答。
## Requirements
### Requirement: 问答入口

系统 SHALL 接受用户提供的自然语言问题与可选数据集限定，并返回自然语言回答及支撑数据。

#### Scenario: 核心成功路径
- **WHEN** 用户提问「哪个地区销售额最高」并指定数据集
- **THEN** 系统返回包含具体地区、金额与对应 SQL 的自然语言回答

#### Scenario: 未指定数据集
- **WHEN** 用户仅提问不指定数据集
- **THEN** 系统检索全部数据集，并按命中 chunk 的关联说明书定位对应数据集的数据库说明书用于 SQL 生成

#### Scenario: 异步问答接口
- **WHEN** 用户经 HTTP 接口提交问答请求
- **THEN** 系统立即返回 task_id，随后可通过轮询接口获取阶段状态与最终结果

### Requirement: 查询改写

系统 SHALL 将用户原始问题经 LLM 改写为更适合检索与 SQL 生成的规范化表述。

#### Scenario: 口语化问题改写
- **WHEN** 用户输入口语化问题（如「咱家哪块卖得最好」）
- **THEN** 改写结果保留原意且包含业务术语（如「哪个产品类别销售额最高」）

#### Scenario: 改写服务不可用
- **WHEN** LLM 改写服务请求失败
- **THEN** 系统使用原始问题继续流水线，并标记改写失败（不中断）

### Requirement: 检索与重排

系统 SHALL 先向量检索 top-5，再经 rerank 排序取最相关 1 条。

#### Scenario: rerank 可用
- **WHEN** rerank 服务可用
- **THEN** 系统将 top-5 候选提交 rerank，返回相似度最高的 1 条

#### Scenario: rerank 不可用
- **WHEN** rerank 服务不可用或返回错误
- **THEN** 系统降级使用向量检索 top-1，并标记降级（不中断）

#### Scenario: 无相关命中
- **WHEN** 全部候选相似度低于阈值
- **THEN** 系统明确告知用户无法回答该问题，不生成 SQL

### Requirement: SQL 生成与执行

系统 SHALL 将用户问题、改写问题与命中的 database-spec.md 说明书交给 LLM 生成 SQL，并在 PostgreSQL 执行。

#### Scenario: SQL 生成并成功执行
- **WHEN** LLM 基于说明书生成合法 SQL 且查询成功
- **THEN** 系统执行查询并取得结果集

#### Scenario: SQL 生成失败或执行报错
- **WHEN** LLM 未生成 SQL 或查询抛错
- **THEN** 系统向用户返回可理解的错误信息，并附命中说明书内容（不静默失败）

### Requirement: 回答整理

系统 SHALL 将查询结果经 LLM 整理为自然语言回答。

#### Scenario: 结果整理
- **WHEN** 查询返回结果集
- **THEN** 系统将结果整理为简洁的中文回答，数字与查询结果一致

### Requirement: 可追溯性

回答 SHALL 附带支撑信息：命中 chunk、说明书来源、SQL 与查询结果。

#### Scenario: 附带支撑
- **WHEN** 系统返回回答
- **THEN** 回答附带命中的 chunk topic、来源 Excel 与执行 SQL

#### Scenario: 阶段进度可查
- **WHEN** 问答任务执行中（经异步接口查询）
- **THEN** 系统暴露当前阶段（改写/检索/重排/SQL 生成/查询执行/整理）及各阶段中间产物（改写后问题、命中候选、生成 SQL），供外部展示

