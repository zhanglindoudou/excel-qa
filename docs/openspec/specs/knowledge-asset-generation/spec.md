# knowledge-asset-generation Specification

## Purpose
定义 LLM 第二次分析的行为契约：基于程序确认后的最终逻辑模型与结构信息，生成完整数据库说明书与检索 Chunk，以 JSON 与 Markdown 双份格式输出标准化数据知识资产。
## Requirements
### Requirement: 数据库说明书生成
系统 SHALL 让 LLM 基于程序确认后的最终结果生成数据库说明书，其定位是「给 LLM 的数据库使用手册」：不仅列出表与字段，还必须指导 LLM 用户说法对应哪个字段、查哪张表、表如何关联、单位与换算、数据如何计算、哪些 SQL 写法是错误的，使后续 LLM 少猜测、少写错 SQL、少算错结果。

#### Scenario: 说明书内容完整性
- **WHEN** 第二次分析生成数据库说明书
- **THEN** 说明书覆盖下述完整章节，字段与表均与最终逻辑模型一致

### Requirement: 说明书整体与表级说明
说明书 SHALL 包含数据集（Excel）整体说明（文件名称、业务主题、数据时间范围、包含的 Sheet 及各自作用）与数据库表清单（数据库表名、来源 Sheet、作用），并说明每张表每一行代表什么（数据粒度），防止重复统计。

#### Scenario: 数据粒度说明
- **WHEN** 说明书描述某张事实表
- **THEN** 明确写出该表每行代表的数据粒度（如"某地区+某年份+某油品类型的运输量"）

### Requirement: 字段级说明与用户说法映射
说明书 SHALL 对每个字段输出：Excel 原始字段与数据库字段映射、数据类型、单位、业务含义、是否可空、是否可求和/求平均、常用查询方式，以及用户可能使用的说法（业务别名），使 LLM 能将自然语言（如"运量"）映射到标准字段（如 `transport_volume`）。

#### Scenario: 业务别名映射
- **WHEN** 用户提问使用非标准名称（如"运量"）
- **THEN** 说明书中的字段别名映射使 LLM 能正确对应到标准字段

### Requirement: 单位、表关系与计算规则
说明书 SHALL 说明各字段单位及单位换算关系、表间关联方式（含应避免的错误关联方式，如用名称关联）、指标计算规则（明确哪些指标可直接 SUM、哪些不可 SUM 及正确计算方式，如同比/平均单价），避免生成"SQL 正确但业务结果错误"的查询。

#### Scenario: 不可求和指标
- **WHEN** 说明书描述同比率等非可加指标
- **THEN** 明确标注不可 SUM 及正确计算方式（如按本期/上期值重算）

### Requirement: 字段分类与口径说明
说明书 SHALL 对字段进行分类（维度/指标/标识/说明），并说明统计口径（如是否含税、自然年/财务年、合计口径）与特殊数据处理规则（如"-"表示无数据、空白表示缺失、"合计/其中"行不能重复求和），防止口径误解导致错误回答。

#### Scenario: 合计与其中行
- **WHEN** Excel 中存在"合计"行与其下"其中"子项
- **THEN** 说明书明确"合计"与"其中"不能同时求和，防止重复统计

### Requirement: 时间字段与业务词映射
说明书 SHALL 说明时间字段的业务语义（用户询问"某年数据"时应使用哪个时间字段），并提供常见业务词与数据库字段的对应关系表，帮助 LLM 理解自然语言查询。

#### Scenario: 时间字段选择
- **WHEN** 用户询问"2025 年的数据"
- **THEN** 说明书指示使用业务统计时间字段而非报表生成日期字段

### Requirement: SQL 生成规则
说明书 SHALL 包含 SQL 生成规则（如默认只查有效数据、查询名称需关联维表、指标使用正确聚合、金额默认单位与小数位、不返回内部编码等），直接指导 LLM 写出正确 SQL。

#### Scenario: SQL 规则可用性
- **WHEN** 后续 LLM 依据说明书生成 SQL
- **THEN** SQL 遵循说明书中的查询与聚合规则，避免错误写法

