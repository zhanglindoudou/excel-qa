# Comet Design Handoff

- Change: excel-smart-qa-analysis2-workflow
- Phase: design
- Mode: compact
- Context hash: 86c232ed4a9b7481b22cbb7b0e084fb2515821dfc07df4a296e5b18688d4e94d

Generated-by: comet-handoff.sh

OpenSpec remains the canonical capability spec. This handoff is a deterministic, source-traceable context pack, not an agent-authored summary.

## docs/openspec/changes/excel-smart-qa-analysis2-workflow/proposal.md

- Source: docs/openspec/changes/excel-smart-qa-analysis2-workflow/proposal.md
- Lines: 1-31
- SHA256: fbabf6044ae524d14e0b6c6e44a9db8c7bd14b7df8299d53668e1cd25b5be62b

```md
## Why

Analysis2 目前是「单 prompt → 单次 LLM 生成 → analysis2.json（说明书 11 章节 + N 个 Chunk + schema）」的整体式输出。对 LNG 样例（约 3-4K token）尚可行，但将来更大的 Excel（多 Sheet、多表、几十个字段、几十个 Chunk）会使单次输出超过本地模型（如 Qwen3-35B-A3B 等小激活 MoE 模型）的稳定生成区间，导致截断、schema 漂移、Chunk 质量不均——修正确实能救局部错误，但救不了「单次输出结构性崩坏」。

## What Changes

- **Analysis2 拆分为 LLM 子工作流**（程序编排，SKILL 会话内推进，4 步）：
  - Step A：说明书·结构骨架（LLM 小输出：整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理）→ 程序校验 → 修正循环 ≤3
  - Step B：说明书·字段细节（LLM 小输出：字段说明与用户说法映射/指标计算规则/时间字段/业务词映射/SQL生成规则，依赖 Step A）→ 程序校验 → 修正循环 ≤3
  - Step C：schema/入库材料（LLM 小输出：tables 含约束 + 清洗规则，依赖字段信息）→ 程序校验 → 修正循环 ≤3
  - Step D：检索 Chunk（LLM 小输出，每主题或分批）→ 程序校验（实体覆盖、无 schema 细节）→ 修正循环 ≤3
  - 合并：程序拼装为 analysis2.json（**结构与现有一致，下游 render/validate 不变**），处理说明由合并脚本自动生成
- `prompts/` 下拆分 4 个子 prompt（分析2.结构骨架 / 分析2.字段细节 / 分析2.schema / 分析2.chunk）
- `scripts/` 新增合并脚本（merge_analysis2）与子步骤校验复用
- `SKILL.md` 阶段四编排更新为多步推进

## Capabilities

### New Capabilities

<!-- 无：不引入新能力 -->

### Modified Capabilities

- `knowledge-asset-generation`: LLM 第二次分析从单次整体生成改为程序编排的多步子工作流（说明书结构骨架→说明书字段细节→schema→Chunk），每步经程序校验与修正循环，合并产物与现有一致

## Impact

- **代码**：`.opencode/skills/excel-smart-qa/prompts/`（分析2 拆 4 个子 prompt）、`scripts/`（新增 merge_analysis2）、`SKILL.md`（阶段四编排）、`tests/`
- **兼容性**：analysis2.json 结构不变，下游 render_assets/validate_assets 不受影响
- **范围边界**：不涉及分析1、schema_analysis1、建库/入库/向量化本体；Analysis2 子工作流的执行模型仍为会话 LLM（不新增 Python 直连 LLM）

```

## docs/openspec/changes/excel-smart-qa-analysis2-workflow/design.md

- Source: docs/openspec/changes/excel-smart-qa-analysis2-workflow/design.md
- Lines: 1-59
- SHA256: 8a81304de29a09acf68e3e5f3ce09cfb9cc3b243fa64ef4f40b3dc0bcbe089b3

