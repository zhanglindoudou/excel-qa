# Comet Design Handoff

- Change: excel-smart-qa-skill
- Phase: design
- Mode: compact
- Context hash: 42fa5ad68611a6582ca574060e94c1456c8007a44c6e071abdd7f39dd8397fd2

Generated-by: comet-handoff.sh

OpenSpec remains the canonical capability spec. This handoff is a deterministic, source-traceable context pack, not an agent-authored summary.

## docs/openspec/changes/excel-smart-qa-skill/proposal.md

- Source: docs/openspec/changes/excel-smart-qa-skill/proposal.md
- Lines: 1-40
- SHA256: 41d49b94ba28ea6044e1447593c9cb9421556627aa37de8f5c6796c45c8e53af

```md
## Why

企业在将 Excel 用于数据分析前，表格常存在字段命名混乱、类型混杂、多表嵌套、口径不明等问题，导致后续数据库建模、向量检索、Text-to-SQL 等能力缺乏可靠统一的数据基础。本变更引入「Excel 智能问数 Skill」：把 Excel 转化为一套标准化的数据知识资产（Data Knowledge Assets），完整描述数据结构、业务语义、数据关系与查询规则，作为后续智能问数能力的统一输入。

## What Changes

- 在项目 `.opencode/skills/` 下新增 `excel-smart-qa` Skill（OpenCode Skill 形态，会话内执行）
- 以 Python（openpyxl / pandas）实现全部确定性处理程序：
  - Excel 客观结构解析
  - 逻辑模型校验与自动修正循环
  - 知识资产一致性校验循环
- 复用宿主/会话模型承担两次 LLM 分析（不锁死具体模型，Skill 提供 prompt 模板与校验逻辑）：
  - 第一次分析：业务理解、字段语义、候选逻辑模型、数据处理方案
  - 第二次分析：基于程序确认后的最终结果生成**数据库说明书**（定位为给 LLM 的数据库使用手册：字段语义/用户说法映射/单位/表关系/指标计算/口径/SQL 规则等完整章节）与检索 Chunk
- 知识资产输出为 **JSON + Markdown 双份**格式（说明书 json+md；Chunk 仅 json），不依赖具体数据库产品
- 输出资产含 4 类：数据库说明书（database-spec.md 人读版 + database_metadata.json LLM 版）、检索 Chunk（chunks/<topic>/chunk.json，仅 json）、数据库 schema 与入库材料（database_schema.json 建表定义+源列↔库字段映射）、材料对应关系索引（assets-index.json：来源 Excel↔Chunk↔说明书↔schema，将来可入库/向量库）
- **检索 Chunk 仅作 RAG 检索描述**：说明对应 Excel 的用途（做什么的）与尽可能全面的覆盖信息，供 query 精准命中，**不含数据库/表/字段等 schema 细节**（后者属说明书职责）；Chunk 与数据库说明书一一对应，衔接后续「检索命中 Chunk → 定位对应说明书 → Text-to-SQL → 查库 → LLM 整理返回」链路
- 完整流水线：Excel 上传 → 结构解析 → LLM 第一次分析 → 程序校验与修正 → LLM 第二次分析 → 程序最终校验 → 输出标准化知识资产
- 本阶段仅负责知识资产的生产；不涉及数据库建表、数据入库、对象存储、向量存储及检索/SQL 执行（均为后续能力）

## Capabilities

### New Capabilities

- `excel-structure-parsing`: 程序解析 Excel 客观结构（Sheet 信息、表头结构、数据区域、合并单元格、字段类型、样例数据、统计信息、字段画像），不推断任何业务含义
- `logical-modeling-analysis`: LLM 第一次分析，输出业务理解、字段语义、候选逻辑模型（Candidate Logical Schema）与数据处理方案（Cleaning Plan）
- `logical-model-validation`: 程序校验 LLM 第一次分析结果（字段合法性、引用存在性、类型一致性、主键/表关系合法性、清洗规则范围、无依据推断），驱动修正循环直至通过或达到最大次数
- `knowledge-asset-generation`: LLM 第二次分析，基于程序确认的最终结果生成数据库说明书（给 LLM 的使用手册，覆盖字段语义/用户说法映射/单位/表关系/指标计算/口径/SQL 规则）、检索 Chunk（仅 json、仅作检索描述、与说明书一一对应）、数据库 schema 与入库材料、材料对应关系索引（供将来检索定位说明书）
- `knowledge-asset-validation`: 程序对数据库说明书与 Chunk 执行一致性校验（字段真实存在、指标/维度有来源、表关系一致、无编造内容、Chunk 与说明书一致），驱动修正循环

### Modified Capabilities

<!-- 无：本变更为全新能力，不修改任何既有 spec -->

## Impact

- 新增 Skill 目录：`.opencode/skills/excel-smart-qa/`（SKILL.md、prompts/ 提示词模块、Python 程序脚本、输出模板）
- 新增 Python 依赖：openpyxl、pandas
- 新增知识资产输出目录结构：`output/<数据集名>/`（database-spec.md + database_metadata.json、database_schema.json、assets-index.json、chunks/<topic>/chunk.json、校验报告、处理报告）
- 影响范围：仅限本项目新增 Skill，不影响既有 skill、Comet/OpenSpec 产物及既有代码

```

