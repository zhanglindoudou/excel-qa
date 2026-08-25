## MODIFIED Requirements

### Requirement: 子步骤顺序与依赖
系统 SHALL 按依赖顺序执行子工作流：Step A 说明书结构骨架 → Step B 说明书字段细节（依赖结构骨架确定的表清单）→ Step C schema/入库材料（依赖字段信息）；A→B→C 前序步骤未通过校验时不得进入后续步骤。Step D 检索 Chunk 仅依赖基础输入（结构描述与分析1 中的业务实体信息），不依赖 A/B/C 产出，可并行或先行执行。Step C 修正循环耗尽时系统 SHALL 进入降级模式而非终止流水线：其余子步骤与合并/渲染/校验继续执行，降级状态 SHALL 在产物与报告中标注。

#### Scenario: 依赖顺序保证
- **WHEN** Step A 存在 error 级问题
- **THEN** 后续 Step B/C 不执行，先修正 Step A

#### Scenario: 降级模式触发（步骤C失败）
- **WHEN** Step C 修正循环耗尽仍未通过校验
- **THEN** 系统进入降级模式：Step D 与合并/渲染/校验继续执行，产物缺 schema 键与 `database_schema.json`，处理报告与校验报告标注降级状态

### Requirement: 合并产物一致性
系统 SHALL 将各子步骤产物合并为 analysis2.json，其结构与单次整体生成的产物完全一致（数据库说明书/检索Chunk/数据库schema与入库材料/处理说明四部分），使下游渲染与一致性校验无需变更。处理说明可由合并脚本自动生成，无需 LLM 单独输出。降级模式（Step C 失败跳过）下合并产物 SHALL NOT 含「数据库schema与入库材料」键，SHALL 跳过完整 jsonschema 自检改用轻量章节校验（说明书章节齐全 + 检索Chunk 存在），处理说明 SHALL 标注降级状态与恢复路径。

#### Scenario: 合并产物结构不变
- **WHEN** 子工作流完成并合并
- **THEN** 合并后的 analysis2.json 通过 schema_analysis2.json 校验，结构与既有一致

#### Scenario: 降级合并产物豁免
- **WHEN** Step C 失败进入降级模式
- **THEN** 合并产物不含「数据库schema与入库材料」键，跳过完整 jsonschema 自检，处理说明标注降级状态

### Requirement: 数据库 schema 与入库材料输出
系统 SHALL 基于程序确认后的最终逻辑模型输出数据库 schema 与入库材料：表名、字段、类型、主键、外键、建表定义，以及源 Excel 列 ↔ 库字段 ↔ 类型/单位/清洗的入库映射，供后续建表与数据入库使用。schema 材料 SHALL 使后续入库程序能够按「表不存在则创建」的逻辑执行建表与数据入库。建表定义 SHALL 包含字段长度（VARCHAR）、数值精度与标度（DECIMAL）、索引标记，使 `create_sql` 为可直接执行的生产级建表语句。

#### Scenario: schema 与入库材料完整性
- **WHEN** 知识资产生成完成
- **THEN** 输出 `database_schema.json`，含每张表的建表定义与源列↔库字段映射，与最终逻辑模型一致

#### Scenario: 导入时表不存在则创建
- **WHEN** 后续入库程序依据 `database_schema.json` 向数据库导入数据
- **THEN** 对目标数据库中不存在的表，程序可按该 schema 的建表定义先创建表再导入数据

#### Scenario: 建表定义含字段约束
- **WHEN** 生成 `database_schema.json` 的建表定义
- **THEN** VARCHAR 字段包含长度、DECIMAL 字段包含精度与标度、主键与索引字段有明确标记

#### Scenario: 降级模式豁免（步骤C失败）
- **WHEN** Step C（schema/入库材料）修正循环耗尽仍未通过
- **THEN** 系统 SHALL NOT 输出 `database_schema.json`，SHALL 在资产索引与处理/校验报告中标注缺失，SHALL 禁止在降级数据集上执行入库/落地/向量化；恢复路径为重跑 Step C → 全量合并 → 重渲染

## ADDED Requirements

### Requirement: 分析2 Step D 独立性
系统 SHALL 允许 Step D（检索 Chunk）不依赖 A/B/C 子步骤产出独立执行（其输入仅为结构描述与分析1），可与 Step C 并行或先行；Step C 失败不阻塞 Step D 的产出与合并/渲染/校验。

#### Scenario: Step C 失败时 Chunk 仍产出
- **WHEN** Step C 修正耗尽进入降级模式
- **THEN** Step D 产出的检索 Chunk 资产照常生成、渲染与校验