```md
## Context

Analysis2 现为单次整体 LLM 生成（说明书 11 章节 + N Chunk + schema → analysis2.json）。大 Excel 时输出超本地模型稳定区间。设计约束：架构为 opencode + skill 编排，Python 不直连 LLM；analysis2.json 结构下游不变。

## Goals / Non-Goals

**Goals:**
- Analysis2 拆为 3 步子工作流（字段映射→schema→Chunk），每步小输出 + 程序校验 + 修正循环
- 合并产物 analysis2.json 与现状结构一致，下游 render/validate 不变
- 错误隔离：子步骤可单独重试

**Non-Goals:**
- 不改 analysis2.json 结构/下游渲染
- 不引入 Python 直连 LLM（仍是会话模型执行）
- 不涉及分析1/schema_analysis1

## Decisions

### D1: 子步骤划分（依赖顺序）
- Step A 说明书·结构骨架 → Step B 说明书·字段细节 → Step C schema → Step D Chunk
- **依据**：说明书 11 章节按性质分两组——表级（整体说明/表清单/表关系/字段分类/统计口径/特殊数据处理）与字段级（字段映射/指标规则/时间字段/业务词/SQL规则）；表级先行、字段级依赖表清单；schema 依赖字段信息；Chunk 只依赖业务实体
- **备选**：说明书整体一次生成——输出仍大（说明书是最大部分），未解决核心问题，否决
- **备选**：三步（字段映射/schema/Chunk）——漏掉说明书其余 10 章节，不完整，否决

### D2: 子步骤产物形态（中间 JSON 文件）
- 每步 LLM 写独立文件：`work/<数据集名>/analysis2-spec-structure-part.json`、`analysis2-spec-fields-part.json`、`analysis2-schema-part.json`、`analysis2-chunks-part.json`
- 合并脚本 `scripts/merge_analysis2.py` 拼装为 analysis2.json；**处理说明由合并脚本自动生成**（记录生成时间与子步骤状态）
- **备选**：每步直接写 analysis2.json 对应部分——无断点续跑、难单独重试，否决

### D3: 子步骤校验复用
- Step A：校验表级章节结构完整（整体说明/表清单/表关系/字段分类/统计口径/特殊数据处理）
- Step B：复用 `validate_assets._validate_spec_fields`（字段存在、别名≥3）+ 章节完整（指标规则/时间字段/业务词/SQL规则）
- Step C：复用 `_validate_column_constraints`（约束合法）+ 源列存在
- Step D：复用 `_validate_chunk_purity`（无 schema 细节）+ 实体覆盖检查
- **依据**：validate_assets 已有这些校验，拆出作为子步骤门禁，避免重复实现

### D4: Chunk 分批（可选第二层）
- Chunk 数多时每批 3-5 个 topic 生成，中间 `chunks_partial/`
- **先行不做**：作为开放扩展点，Step C 单次生成 N 个（若模型实测超限再启用）

### D5: 修正循环机制
- 复用 `修正.prompt.md` 协议（错误清单注入、重写整个子步骤文件、≤3 轮）

## Risks / Trade-offs

- [子步骤产物合并需保证结构一致] → merge_analysis2 后跑 jsonschema 校验 + 现有下游测试兜底
- [子步骤间一致性（Chunk 引用字段、schema 源列）] → 依赖顺序 + 各自校验 + 最终 validate_assets 一致性校验兜底
- [Step C 单次仍大] → Chunk 分批为开放扩展（D4），模型实测超限时启用

## Migration Plan

1. 新增 3 个子 prompt（prompts/ 下）
2. 新增 merge_analysis2.py + 校验复用函数
3. SKILL.md 阶段四改多步编排
4. 测试：子步骤校验、合并结构、LNG 样例分步跑通

## Open Questions

- Step C Chunk 分批阈值（模型能力相关）——待本地模型实测确定，不阻塞本 change 架构

```

## docs/openspec/changes/excel-smart-qa-analysis2-workflow/tasks.md

- Source: docs/openspec/changes/excel-smart-qa-analysis2-workflow/tasks.md
- Lines: 1-19
- SHA256: 588c35a791fc35c42153326f4ba1ba833daf3b2e654901cb7a505db7065149c6