## docs/openspec/changes/excel-smart-qa-skill/design.md

- Source: docs/openspec/changes/excel-smart-qa-skill/design.md
- Lines: 1-102
- SHA256: 8d850951dc7988db75d6c3c59c997a01901cd0f9767fd60f2256fbc4b5c3f06f

[TRUNCATED]

```md
## Context

本变更在项目 `.opencode/skills/` 下新增 `excel-smart-qa` Skill（OpenCode Skill 形态），将 Excel 转换为标准化数据知识资产。动机见 proposal.md「Why」。技术约束：

- **交付形态是「opencode + skill」编排方案**：SKILL 作为 opencode 会话内的流程编排者，掌握五阶段流水线的推进；两次 LLM 分析由 opencode 会话模型完成（Skill 注入 prompt 模板并收集结构化结果）；Python 程序只承担确定性处理步骤（结构解析、校验、渲染），由 SKILL 在会话中按需调用。不是纯 LLM + Skill + Python 直连模型，Python 不直接发起 LLM 请求。
- 确定性处理程序使用 Python（openpyxl 解析 xlsx、pandas 做统计与画像），由 Skill 的会话脚本调度。
- 所有 LLM 提示词（prompt 模板）独立成模块，与程序逻辑解耦，便于将来单独优化与调参，不影响程序代码。
- 数据库说明书与检索 Chunk 按各自实际用途设计，每类资产分别输出 JSON 与 Markdown 两份。
- 知识资产不依赖数据库、对象存储或向量存储。

## Goals / Non-Goals

**Goals:**
- 以 opencode 会话为运行时编排环境（opencode + skill），确定性步骤由 Skill 调用的 Python 程序承担，业务理解/建模/资产生成由会话模型承担
- 程序负责全部确定性工作：结构解析、校验、修正循环调度、一致性校验、渲染
- 大模型仅通过**外置、可独立调优的 prompt 模板**完成业务理解、逻辑建模与知识资产生成，两次分析之间由程序确认把关
- 数据库说明书、检索 Chunk 均按实际用途独立设计，各输出结构化 JSON 与可读 Markdown 双份
- 产出可直接被后续数据库建模、向量检索、Text-to-SQL 消费的标准化知识资产

**Non-Goals:**
- 不做数据库建表、数据入库、对象存储、向量存储（本阶段仅生产资产）
- 不做 Chunk 向量化入库、不做检索/rerank、不做 Text-to-SQL 生成与查库执行（均为本 Skill 完成后的后续能力，本阶段只保证 Chunk 资产满足其衔接要求）
- 不由 Python 程序直连 LLM API（复用 opencode 会话模型）
- 不做通用 ETL 清洗执行（本阶段聚焦资产生产，清洗规则交由后续程序按 Cleaning Plan 执行）

## Decisions

### D1: Skill 目录与模块划分（prompt 独立优先）
在 `.opencode/skills/excel-smart-qa/` 下组织：

```
SKILL.md                 # 触发与流程编排说明（opencode 会话内的流水线推进）
prompts/                 # LLM 提示词模块：分析1.prompt.md / 分析2.prompt.md / 修正.prompt.md
                         #   └─ 单独成文件，将来可独立优化与调参，不随程序代码变动
