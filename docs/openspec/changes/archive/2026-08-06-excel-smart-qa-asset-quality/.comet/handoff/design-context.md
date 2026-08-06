# Comet Design Handoff

- Change: excel-smart-qa-asset-quality
- Phase: design
- Mode: compact
- Context hash: 1dd297bfdfac8835c2d038dd987f803b83c6b0fc55657f81cf2f044ce547f93a

Generated-by: comet-handoff.sh

OpenSpec remains the canonical capability spec. This handoff is a deterministic, source-traceable context pack, not an agent-authored summary.

## docs/openspec/changes/excel-smart-qa-asset-quality/proposal.md

- Source: docs/openspec/changes/excel-smart-qa-asset-quality/proposal.md
- Lines: 1-32
- SHA256: 08f8c7ef38900c092ee677d99a10e0f6dc11e61ea11c3e890af3562396d1bbfd

```md
## Why

`excel-smart-qa` Skill 已能产出完整的 6+N 数据知识资产，但实际使用（解析 LNG 接收站数据）暴露了若干资产质量与交付路径问题：output 目录位于 skill 代码目录内部（资产与代码混放、规模化后膨胀）；建表 schema 缺字段长度/索引/精度定义；处理报告的总行数在表头修正后未反映真实有效行数；表头错位场景依赖 LLM 人工修正、缺少程序化兜底；Chunk 检索命中率与 SQL 可达性缺乏自动化回归保障。这些问题直接影响资产的下游消费质量（入库、RAG 检索、text-to-SQL 问答）。

## What Changes

- **调整输出路径**：将 `output/` 从 `.opencode/skills/excel-smart-qa/output/` 移出至项目级独立资产目录（`data/knowledge-assets/<数据集名>/`）；`work/` 中间产物保留 skill 内。同步更新 SKILL.md 路径约定与 `render_assets.py` 输出参数默认值。
- **schema 建表定义增强**：`database_schema.json` 的列定义补充 VARCHAR 长度、DECIMAL 精度/标度、索引标记，`create_sql` 生成更规范的建表语句。
- **处理报告行数修正**：`处理报告.md` 的总行数改为表头修正后的有效数据行数（应用 `corrected_total_rows`），与说明书/校验一致。
- **表头误判程序化兜底**：增强结构解析对多表头行/残留行的启发式检测，降低对 LLM 人工修正的依赖。
- **质量回归测试**：新增 Chunk 检索命中率检测与 SQL 可达性检测为可复用测试（`tests/`），防止后续退化。
- **纳入未归档修改**：将分支上已提交但未归档的 `d8a824a`（表头修正修复）与 `017b5f5`（分析2 prompt 增强）作为本 change 的实施基线纳入规范流程。

## Capabilities

### New Capabilities

<!-- 无：本 change 全部为对既有能力的质量增强，不引入新能力 -->

### Modified Capabilities

- `knowledge-asset-generation`: 输出资产目录从 skill 内移至项目级独立目录；`database_schema.json` 建表定义增强（VARCHAR 长度、DECIMAL 精度、索引）；`处理报告.md` 总行数改为表头修正后的有效行数
- `excel-structure-parsing`: 表头定位增加多表头行/残留行的程序化启发式兜底，降低对 LLM 修正的依赖
- `knowledge-asset-validation`: 新增 Chunk 检索命中率与 SQL 可达性自动化回归校验（作为质量凭证）

## Impact

- **代码**：`.opencode/skills/excel-smart-qa/` 下的 `SKILL.md`、`scripts/parse_excel.py`、`scripts/render_assets.py`、`scripts/validate_assets.py`、`templates/`、`tests/`
- **目录结构**：新增 `data/knowledge-assets/`（资产输出），`output/` 不再出现在 skill 目录
- **.gitignore**：`data/knowledge-assets/` 加入忽略清单
- **兼容性**：输出路径变化为 **BREAKING**——依赖旧路径 `output/<数据集名>/` 的消费方需改用新路径
- **范围边界**：不涉及数据库建库、数据入库、向量化、检索服务本体；仅优化资产生产质量与交付路径

```

## docs/openspec/changes/excel-smart-qa-asset-quality/design.md

- Source: docs/openspec/changes/excel-smart-qa-asset-quality/design.md
- Lines: 1-69
- SHA256: 6579d2b570e9c0757d0dc2e2a155257fcd5444057000c1174a7c08b8e7069949

