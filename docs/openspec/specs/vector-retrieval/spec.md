# vector-retrieval Specification

## Purpose
将 excel-smart-qa 生成的 Chunk 主题资产向量化并导入 pgvector，提供 CLI 与 HTTP 两种向量检索入口，命中结果可回溯到原始材料（数据表/MinIO 对象/原始文件），使知识资产可被直接检索使用。
## Requirements
### Requirement: Chunk 向量化导入

系统 MUST 读取 `data/knowledge-assets/<数据集名>/chunks/<topic>/chunk.json`，调用本地 embedding 服务将 Chunk 内容向量化，并写入 PostgreSQL pgvector 向量表；向量表 MUST 包含数据集、主题、Chunk id 与文本内容元数据。

#### Scenario: 单个数据集向量化成功

- **WHEN** 提供有效资产目录与可用的 embedding 服务（flm-embed :8006），且 pgvector 扩展可用
- **THEN** 全部 Chunk 写入向量表，每条记录含向量、文本内容与数据集/主题/chunk id 元数据，并输出写入统计

#### Scenario: 向量表不存在

- **WHEN** 目标向量表尚未创建
- **THEN** 自动创建 pgvector 向量表（含 `CREATE EXTENSION IF NOT EXISTS vector` 与向量列）后再写入

#### Scenario: 重复向量化同一数据集

- **WHEN** 同一数据集再次执行向量化
- **THEN** 不产生重复向量记录，表中数据与首次结果一致（幂等）

### Requirement: CLI 向量检索

系统 MUST 提供 CLI 检索入口：接收中文查询，调用 embedding 服务向量化后执行 pgvector 相似度检索，按相似度阈值过滤，输出命中 Chunk 及其数据集/主题信息。

#### Scenario: 中文查询命中相关 Chunk

- **WHEN** 运行 CLI 并传入与知识库内容相关的中文查询
- **THEN** 返回相似度超过阈值的 Chunk 列表，包含 Chunk 内容、数据集、主题与相似度分数

#### Scenario: 无命中或服务不可用

- **WHEN** 查询无相似结果，或 embedding 服务/数据库不可用
- **THEN** 输出可读提示并以非零退出码结束（服务不可用时）

### Requirement: HTTP 向量检索服务

系统 MUST 提供 HTTP 检索入口：启动轻量服务，暴露检索接口（如 `GET/POST /search`），复用与 CLI 相同的检索逻辑，返回结构化结果。

#### Scenario: 通过 HTTP 检索

- **WHEN** 服务运行中并向检索接口发送查询
- **THEN** 返回结构化 JSON 结果，包含命中 Chunk 列表及元数据

#### Scenario: 服务启动与关闭

- **WHEN** 启动或关闭服务进程
- **THEN** 启动后监听指定端口可响应请求，关闭后端口释放，无残留进程

### Requirement: 命中结果回溯

系统 MUST 在检索命中时提供回溯信息：结合关联关系元数据（数据集→表→文件→Chunk），输出命中 Chunk 对应的数据表名、MinIO 对象路径（如可用）与原始文件位置；关联关系元数据缺失时仅返回 Chunk 内容与主题信息。

#### Scenario: 有关联关系元数据时回溯

- **WHEN** 检索命中且该数据集的关联关系元数据已保存
- **THEN** 结果附带数据表名、MinIO 对象路径与原始文件位置

#### Scenario: 关联关系元数据缺失

- **WHEN** 检索命中但该数据集无关联关系元数据
- **THEN** 仍返回 Chunk 内容与主题信息，回溯字段置空并说明原因