scripts/                 # Python 确定性程序（结构解析、校验、修正调度、一致性校验、渲染）
templates/               # JSON Schema 与 Markdown 渲染模板
output/                  # 知识资产输出（按数据/表/Chunk 组织）
```

**备选**: prompt 内嵌在程序代码里 —— 提示词与程序耦合，无法独立调优，拒绝。

### D2: opencode + skill 编排，程序 / LLM 分层以 JSON 中间产物交互
SKILL 在 opencode 会话内推进五阶段流水线：确定性步骤调用 Python 脚本，LLM 步骤注入 prompt 模板、由会话模型完成、收集结构化 JSON 结果，程序校验把关后才放行。

```
Excel ──► [SKILL: 调 Python] 结构解析 ──► 结构描述.json
        ──► [会话模型+分析1.prompt] 分析1 ──► 分析结果.json
        ──► [SKILL: 调 Python] 校验与修正循环 ◄──错误反馈──┘
        │ 通过
        ▼
确认结果.json ──► [会话模型+分析2.prompt] 分析2 ──► 说明书+Chunk+schema+索引
        ──► [SKILL: 调 Python] 一致性校验 ──► 知识资产(说明书: JSON+MD / Chunk: JSON / schema / 索引)
```

**备选**: Python 直连 LLM 一次性跑完 —— 违背"opencode + skill"交付形态，且模型调用脱离会话上下文，拒绝。

### D3: LLM 结构化返回约束 + prompt 外置
两次 LLM 分析均通过外置 prompt 模板 + JSON Schema 约束，要求模型返回合法 JSON（分析1 四部分：业务理解/字段语义/候选逻辑模型/清洗方案；分析2 两部分：数据库说明书/检索 Chunk）。prompt 与 JSON Schema 均独立存放，可单独调参；程序先做 JSON 合法性解析再进入校验。**分析1 的候选逻辑模型必须包含完整准确的 schema 数据（表名、表结构、字段名、字段说明）**，经程序校验确认后作为分析2 生成数据库说明书的字段级数据基础，保证说明书字段级准确。

### D4: 校验-修正循环由程序驱动
校验全部为确定性规则（字段存在性、引用闭合、类型一致性、主键/表关系合法性、清洗规则白名单、无依据推断检测）。失败时将错误清单反馈给 LLM 仅修正错误部分，重新完整校验；设定最大修正次数（默认 3 轮）防止死循环。

### D5: 输出资产按实际用途设计
本次 Skill 的最终输出资产按用途独立设计：

- **数据库说明书**：定位为「给 LLM 的数据库使用手册」，面向"生成 SQL / Text-to-SQL"用途，不仅列出表与字段，还指导 LLM：用户说法↔字段映射、查哪张表、表间如何关联（含错误关联规避）、单位与换算、数据如何计算（含不可 SUM 指标）、统计口径、特殊数据处理、时间字段选择、SQL 生成规则 → 双份输出 `database-spec.md`（人读版）+ `database_metadata.json`（LLM 结构化版，内容一致）
- **检索 Chunk**：面向"RAG 检索定位"用途，**仅输出 JSON、不含 schema 细节**：
  - 描述对应数据集（Excel）的业务用途与覆盖信息：该 Excel 是做什么的、数据主题/范围及尽可能全面的相关信息，供用户 query 精准命中
  - 与数据库说明书**一一对应**（同一 Excel 的多个 Chunk 同属一份说明书），携带来源 Excel 与关联说明书元数据
  - 每个 Chunk 输出 `chunk.json`
- **数据库 schema 与入库材料**：面向"后续建库/入库"用途，输出最终逻辑模型的数据库 schema（表名、字段、类型、主键、外键、建表定义）及入库所需映射材料（源 Excel 列 ↔ 库字段 ↔ 类型/单位/清洗），供后续建表与数据入库
- **材料对应关系说明（索引）**：输出本次所有材料的对应关系说明，记录来源 Excel、各 Chunk、数据库说明书、数据库 schema 之间的映射关系；将来 RAG 检索命中 Chunk 后，通过该索引定位对应数据库说明书进行展示或供 LLM 生成 SQL；该索引后续可存入数据库或向量库（存储方式后续确定）

两份报告（校验报告、处理报告）作为质量与过程凭证随资产输出。

**下游链路衔接（本阶段不做，资产设计为其准备）**：本 Skill 生成高质量 Chunk（仅作检索用）与数据库说明书（一对一对应用以转 SQL）。后续能力：Chunk 与索引向量化并入向量库 → 用户 query 检索命中 Chunk → rerank 排序 → 通过索引/元数据定位该 Excel 的详细数据库说明书 → LLM 依据说明书生成准确 SQL → 到数据中查询 → LLM 整理结果返回用户。本 Skill 本身不做 RAG 检索，只生成资产。

### D6: 资产目录组织
```text
output/<数据集名>/