```md
## Context

现有 `excel-smart-qa` Skill 已能产出完整知识资产（见 proposal.md Why）。本次优化针对实际使用（LNG 数据解析）暴露的资产质量与交付路径问题。设计约束沿用既有架构：opencode + skill 编排、Python 确定性程序、LLM 两次分析由会话模型承担、JSON 中间产物交互。

## Goals / Non-Goals

**Goals:**
- 资产输出移出 skill 代码目录，交付路径清晰
- 建表 schema 达生产级（长度/精度/索引）
- 处理报告行数反映表头修正后的真实数据
- 表头误判由程序兜底，降低 LLM 依赖
- 质量回归测试可复用、防退化
- 纳入两笔未归档修改（d8a824a、017b5f5）为实施基线

**Non-Goals:**
- 不做数据库建库、数据入库、向量化、检索服务本体
- 不重写既有五阶段流水线架构
- 不引入新的第三方依赖

## Decisions

### D1: 资产输出目录定为 `data/knowledge-assets/<数据集名>/`
- **决策**：`render_assets.py` 的 `--output` 默认值改为 `data/knowledge-assets`；SKILL.md 路径约定同步更新；`.gitignore` 增加 `data/knowledge-assets/`
- **备选**：项目根 `output/`——与 skill 内部 `work/` 命名易混淆；`data/` 更贴合资产数据语义
- **备选**：保持 skill 内 `output/`——不满足用户"资产与代码分离"诉求，否决
- **影响**：BREAKING（旧路径 `output/<数据集名>/` 消费方需迁移）

### D2: schema 建表定义结构化增强
- **决策**：列定义新增 `长度`（VARCHAR）、`精度`/`标度`（DECIMAL）、`索引` 字段；`create_sql` 由 LLM 给出字段级约束（VARCHAR(n)、DECIMAL(p,s)），程序渲染为规范建表语句
- **备选**：程序按字段类型自动推断长度——类型↔长度映射易错，且丢失 LLM 的业务判断，否决
- **来源**：schema_analysis2.json 的 columns 增加可选约束字段（长度/精度/标度/索引），兼容旧输出

### D3: 处理报告行数应用表头修正
- **决策**：`render_assets.py` 渲染处理报告时调用 `corrected_total_rows(structure, analysis1)`（已实现于 validate_logical），而非直接读 structure.total_rows
- **备选**：单独重算——复用既有函数，避免逻辑重复

### D4: 表头启发式程序化兜底
- **决策**：`parse_excel.py` 的 `_header_heuristic` 增强：当存在多个疑似表头候选行时，优先选择「其后连续数据行完整（非空率高）」的行；结构描述新增 `header_candidates` 字段记录候选表头行（1-based），供分析1 确认
- **备选**：完全交给 LLM 修正——本次已证明可行但依赖人工判断，程序先兜底再 LLM 确认，双重保障
- **兼容**：`header_candidates` 为可选字段，既有结构描述无此字段时校验不报错

### D5: 质量回归测试（Chunk 命中率 + SQL 可达性）
- **决策**：新增 `tests/test_quality_regression.py`：内置典型 query 集合与业务问题集合，对已生成的资产（v2 样例）做命中率与 SQL 可达性断言（命中率 ≥ 既定阈值、缺字段 = 0）
- **备选**：独立脚本不入测试——无法进 pytest 回归，否决
- **来源**：knowledge-asset-validation delta spec 的 ADDED requirements

### D6: 纳入未归档修改为基线
- **决策**：`d8a824a`（表头修正修复）与 `017b5f5`（分析2 prompt 增强）已提交在分支，本 change 的任务从验证其正确性 + 补齐配套测试开始，不重复实现
- **注意**：两笔提交在本 change 分支基线（b7c0ba7）之后、本 change 之前，git 历史已含其内容；本 change 的 build 阶段任务聚焦增量（目录/ schema/报告/表头兜底/回归测试）

## Risks / Trade-offs

- [输出路径 BREAKING 影响旧消费方] → proposal 已标注，SKILL.md 更新使用说明
- [schema 字段约束依赖 LLM 正确给出长度/精度] → 程序校验兜底（缺失约束时回退默认长度/精度并记警告）
- [表头兜底误判（真实表头仍错）] → header_candidates 供分析1 确认，修正循环兜底
- [回归测试阈值主观] → 阈值设为保守值（命中率 ≥ 80%、缺字段 = 0），可后续调参

## Migration Plan

1. 先合并未归档修改（已提交，无需额外操作）
2. 改 `render_assets.py`（输出路径 + schema 约束渲染 + 处理报告行数）
3. 改 `parse_excel.py`（表头候选）
4. 改 SKILL.md 路径说明 + .gitignore
5. 新增质量回归测试
6. 重新生成 v2 样例资产验证

## Open Questions

- 输出路径是否需要在 SKILL.md 中提供用户可配置项（如环境变量/参数覆盖）——可在 build 阶段结合使用反馈确定，不影响本 change 架构

```

## docs/openspec/changes/excel-smart-qa-asset-quality/tasks.md

- Source: docs/openspec/changes/excel-smart-qa-asset-quality/tasks.md
- Lines: 1-36
- SHA256: 6249a9f4bf18e05e555f7468f831ddbaf2c34c1366baf0c99874aafaa4fb729f