### Requirement: 检索 Chunk 生成
系统 SHALL 为每个数据集（Excel）生成面向检索的 Chunk 描述：按业务主题拆分，每个 Chunk 聚焦一个业务主题，描述该主题对应的业务用途与覆盖信息，供 RAG 检索定位；Chunk 内容 MUST NOT 涉及数据库/表/字段等 schema 细节。

#### Scenario: Chunk 主题聚焦
- **WHEN** 一个 Excel 覆盖多个业务主题
- **THEN** 拆分为多个 Chunk，每个 Chunk 聚焦单一业务主题，不混杂其他主题内容

### Requirement: Chunk 仅作检索描述
每个 Chunk MUST 用于描述其对应数据集（Excel）的业务用途与覆盖信息：说明该 Excel 是做什么的、覆盖的数据主题/范围及尽可能全面的相关信息，供用户 query 精准检索命中；Chunk 内容 MUST NOT 包含数据库/表/字段等 schema 细节（该内容属于数据库说明书职责）。

#### Scenario: 用户 query 命中 Chunk
- **WHEN** 用户提出与该 Excel 业务场景相关的自然语言问题
- **THEN** 通过该 Excel 的 Chunk 内容可精准匹配命中，命中后即定位到对应数据库说明书

### Requirement: Chunk 与说明书一一对应
每个 Chunk MUST 与数据库说明书一一对应（同一 Excel 的多个 Chunk 同属一份说明书），并携带关联元数据：来源 Excel 标识与关联数据库说明书标识，保证「检索命中 Chunk → 定位对应数据库说明书 → 转 SQL 查询」链路可衔接。

#### Scenario: Chunk 回溯说明书
- **WHEN** 检索系统命中某个 Chunk
- **THEN** 通过该 Chunk 的元数据可定位到其来源 Excel 对应的唯一 database-spec，供后续生成 SQL

### Requirement: 基于确认结果生成
系统 SHALL 仅基于程序确认后的最终结果（Excel 客观结构、最终逻辑模型、最终字段信息、最终表关系、数据校验结果、数据清洗记录）生成知识资产，MUST NOT 引入原始 Excel 之外的编造信息。

#### Scenario: 无依据内容拦截
- **WHEN** LLM 输出的说明书包含最终逻辑模型中不存在的字段或指标
- **THEN** 该内容在后续校验阶段被识别为无来源内容

### Requirement: 数据库说明书双份输出
系统 SHALL 让数据库说明书分别输出两份内容一致的版本：面向人读的 Markdown（数据库说明书）与面向 LLM 消费的结构化 JSON（database_metadata.json），两者核心内容保持一致、仅格式不同。

#### Scenario: 说明书双份输出
- **WHEN** 数据库说明书生成完成
- **THEN** 输出 `database-spec.md`（人读版）与 `database_metadata.json`（LLM 版），核心内容一致

### Requirement: 检索 Chunk 输出（仅 JSON）
系统 SHALL 让每个检索 Chunk 仅输出一份结构化 JSON 文件（`chunk.json`），内容与说明书保持一致性校验；不要求输出 Markdown 版本。

#### Scenario: Chunk JSON 输出
- **WHEN** 检索 Chunk 生成完成
- **THEN** 每个 Chunk 输出 `chunks/<topic>/chunk.json`，无对应 Markdown 文件

### Requirement: 数据库 schema 与入库材料输出
系统 SHALL 基于程序确认后的最终逻辑模型输出数据库 schema 与入库材料：表名、字段、类型、主键、外键、建表定义，以及源 Excel 列 ↔ 库字段 ↔ 类型/单位/清洗的入库映射，供后续建表与数据入库使用。schema 材料 SHALL 使后续入库程序能够按「表不存在则创建」的逻辑执行建表与数据入库。建表定义 SHALL 包含字段长度（VARCHAR）、数值精度与标度（DECIMAL）、索引标记，使 `create_sql` 为可直接执行的生产级建表语句。

#### Scenario: schema 与入库材料完整性
- **WHEN** 知识资产生成完成
- **THEN** 输出 `database_schema.json`，含每张表的建表定义与源列↔库字段映射，与最终逻辑模型一致