```

Full source: docs/openspec/changes/excel-smart-qa-skill/design.md

## docs/openspec/changes/excel-smart-qa-skill/tasks.md

- Source: docs/openspec/changes/excel-smart-qa-skill/tasks.md
- Lines: 1-52
- SHA256: 85906ad80f6147ba0c7bcbf0bbfd61782037ffc312dd2c9956610edefdcc0a8a

```md
## 1. Skill 骨架与依赖

- [ ] 1.1 创建 `.opencode/skills/excel-smart-qa/` 目录结构（SKILL.md、prompts/、scripts/、templates/、output/）
- [ ] 1.2 编写 SKILL.md：opencode 会话内编排五阶段流水线（确定性步骤调用 Python 脚本、LLM 步骤由会话模型承担），描述触发条件、输入输出与使用说明
- [ ] 1.3 声明 Python 依赖（openpyxl、pandas）并实现依赖安装/检查脚本
- [ ] 1.4 建立 prompts/ 提示词模块：分析1、分析2、修正提示词各自独立成文件，文档化独立调参入口

## 2. 阶段一：Excel 结构解析（程序）

- [ ] 2.1 实现 Excel 文件受理与校验（格式支持、可读性、非空，失败返回明确错误）
- [ ] 2.2 实现 Sheet 信息、表头行、列名、数据区域、合并单元格提取
- [ ] 2.3 实现字段类型推断（文本/数值/日期/布尔/混合/空）与样例数据提取
- [ ] 2.4 实现统计与字段画像（空值率、唯一值数量、数值范围）
- [ ] 2.5 实现客观结构描述 JSON 输出（不推断任何业务含义）

## 3. 阶段二：LLM 第一次分析

- [ ] 3.1 在 prompts/ 下编写分析 1 prompt 模板（独立文件，可单独调参）：业务理解、字段语义、候选逻辑模型、数据处理方案；候选逻辑模型须含完整准确的 schema 数据（表名/表结构/字段名/字段说明），作为说明书生成的字段级基础
- [ ] 3.2 定义分析 1 返回 JSON Schema 与程序解析逻辑（仅规则名称与参数，禁止代码）
- [ ] 3.3 实现 SKILL 将结构描述注入会话模型（加载 prompts/ 分析1 模板）并收集结构化分析结果

## 4. 阶段三：程序校验与自动修正

- [ ] 4.1 实现字段合法性、字段引用存在性、数据类型一致性校验
- [ ] 4.2 实现主键合法性、表关系合法性、清洗规则白名单校验
- [ ] 4.3 实现无依据推断检测
- [ ] 4.4 实现修正循环：错误清单反馈 → LLM 仅修正错误 → 重新完整校验，上限 3 轮
- [ ] 4.5 实现校验报告输出（每轮结果、错误清单、修正次数）

## 5. 阶段四：LLM 第二次分析（知识资产生成）

