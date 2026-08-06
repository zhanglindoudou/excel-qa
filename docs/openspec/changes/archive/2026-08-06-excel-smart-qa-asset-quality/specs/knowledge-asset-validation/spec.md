## ADDED Requirements

### Requirement: Chunk 检索命中率回归校验
系统 SHALL 提供对检索 Chunk 的命中率检测能力：以典型用户 query 集合（覆盖总览、实体、同义词、口径等查询类型）验证 Chunk 内容可被命中，并作为可复用测试纳入质量回归流程，防止 Chunk 质量退化。

#### Scenario: 实体类 query 命中
- **WHEN** 用户 query 含具体实体名（如站名、省名）或业务同义词
- **THEN** 该 query 能命中对应 Chunk，命中率不低于既定阈值

#### Scenario: 命中率回归测试
- **WHEN** 知识资产质量回归测试运行
- **THEN** 检测脚本输出各 query 的命中结果与总命中率，作为质量凭证

### Requirement: SQL 可达性回归校验
系统 SHALL 提供基于数据库说明书与 schema 的 SQL 可达性检测：以典型业务问题（聚合、分组、过滤、排序）验证说明书中的字段映射与指标规则足以生成正确 SQL，并作为可复用测试纳入质量回归流程。

#### Scenario: 典型问题 SQL 可达
- **WHEN** 质量回归测试运行
- **THEN** 对典型业务问题，说明书字段别名映射与 schema 字段足以支撑生成可执行 SQL，无缺字段

#### Scenario: 可达性报告
- **WHEN** SQL 可达性检测完成
- **THEN** 输出各问题的可达性与缺字段清单，作为质量凭证
