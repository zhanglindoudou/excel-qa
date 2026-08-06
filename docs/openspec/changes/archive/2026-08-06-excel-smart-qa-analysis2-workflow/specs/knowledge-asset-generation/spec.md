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