- [ ] 5.1 在 prompts/ 下编写分析 2 prompt 模板（独立文件，可单独调参）：数据库说明书覆盖完整章节（整体说明/表清单与粒度/字段说明与用户说法映射/单位/表关系/指标计算规则/字段分类/统计口径/特殊数据处理/时间字段/业务词映射/SQL 生成规则）+ 检索 Chunk + 数据库 schema/入库材料
- [ ] 5.2 定义分析 2 返回 JSON Schema 与程序解析逻辑
- [ ] 5.3 实现基于程序确认结果生成数据库说明书、检索 Chunk、数据库 schema 与入库材料（禁止引入编造信息）
- [ ] 5.4 实现数据库说明书双份渲染输出：人读版 database-spec.md + LLM 版 database_metadata.json（内容一致）
- [ ] 5.5 实现检索 Chunk：描述对应 Excel 的业务用途（做什么的）与尽可能全面的覆盖信息，内容不含数据库/表/字段等 schema 细节
- [ ] 5.6 实现 Chunk 与说明书一一对应：携带来源 Excel 与关联说明书元数据，为每个 Chunk 输出 JSON（chunks/<topic>/chunk.json，仅 JSON）
- [ ] 5.7 实现数据库 schema 与入库材料输出：database_schema.json（建表定义 + 源列↔库字段↔类型/单位/清洗映射）
- [ ] 5.8 实现材料对应关系索引输出：assets-index.json（来源 Excel↔Chunk↔说明书↔schema 映射，将来可入库/向量库）

## 6. 阶段五：知识资产一致性校验

- [ ] 6.1 实现字段真实存在、指标/维度来源、表关系一致性校验
- [ ] 6.2 实现 Chunk 与说明书一致性校验及修正循环（仅修正错误部分）
- [ ] 6.3 实现最终校验报告输出

## 7. 收尾与端到端验证

- [ ] 7.1 用样例 Excel 端到端跑通五阶段流水线，产出示例知识资产（说明书双份 + Chunk JSON + schema + 索引）
- [ ] 7.2 验证 Chunk 检索描述可用性：用样例 query 检查 Chunk 内容可被命中，并可经索引/元数据回溯到对应说明书与 schema
- [ ] 7.3 编写处理报告模板并生成示例处理报告
- [ ] 7.4 验证 Skill 可在 opencode 会话内触发并完整执行

```

## docs/openspec/changes/excel-smart-qa-skill/specs/excel-structure-parsing/spec.md

- Source: docs/openspec/changes/excel-smart-qa-skill/specs/excel-structure-parsing/spec.md
- Lines: 1-55
- SHA256: 01a8973316afcb66fd8c06a27e008238a3ac5d8b4bfe7c5b886aa4ca63006de0

```md
## Purpose

定义程序对上传 Excel 进行客观结构解析的行为契约：提取可确定的文件/表格结构信息，产出不含业务推断的客观结构描述，作为整个 Skill 流水线的基础输入。

## ADDED Requirements

### Requirement: Excel 文件受理与校验
系统 SHALL 受理 .xlsx / .xls 格式的 Excel 文件并校验其可读性；文件无法解析、格式不支持或内容为空时 SHALL 返回明确的错误信息并终止流程。

#### Scenario: 有效 Excel 文件被受理
- **WHEN** 用户上传一个可正常读取的 .xlsx 文件
- **THEN** 系统解析该文件并进入结构提取阶段，不报错

#### Scenario: 损坏或格式不支持的文件
- **WHEN** 用户上传损坏的、非 Excel 格式的或空内容的文件
- **THEN** 系统返回明确错误信息并终止流程，不产出结构描述

### Requirement: Sheet 与表头结构提取
系统 SHALL 提取每个 Sheet 的名称、表头行位置、列名列表、数据区域范围（起始/结束行列）及合并单元格信息。

#### Scenario: 多 Sheet 工作簿
- **WHEN** Excel 包含多个 Sheet
- **THEN** 结构描述中列出每个 Sheet 的独立结构信息，Sheet 之间互不混淆

#### Scenario: 表头不在首行
- **WHEN** 数据表头位于非首行（如首行是标题行）
- **THEN** 系统正确识别表头行位置并据此定位数据区域

### Requirement: 字段类型与样例数据提取
系统 SHALL 对每个字段推断基础数据类型（文本/数值/日期/布尔/空），并提取少量样例数据供后续分析参考。

#### Scenario: 混合类型列
- **WHEN** 某列同时含数值与文本
- **THEN** 系统记录该列的类型为混合类型并保留原始样例，不擅自归一化