#### Scenario: 降级模式豁免（步骤C失败）
- **WHEN** Step C（schema/入库材料）修正循环耗尽仍未通过
- **THEN** 系统 SHALL NOT 输出 `database_schema.json`，SHALL 在资产索引与处理/校验报告中标注缺失，SHALL 禁止在降级数据集上执行入库/落地/向量化；恢复路径为重跑 Step C → 全量合并 → 重渲染

#### Scenario: 导入时表不存在则创建
- **WHEN** 后续入库程序依据 `database_schema.json` 向数据库导入数据
- **THEN** 对目标数据库中不存在的表，程序可按该 schema 的建表定义先创建表再导入数据

#### Scenario: 建表定义含字段约束
- **WHEN** 生成 `database_schema.json` 的建表定义
- **THEN** VARCHAR 字段包含长度、DECIMAL 字段包含精度与标度、主键与索引字段有明确标记

### Requirement: 材料对应关系说明输出
系统 SHALL 输出本次所有材料的对应关系说明（索引）：记录来源 Excel、各检索 Chunk、数据库说明书、数据库 schema 之间的映射关系，供将来检索命中 Chunk 后定位对应数据库说明书进行展示或供 LLM 生成 SQL；该索引后续可存入数据库或向量库（存储方式后续确定）。

#### Scenario: 索引定位说明书
- **WHEN** 将来检索系统命中某个 Chunk
- **THEN** 通过该 Chunk 及索引（assets-index.json）定位到对应的数据库说明书与数据库 schema

### Requirement: 知识资产输出目录
系统 SHALL 将知识资产输出至项目级独立目录 `data/knowledge-assets/<数据集名>/`，而非 skill 代码目录内部；中间产物（结构描述、分析结果）保留在 skill 的 `work/` 目录。输出路径变化对依赖旧路径 `output/<数据集名>/` 的消费方为破坏性变更。

#### Scenario: 资产输出至独立目录
- **WHEN** 知识资产生成完成
- **THEN** 资产写入 `data/knowledge-assets/<数据集名>/`，skill 目录内不再出现 `output/` 资产目录

#### Scenario: 中间产物仍在 skill 内
- **WHEN** 流水线运行
- **THEN** 结构描述与分析结果等中间产物保留在 skill 的 `work/<数据集名>/` 下

### Requirement: 处理报告行数准确
系统 SHALL 在 `处理报告.md` 中记录表头修正后的有效数据行数，与应用表头修正后的实际数据一致，而非结构描述基于误判表头的原始统计。

#### Scenario: 处理报告反映修正后行数
- **WHEN** 表头行号经分析1 修正
- **THEN** 处理报告的总行数等于修正后的有效数据行数（如 49 而非含残留行的 51）

### Requirement: 分析2 子工作流拆分
系统 SHALL 将 LLM 第二次分析从单次整体生成拆分为程序编排的多步子工作流，覆盖说明书 11 章节、schema/入库材料与检索 Chunk 的全部内容：Step A 说明书·结构骨架（整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理）→ Step B 说明书·字段细节（字段说明与用户说法映射/指标计算规则/时间字段/业务词映射/SQL生成规则）→ Step C schema/入库材料 → Step D 检索 Chunk。Step D 仅依赖基础输入（结构描述与分析1 中的业务实体信息），与 A/B/C 产出无依赖。每步由 LLM 生成较小的结构化输出，经程序校验与修正循环（上限 3 轮）通过后进入下一步（Step D 不依赖前序产出，可与 C 并行或先行）。

#### Scenario: 大 Excel 分步生成
- **WHEN** Excel 包含多 Sheet、多表或大量字段，单次整体生成超出模型稳定输出区间
- **THEN** 分析2 按子步骤分步生成，每步输出规模受控，可单独重试

#### Scenario: 子步骤校验门禁
- **WHEN** 某子步骤 LLM 输出未通过程序校验
- **THEN** 仅重试该子步骤（错误清单回喂，修正循环 ≤3 轮），不重跑其他子步骤

#### Scenario: 说明书内容完整覆盖
- **WHEN** 子工作流执行完毕
- **THEN** 说明书 11 章节全部由 Step A 与 Step B 覆盖，无遗漏章节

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

#### Scenario: 处理说明自动生成
- **WHEN** 合并脚本生成 analysis2.json
- **THEN** 处理说明字段由合并脚本生成（记录生成时间与子步骤状态），结构满足 schema 要求

