# asset-materialization Specification

## Purpose
将 excel-smart-qa 生成的知识资产落地到本地环境：结构化数据按 database_schema.json 导入 PostgreSQL、资产文件上传 MinIO，并保存数据集→表→文件→Chunk 的关联关系，供后续检索回溯使用。
## Requirements
### Requirement: PostgreSQL 结构化数据入库

系统 MUST 按 `database_schema.json` 中的建表语句与索引语句在目标 PostgreSQL 库中创建表与索引，并按 `columns[].源列` 映射从 Excel 读取数据写入对应表；入库完成后 MUST 回读行数并与写入行数比对，输出入库统计。

#### Scenario: 单数据集成功入库

- **WHEN** 提供有效的 database_schema.json 与对应 Excel 文件，且 PostgreSQL 连接可用
- **THEN** 目标库中创建 schema 定义的表与索引，写入全部数据行，回读行数与写入行数一致，并输出表名、写入行数、回读行数等统计

#### Scenario: 目标表已存在时重复执行

- **WHEN** 同一数据集再次执行入库
- **THEN** 不产生重复数据，表内数据与首次入库结果一致（幂等）

#### Scenario: 目标库与数据集 schema 不存在

- **WHEN** 目标 PostgreSQL 库或数据集 schema 尚不存在
- **THEN** 自动创建目标库与数据集 schema（幂等，重复执行不报错），随后正常建表入库

#### Scenario: 不同数据集同名表隔离

- **WHEN** 两个不同数据集包含同名表
- **THEN** 各自落在独立数据集 schema 下互不影响，均可正常入库并回读行数一致

#### Scenario: 连接或 schema 无效

- **WHEN** PostgreSQL 连接失败或 database_schema.json 缺少必需字段
- **THEN** 命令以非零退出码结束，不部分写入数据，并输出可读错误信息

### Requirement: MinIO 资产文件上传

系统 MUST 将 `data/knowledge-assets/<数据集名>/` 目录下的资产文件（说明书、索引、报告、Chunk 等）上传至指定 MinIO bucket，并输出文件名→对象路径（`s3://bucket/<数据集名>/<文件>`）的映射。

#### Scenario: 资产目录全部上传成功

- **WHEN** 资产目录存在且 MinIO 连接可用
- **THEN** 目录下全部文件上传至 bucket，输出每个文件的对象路径映射

#### Scenario: 已存在同名对象

- **WHEN** bucket 中已存在同名对象
- **THEN** 覆盖旧对象或按配置跳过，最终对象可访问，映射输出不产生歧义

### Requirement: 材料关联关系保存

系统 MUST 将数据集→表→文件→Chunk 的对应关系写入 PostgreSQL 元数据表，作为后续向量检索回溯的依据；关联关系 MUST 覆盖数据集基本信息、库表、资产文件与 Chunk 主题的对应关系。

#### Scenario: 入库与上传后生成完整关联索引

- **WHEN** 数据集完成 PostgreSQL 入库与 MinIO 上传
- **THEN** 元数据表记录数据集、其库表、其资产文件对象路径及其 Chunk 主题的对应关系

### Requirement: 幂等重复执行

材料落地全流程（入库、上传、关联关系保存）MUST 支持对同一数据集重复执行而不产生重复记录；重复执行结果与首次执行一致。

#### Scenario: 全流程重复执行

- **WHEN** 同一数据集第二次执行落地全流程
- **THEN** 库表数据、MinIO 对象与关联关系与首次执行结果一致，无重复记录

