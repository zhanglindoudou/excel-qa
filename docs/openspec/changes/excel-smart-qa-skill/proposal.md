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
