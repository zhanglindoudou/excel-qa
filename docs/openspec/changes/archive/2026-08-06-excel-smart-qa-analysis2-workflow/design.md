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
