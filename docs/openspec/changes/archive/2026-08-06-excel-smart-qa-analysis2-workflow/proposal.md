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
