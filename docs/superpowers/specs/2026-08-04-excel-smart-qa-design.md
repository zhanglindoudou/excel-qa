---
comet_change: excel-smart-qa-skill
role: technical-design
canonical_spec: openspec
archived-with: 2026-08-05-excel-smart-qa-skill
status: final
---

# Excel 智能问数 Skill — 深度技术设计

- Change: excel-smart-qa-skill
- Date: 2026-08-04
- 语言：zh-CN
- 上游事实源：`docs/openspec/changes/excel-smart-qa-skill/`（proposal.md / design.md / tasks.md / specs/*）

## 1. 背景与目标

本项目在 `.opencode/skills/excel-smart-qa/` 新增一个 OpenCode Skill：用户提供一个 Excel（.xlsx / .xls），Skill 在 opencode 会话内推进五阶段流水线，把 Excel 转化为一套标准化的数据知识资产——数据库说明书、检索 Chunk、数据库 schema 与入库材料、材料对应关系索引，作为后续智能问数（数据库建模 / 向量检索 / Text-to-SQL）的统一输入。

核心形态约束（来自 open 阶段，不重复推导）：

- **opencode + skill 编排**：SKILL 是会话内流程编排者；确定性步骤调 Python 程序；两次 LLM 分析由 opencode 会话模型承担（prompt 外置，可独立调参）；Python 不直连 LLM。
- 本阶段只做知识资产生产，不做建库 / 入库 / 向量化 / 检索 / Text-to-SQL。
- 语言 zh-CN。

## 2. 总体架构与数据流

```
Excel(.xlsx/.xls)
  ─► [SKILL → python] 阶段一：结构解析 ──► work/<数据集名>/结构描述.json
  ─► [会话模型 + 分析1.prompt] 阶段二：分析1 ──► work/<数据集名>/analysis1.json（写文件）
  ─► [SKILL → python] 阶段三：校验与修正循环
         ├─ jsonschema 结构校验
         ├─ 业务规则校验（引用闭合 / 主键 / 表关系 / 清洗白名单 / 无依据推断）
         └─ 失败 → 错误清单 → 会话模型重写 analysis1.json → 重新完整校验（最多 3 轮）
  ─► [会话模型 + 分析2.prompt] 阶段四：分析2 ──► work/<数据集名>/analysis2.json（写文件）
  ─► [SKILL → python] 阶段五：一致性校验
         ├─ jsonschema 结构校验
         ├─ 字段真实存在 / 指标维度有来源 / 表关系一致 / 无编造 / Chunk 与说明书一致
         └─ 失败 → 会话模型重写 analysis2.json → 重新完整校验（最多 3 轮）
  ─► 输出资产 output/<数据集名>/（6+N 文件）+ 校验报告/处理报告
```

两个内循环均以**文件为通道**：pipeline 每一步的产物落盘到 `work/<数据集名>/`，SKILL 先查文件存在则跳过（断点续跑），失败/中断后安全重跑不重复已完成步骤。

### 2.1 LLM 结构化输出通道（决策 Q1）

- prompt 指示会话模型用**写文件工具**将分析结果 JSON 写入 `work/<数据集名>/analysis1.json`（分析2 → `analysis2.json`）。
- SKILL 校验文件存在与 JSON 合法性后读取；修正轮次提示模型**重写整个文件**，程序重新完整校验。
- 该通道写入即落盘、路径单一、不依赖模型对「裸 JSON」指令的遵循度，是与 opencode 会话模型工具能力匹配的可靠方案。

## 3. 目录结构（Skill 实体）

```
.opencode/skills/excel-smart-qa/
  SKILL.md                 # 触发、输入输出、五阶段流水线编排说明（会话内推进）
  prompts/                 # LLM 提示词模块：分析1.prompt.md / 分析2.prompt.md / 修正.prompt.md
  scripts/                 # Python 程序：解析 / 校验 / 修正调度 / 一致性校验 / 渲染
  templates/               # JSON Schema（数据分析1/分析2）+ Markdown 渲染模板
  secrets/                 # （预留，本阶段不用）
  work/                    # 中间产物临时目录（运行时，按 <数据集名>/ 隔离）
  output/                  # 知识资产输出（运行时）
  samples/                 # 样例工作簿（宽表 / 合并单元格 / 合计与其中 / 多 Sheet）
  requirements.txt         # openpyxl / pandas / jsonschema / xlrd
  tests/                   # pytest 单元测试与端到端用例
```

## 4. 依赖与环境

| 依赖 | 用途 | 状态 |
|---|---|---|
| openpyxl 3.1.5 | 解析 .xlsx | 已就绪（本机 Python 3.10.10） |
| pandas 2.2.2 | 统计 / 字段画像 | 已就绪 |
| jsonschema | LLM 输出 JSON 结构校验 | **新增** |
| xlrd | 读取 .xls | **新增**（pandas 2.x 读 .xls 依赖） |

- 提供依赖安装 / 检查脚本；启动时 SKILL 校验依赖，缺失则提示安装。
- `.xlsx` / `.xls` 双格式支持；.xls 依赖 xlrd。

## 5. 阶段一：结构解析（python）

客观提取，不推断业务含义：

- 文件受理与校验（格式 / 可读 / 非空），失败明确报错终止。
- Sheet 信息、表头行（启发式定位）、列名、数据区域、合并单元格。
- 字段类型推断（文本/数值/日期/布尔/混合/空）与样例数据。
- 统计画像：空值率、唯一值数量、数值范围。
- 输出 `结构描述.json`，作为分析1唯一输入载体。

**表头识别策略（决策 D）**：启发式取首个「非空且有数据」的行为表头；存疑标记供 LLM 分析1 确认 / 纠正。

## 6. 阶段二：LLM 第一次分析（会话模型）

注入 `prompts/分析1.prompt.md`，要求模型写文件 `analysis1.json`，JSON 结构经 jsonschema 校验：

- 业务理解：主题 / 用途 / Sheet 职责 / 粒度 / 业务对象 / 覆盖范围。
- 字段语义：真实名称、说明、别名、单位、类型建议、指标/维度分类、时间字段标记、主键候选。
- 候选逻辑模型（Candidate Logical Schema）：是否拆表 / 维表 / 宽表转长表；**每张表含完整 schema（表名/表结构/字段名/字段说明）**，作为说明书字段级基础。
- 清洗方案（Cleaning Plan）：仅规则名 + 参数，禁止代码。

prompt 与 JSON Schema 独立存放、可单独调参。

## 7. 阶段三：程序校验与修正循环

确定性规则：

- **jsonschema**：分析1 结构合法性。
- **业务规则**：
  - 字段合法性、字段引用存在性（引用的列 / Sheet / 枚举必须真实存在于结构描述）。
  - 数据类型一致性、主键合法性、表关系合法性。
  - 清洗规则白名单。
  - **无依据推断检测（决策 C）**：定义为**引用闭合 + 白名单**——分析中引用的列名/Sheet 名/枚举值必须真实存在于结构描述，清洗规则必须在白名单内，不得出现结构描述之外的源列。语义层理解错误不做自动判断，由一致性校验「字段真实存在」+ 说明书以核对后的 schema 为基准兜底。

修正循环：失败 → 错误清单反馈 → 会话模型**仅修正错误部分并重写文件** → 重新完整校验；最大 3 轮，超限输出失败状态与错误清单。

## 8. 阶段四：LLM 第二次分析（会话模型）

注入 `prompts/分析2.prompt.md`，基于**程序确认后的最终结果**，要求模型写文件 `analysis2.json`：

- 数据库说明书（给 LLM 的使用手册）：整体/表级/粒度说明、字段级说明与用户说法映射、单位/表关系/计算规则（含不可 SUM）、字段分类与口径、特殊数据处理、时间字段、业务词映射、SQL 生成规则。
- 检索 Chunk：按业务主题拆分，仅描述来源 Excel 的业务用途与覆盖信息（不含 schema 细节），与说明书一一对应并携带来源 Excel / 关联说明书元数据。
- 数据库 schema 与入库材料。
- 材料对应关系索引。

禁止引入原始 Excel 之外的编造信息。

## 9. 阶段五：程序一致性校验

- jsonschema 结构校验。
- 字段真实存在、指标/维度有来源、表关系一致、无编造内容、Chunk 与说明书一致。
- 修正循环同阶段三，最多 3 轮。

## 10. 输出资产（每个 Excel：6+N 文件）

| 文件 | 内容 |
|---|---|
| `database-spec.md` | 说明书·人读版 |
| `database_metadata.json` | 说明书·LLM 结构化版（与 md 内容一致） |
| `database_schema.json` | 建表定义 + 源列↔库字段↔类型/单位/清洗映射；**支持「表不存在则创建」入库逻辑（Spec Patch）** |
| `assets-index.json` | 材料对应关系索引（来源 Excel↔Chunk↔说明书↔schema，将来可入库/向量库） |
| `chunks/<topic>/chunk.json`×N | 检索 Chunk（每主题仅 json） |
| `校验报告.md` | 一致性校验凭证 |
| `处理报告.md` | 处理过程报告 |

### 10.1 中间产物与断点续跑（决策 A）

- 中间产物临时存 `work/<数据集名>/`，每 Excel 独立子目录，文件存在则跳过（断点续跑）。
- 定位为**临时**：将来做问答 Skill 且环境就绪后，临时数据入库（assets-index 指向的库 / 向量库），届时淘汰 work/ 临时保存。

### 10.2 数据库 schema 与入库「不存在则创建」（Spec Patch，用户确认）

`database_schema.json` 须使后续入库程序能按「表不存在则创建」逻辑建表与入库：目标库无该表时，依据建表定义先创建再导入。已在 `knowledge-asset-generation` spec 补充验收场景「导入时表不存在则创建」。

## 11. 错误处理与边界条件

- 文件非法 / 无法解析 / 空 → 明确错误并终止，不产出结构描述。
- 分析 JSON 缺失 / 非法 → 视为该轮失败，计入修正轮次；超限输出失败。
- 特殊字符 / 高度不规则的 Excel → 依赖启发式 + LLM 确认；无依据标记不阻塞（交由分析确认）。
- 中断恢复：work/ 中间产物存在则跳过对应步骤。

## 12. 测试策略

- `samples/`：2-3 个代表样例（宽表 / 合并单元格 / 合计与其中 / 多 Sheet）。
- pytest 单元测试：结构解析、业务规则校验、渲染一致性、一致性校验。
- 端到端用例：验证 task 7.1（产出完整资产 6+N）、7.2（Chunk 可被 query 命中并回溯说明书/schema）、7.4（Skill 会话内触发完整执行）；样例 query 验证 Chunk 命中 → 索引定位说明书链路。

## 13. 关键取舍与风险

1. **模型写文件依赖模型工具能力**：模型不写文件时 SKILL 提示并要求重写；缺失/非法视为该轮失败（计入修正轮次）。缓解：prompt 明确写文件指令 + 通道单一。
2. **语义编造不做自动检测**：程序只保证确定性引用闭合；语义级错误依赖「说明书以核对后的 schema 为基准」+ 一致性校验兜底。
3. **.xls 解析依赖 xlrd**：已列入依赖；.xls 无法读取时给出转存 .xlsx 引导。
4. **中间产物临时化**：断点续跑靠文件存在性判断，需保证每数据集目录隔离；后续环境搭建后迁入库。

## 14. Spec Patch 记录

| 文件 | 变更 |
|---|---|
| `specs/knowledge-asset-generation/spec.md` | 「数据库 schema 与入库材料输出」补充验收场景「导入时表不存在则创建」：目标库无该表时，程序可按 schema 建表定义先建表再导入数据；需求正文补充「SHALL 使后续入库程序能够按『表不存在则创建』的逻辑执行建表与数据入库」。 |

其余能力无验收场景增改。