```md
## 1. 子 prompt 拆分

- [ ] 1.1 新增 `prompts/分析2.结构骨架.prompt.md`：输出说明书表级章节（整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理），小输出
- [ ] 1.2 新增 `prompts/分析2.字段细节.prompt.md`：输出说明书字段级章节（字段说明与用户说法映射/指标计算规则/时间字段/业务词映射/SQL生成规则），依赖结构骨架，小输出
- [ ] 1.3 新增 `prompts/分析2.schema.prompt.md`：输出 tables（含约束）+ 清洗规则，小输出
- [ ] 1.4 新增 `prompts/分析2.chunk.prompt.md`：输出检索 Chunk[]（含实体/同义词），小输出

## 2. 合并脚本与校验复用

- [ ] 2.1 新增 `scripts/merge_analysis2.py`：将 4 个子步骤产物拼装为 analysis2.json（结构一致，含 jsonschema 自检；处理说明自动生成）
- [ ] 2.2 从 `validate_assets.py` 拆出校验复用函数（表级章节/字段级章节/schema 约束/Chunk 纯净性），供子步骤门禁
- [ ] 2.3 新增测试：合并结构正确（说明书 11 章节完整）、子步骤校验门禁、缺依赖顺序拦截、处理说明自动生成

## 3. SKILL 编排与端到端

- [ ] 3.1 更新 `SKILL.md` 阶段四：多步推进（结构骨架→字段细节→schema→Chunk，每步校验+修正循环）
- [ ] 3.2 LNG 样例分步跑通（4 子步骤生成→合并→渲染→一致性），说明书 11 章节完整无遗漏，下游无回归
- [ ] 3.3 全量测试 `python -m pytest tests/ -q` 全绿
- [ ] 3.4 代码审查（review_mode standard 最终轻量审查）

```

## docs/openspec/changes/excel-smart-qa-analysis2-workflow/specs/knowledge-asset-generation/spec.md

- Source: docs/openspec/changes/excel-smart-qa-analysis2-workflow/specs/knowledge-asset-generation/spec.md
- Lines: 1-34
- SHA256: 13ee9971538a782253e922b07605e30a472dff43449ee02d148770d83a6118fa

```md
## ADDED Requirements

### Requirement: 分析2 子工作流拆分
系统 SHALL 将 LLM 第二次分析从单次整体生成拆分为程序编排的多步子工作流，覆盖说明书 11 章节、schema/入库材料与检索 Chunk 的全部内容：Step A 说明书·结构骨架（整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理）→ Step B 说明书·字段细节（字段说明与用户说法映射/指标计算规则/时间字段/业务词映射/SQL生成规则）→ Step C schema/入库材料 → Step D 检索 Chunk。每步由 LLM 生成较小的结构化输出，经程序校验与修正循环（上限 3 轮）通过后进入下一步。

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
系统 SHALL 按依赖顺序执行子工作流：Step A 说明书结构骨架 → Step B 说明书字段细节（依赖结构骨架确定的表清单）→ Step C schema/入库材料（依赖字段信息）→ Step D 检索 Chunk（依赖业务实体信息）；前序步骤未通过校验时不得进入后续步骤。

#### Scenario: 依赖顺序保证
- **WHEN** Step A 存在 error 级问题
- **THEN** 后续 Step B/C/D 不执行，先修正 Step A

### Requirement: 合并产物一致性
系统 SHALL 将各子步骤产物合并为 analysis2.json，其结构与单次整体生成的产物完全一致（数据库说明书/检索Chunk/数据库schema与入库材料/处理说明四部分），使下游渲染与一致性校验无需变更。处理说明可由合并脚本自动生成，无需 LLM 单独输出。

#### Scenario: 合并产物结构不变
- **WHEN** 子工作流完成并合并
- **THEN** 合并后的 analysis2.json 通过 schema_analysis2.json 校验，结构与既有一致

#### Scenario: 处理说明自动生成
- **WHEN** 合并脚本生成 analysis2.json
- **THEN** 处理说明字段由合并脚本生成（记录生成时间与子步骤状态），结构满足 schema 要求

```