### Requirement: 数据统计与字段画像
系统 SHALL 计算每个字段的空值率、唯一值数量、数值范围等统计画像信息，并包含在结构描述中。

#### Scenario: 含空值的字段
- **WHEN** 某字段存在空单元格
- **THEN** 字段画像中记录空值率与空值分布，不丢弃或填充空值

### Requirement: 不推断业务含义
程序解析阶段 MUST NOT 输出任何业务语义推断（如字段业务名称、数据用途、指标/维度判断）；业务理解仅允许发生在后续 LLM 分析阶段。

#### Scenario: 解析阶段输出校验
- **WHEN** 结构解析完成并输出结构描述
- **THEN** 结构描述中仅包含客观结构信息，不含任何业务含义说明

### Requirement: 结构描述可机器消费
系统 SHALL 以结构化格式（JSON）输出 Excel 客观结构描述，作为 LLM 第一次分析的唯一输入载体。

#### Scenario: 结构描述传递
- **WHEN** 结构解析完成
- **THEN** 输出结构化的客观结构描述，后续 LLM 分析基于该描述而非原始文件进行

```

## docs/openspec/changes/excel-smart-qa-skill/specs/knowledge-asset-generation/spec.md

- Source: docs/openspec/changes/excel-smart-qa-skill/specs/knowledge-asset-generation/spec.md
- Lines: 1-114
- SHA256: a136cecfa8185233021b9bbcb2ff0ddf1e4e05c0f6b166428ca3aa33e9e50adf

[TRUNCATED]

```md
## Purpose

定义 LLM 第二次分析的行为契约：基于程序确认后的最终逻辑模型与结构信息，生成完整数据库说明书与检索 Chunk，以 JSON 与 Markdown 双份格式输出标准化数据知识资产。

## ADDED Requirements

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

```

Full source: docs/openspec/changes/excel-smart-qa-skill/specs/knowledge-asset-generation/spec.md

## docs/openspec/changes/excel-smart-qa-skill/specs/knowledge-asset-validation/spec.md

- Source: docs/openspec/changes/excel-smart-qa-skill/specs/knowledge-asset-validation/spec.md
- Lines: 1-30
- SHA256: af955fc4073b2e9c4870cc1e887fd1dc4a1ce1ee2d02b7db00b5e805c62bee58

```md
## Purpose

定义程序对知识资产（数据库说明书与检索 Chunk）执行一致性校验的行为契约：确认字段真实存在、指标与维度有来源、表关系一致、无编造内容，保证知识资产的准确性与一致性。

## ADDED Requirements

### Requirement: 一致性校验项覆盖
系统 SHALL 对数据库说明书与 Chunk 执行以下校验：所有字段均真实存在于最终逻辑模型、所有指标均有来源、所有维度均有来源、表关系一致、不存在编造内容、Chunk 与数据库说明书保持一致。

#### Scenario: 说明书字段无来源
- **WHEN** 说明书或 Chunk 中出现的字段不在最终逻辑模型中
- **THEN** 校验判定失败并记录该无来源字段，进入修正循环

#### Scenario: Chunk 与说明书不一致
- **WHEN** 某个 Chunk 的描述与数据库说明书对应章节冲突
- **THEN** 校验判定失败并记录不一致内容

### Requirement: 修正循环与最终校验
当校验发现问题时，系统 SHALL 仅要求 LLM 修正错误部分，修正后重新执行完整校验；全部通过后输出最终校验报告。

#### Scenario: 修正后校验通过
- **WHEN** LLM 修正了校验发现的错误内容
- **THEN** 系统重新完整校验并判定通过，产出最终校验报告

### Requirement: 校验报告输出
系统 SHALL 输出最终校验报告，包含校验项、检查结果与修正记录，作为知识资产质量凭证之一。

#### Scenario: 报告留痕
- **WHEN** 知识资产校验完成
- **THEN** 校验报告中包含每项校验结果与最终结论，可追溯