```md
## 1. 输出目录调整

- [ ] 1.1 修改 `render_assets.py`：`--output` 默认值改为 `data/knowledge-assets`，输出根目录逻辑同步
- [ ] 1.2 更新 `SKILL.md`：输出路径约定改为 `data/knowledge-assets/<数据集名>/`，更新使用说明与前置检查
- [ ] 1.3 更新 `.gitignore`：忽略 `data/knowledge-assets/`
- [ ] 1.4 新增/更新测试：断言渲染输出到 `data/knowledge-assets/<数据集名>/`（替换旧 `output/` 断言）

## 2. schema 建表定义增强

- [ ] 2.1 扩展 `templates/schema_analysis2.json`：columns 增加可选约束字段（VARCHAR 长度、DECIMAL 精度/标度、索引标记）
- [ ] 2.2 修改 `render_assets.py` 的 `_render_create_sql`：渲染 VARCHAR(n)、DECIMAL(p,s)、索引（INDEX/UNIQUE）；约束缺失时回退默认值并记警告
- [ ] 2.3 更新测试：断言 create_sql 含长度/精度/索引，缺失约束有回退与警告

## 3. 处理报告行数修正

- [ ] 3.1 修改 `render_assets.py`：`render_processing_report` 调用 `corrected_total_rows`（自 validate_logical 导入）输出有效行数
- [ ] 3.2 更新测试：表头修正场景下处理报告行数为修正后值

## 4. 表头启发式程序化兜底

- [ ] 4.1 修改 `parse_excel.py`：`_build_sheet` 生成 `header_candidates`（候选表头行 1-based 列表），启发式优先选「其后连续数据完整」的候选
- [ ] 4.2 更新 `validate_logical.py`：`header_candidates` 存在时辅助表头行号校验（可选字段，缺失不报错）
- [ ] 4.3 更新测试：多表头行/残留行场景下 header_candidates 正确、数据区域不污染

## 5. 质量回归测试

- [ ] 5.1 新增 `tests/test_quality_regression.py`：内置典型 query 集合，对样例资产断言 Chunk 命中率 ≥ 80%
- [ ] 5.2 同测试文件：内置典型业务问题，断言 SQL 可达性（缺字段 = 0）
- [ ] 5.3 将质量回归测试纳入 `SKILL.md` 使用说明（可选运行）

## 6. 端到端验证与收尾

- [ ] 6.1 重新生成 v2 样例资产至新目录 `data/knowledge-assets/`，验证五阶段流水线 + 全部测试通过
- [ ] 6.2 验证未归档修改（d8a824a、017b5f5）在本 change 下正确生效（表头修正、prompt 增强）
- [ ] 6.3 全量回归：`python -m pytest .opencode/skills/excel-smart-qa/tests/ -q` 全部通过
- [ ] 6.4 代码审查（按 review_mode standard 执行最终轻量审查）

```

## docs/openspec/changes/excel-smart-qa-asset-quality/specs/excel-structure-parsing/spec.md

- Source: docs/openspec/changes/excel-smart-qa-asset-quality/specs/excel-structure-parsing/spec.md
- Lines: 1-20
- SHA256: c8c3afc6686ff88da59040b7c9b5da2565ad3e311868063c671c231f0c1d4c43

```md
## MODIFIED Requirements

### Requirement: Sheet 与表头结构提取
系统 SHALL 提取每个 Sheet 的名称、表头行位置、列名列表、数据区域范围（起始/结束行列）及合并单元格信息。表头定位 SHALL 具备对多表头行（残留分组表头、标题行）与残留数据行的程序化启发式兜底，降低对后续 LLM 修正的依赖。

#### Scenario: 多 Sheet 工作簿
- **WHEN** Excel 包含多个 Sheet
- **THEN** 结构描述中列出每个 Sheet 的独立结构信息，Sheet 之间互不混淆

#### Scenario: 表头不在首行
- **WHEN** 数据表头位于非首行（如首行是标题行）
- **THEN** 系统正确识别表头行位置并据此定位数据区域

#### Scenario: 多表头行残留
- **WHEN** Excel 存在多个疑似表头行（如第 2 行残留分组表头、第 4 行为真实表头），且真实表头下方具有连续数据
- **THEN** 结构描述优先标记数据完整且连续的候选行为表头行，并如实记录表头候选信息供分析确认

#### Scenario: 残留行不污染数据区域
- **WHEN** 表头定位后仍存在表头与真实数据之间的残留行
- **THEN** 数据区域范围与字段统计以真实表头为基准界定，残留行不混入字段画像

```

## docs/openspec/changes/excel-smart-qa-asset-quality/specs/knowledge-asset-generation/spec.md

- Source: docs/openspec/changes/excel-smart-qa-asset-quality/specs/knowledge-asset-generation/spec.md
- Lines: 1-34
- SHA256: 1515cc0f56d41ff8d069498483c7be9a9b5cd4f47c831b4cdd4d2cc557a3896b

```md
## MODIFIED Requirements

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

```

## docs/openspec/changes/excel-smart-qa-asset-quality/specs/knowledge-asset-validation/spec.md

- Source: docs/openspec/changes/excel-smart-qa-asset-quality/specs/knowledge-asset-validation/spec.md
- Lines: 1-23
- SHA256: 0d847680ae52ea5fab35b994fa1865069cd7bd8dea42771978edd81238f0f8c6

```md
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

```
