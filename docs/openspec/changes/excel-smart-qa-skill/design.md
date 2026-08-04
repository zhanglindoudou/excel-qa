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
  database-spec.md / database_metadata.json    # 数据库说明书双份（人读版 / LLM 版）
  database_schema.json                         # 数据库 schema 与入库材料（建表定义 + 源列↔库字段映射）
  assets-index.json                            # 本次材料对应关系说明（来源Excel↔Chunk↔说明书↔schema，将来可入库/向量库）
  chunks/<topic>/chunk.json                    # 每个检索 Chunk（仅 JSON）
  校验报告.md / 处理报告.md
```

## Risks / Trade-offs

- [会话模型能力差异导致 JSON 不合规] → 外置 prompt + 明确 JSON Schema + 程序解析失败重试一次，仍失败则终止并报告
- [LLM 输出幻觉/编造字段] → 校验阶段做字段存在性与来源检查，修正循环兜底，最终校验报告留痕
- [修正循环可能不收敛] → 最大修正次数上限（默认 3），超限输出失败状态而非死循环
- [pandas/openpyxl 大文件性能] → 本阶段面向单 Excel 文件分析场景，解析时只读取数据区；大文件列为后续优化项
- [Prompt 与具体模型耦合] → prompt 独立成文件，可针对不同会话模型单独调参，不随程序代码变动

## Migration Plan

全新 Skill 引入，无存量迁移。首次使用时在项目环境安装 Python 依赖（openpyxl、pandas），SKILL.md 提供依赖说明与安装检查；prompt 模块默认提供适用会话模型的基线版本。

## Open Questions

- 知识资产 JSON 的最终 schema 字段命名是否需要与特定下游系统（如某向量库或 BI 工具）对齐 —— 可在 build 阶段结合下游消费方确定，不影响本 change 的架构与任务拆分