```

## docs/openspec/changes/excel-smart-qa-skill/specs/logical-model-validation/spec.md

- Source: docs/openspec/changes/excel-smart-qa-skill/specs/logical-model-validation/spec.md
- Lines: 1-34
- SHA256: ffaead86d7044e38b3c1e44eb092208bb3243fb63b3aaec5476dbf5f5d4fea18

```md
## Purpose

定义程序对 LLM 第一次分析结果执行确定性校验与自动修正的行为契约：校验字段、主键、表关系与清洗规则的合法性，驱动修正循环直至通过或达到最大次数，最终产出可信逻辑模型。

## ADDED Requirements

### Requirement: 校验项覆盖
系统 SHALL 对 LLM 第一次分析结果执行以下校验：字段合法性、字段引用存在性、数据类型一致性、主键合法性、表关系合法性、清洗规则是否属于允许范围、是否存在无依据推断。

#### Scenario: 引用不存在的字段
- **WHEN** 逻辑模型中的表引用了一个结构描述中不存在的字段
- **THEN** 校验判定失败并记录具体错误，进入修正循环

#### Scenario: 清洗规则超出允许范围
- **WHEN** 清洗方案包含允许范围之外的规则（如数据删除类规则）
- **THEN** 校验判定失败并记录具体错误

### Requirement: 修正循环
当校验发现问题时，系统 SHALL 仅将错误信息反馈给 LLM 要求修正错误内容，修正完成后重新执行完整校验；重复此过程直至全部通过或达到最大修正次数。

#### Scenario: 单轮修正后通过
- **WHEN** 校验失败且 LLM 修正了错误内容
- **THEN** 系统重新执行完整校验并判定通过，进入下一阶段

#### Scenario: 达到最大修正次数
- **WHEN** 修正次数达到上限仍未通过
- **THEN** 系统停止修正并输出失败状态与错误清单

### Requirement: 校验报告输出
系统 SHALL 输出校验报告，记录每轮校验的通过/失败结果、错误清单与修正次数。

#### Scenario: 校验过程留痕
- **WHEN** 校验与修正循环结束
- **THEN** 校验报告中包含每轮校验结果与最终状态，可追溯

```

## docs/openspec/changes/excel-smart-qa-skill/specs/logical-modeling-analysis/spec.md

- Source: docs/openspec/changes/excel-smart-qa-skill/specs/logical-modeling-analysis/spec.md
- Lines: 1-51
- SHA256: 1165641a76cce5563d0f9cf9bce512a2a02e57341e0157427816f7f98187cdeb

```md
## Purpose

定义 LLM 第一次分析的行为契约：基于程序产出的 Excel 客观结构，输出业务理解、字段语义、候选逻辑模型与数据处理方案四类产物，供程序校验，形成可信逻辑模型的基础。

## ADDED Requirements

### Requirement: 业务理解输出
系统 SHALL 让 LLM 输出对数据集的业务理解，包括数据主题、数据用途、每个 Sheet 的业务职责、数据粒度（每一行表示什么）、业务对象与数据覆盖范围。

#### Scenario: 典型销售数据集
- **WHEN** 结构描述显示为包含地区、产品、日期与销量的多 Sheet 工作簿
- **THEN** 业务理解说明每行记录对应的业务粒度（如"某地区某产品某日期的销售记录"）及各 Sheet 职责

### Requirement: 字段语义输出
系统 SHALL 让 LLM 对每个字段输出：真实名称、字段说明、别名、单位、数据类型建议、指标/维度分类、时间字段标记与主键候选，用于统一字段语义。

#### Scenario: 命名混乱的字段
- **WHEN** 原始列名含糊（如"amt"、"dt"）
- **THEN** 字段语义给出规范真实名称、说明、别名与单位建议，消除命名歧义

### Requirement: 候选逻辑模型输出
系统 SHALL 让 LLM 输出候选逻辑模型（Candidate Logical Schema），包括：是否拆分多表、是否需要维表、主外键关系候选、是否需要宽表转长表、每张表包含的字段、主键候选、唯一键候选与表间关系候选。

#### Scenario: 宽表包含重复维度
- **WHEN** 单 Sheet 中维度信息随事实行重复出现
- **THEN** 候选逻辑模型给出拆分事实表与维表的方案及主外键候选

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

```
