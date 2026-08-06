---
comet_change: excel-smart-qa-analysis2-workflow
role: technical-design
canonical_spec: openspec
archived-with: 2026-08-06-excel-smart-qa-analysis2-workflow
status: final
---

# Analysis2 子工作流（4 步） 技术设计

## 1. 背景与目标

Analysis2 现为单次整体 LLM 生成（说明书 11 章节 + N Chunk + schema → analysis2.json）。大 Excel 时单次输出超本地小激活模型（如 Qwen3-35B-A3B）稳定生成区间。本设计将 Analysis2 拆为 4 步子工作流（说明书·结构骨架 → 说明书·字段细节 → schema → Chunk），每步 LLM 小输出 + 程序校验 + 修正循环，合并为 analysis2.json 保持下游不变。

## 2. 现状约束

- 架构：opencode + skill 编排，Python 不直连 LLM（LLM 步骤由会话模型承担）
- 现有 schema_analysis2.json：说明书 11 章节 + 检索Chunk + schema（含长度/精度/标度/索引约束）+ 处理说明
- 现有 validate_assets.py 已有校验函数：_validate_spec_fields、_validate_column_constraints、_validate_chunk_purity
- 下游 render_assets.py / validate_assets.py 消费 analysis2.json

## 3. 设计方案

### 3.1 Step A：说明书·结构骨架（表级 6 章节）

`prompts/分析2.结构骨架.prompt.md`，LLM 输出：
```json
{
  "整体说明": "string",
  "表清单与粒度": [{"表名","表说明","粒度"}],
  "表关系": [{"表名","关联表","关联方式","说明"}],
  "字段分类": [{"字段名","分类"}],
  "统计口径": [{"口径名","说明"}],
  "特殊数据处理": [{"说明"}]
}
```
**程序校验**（`scripts/validate_analysis2_parts.py` 新增或复用）：
- 6 个章节 key 齐全（缺失即 error，进修正循环）
- 表清单 items 含表名/表说明/粒度
- 字段分类的字段名（可选核对：与 Step B 字段映射对齐——本步不强制，Step B 校验兜底）

**产物**：`work/<数据集名>/analysis2-spec-structure-part.json`

### 3.2 Step B：说明书·字段细节（字段级 5 章节）

`prompts/分析2.字段细节.prompt.md`，LLM 输出：
```json
{
  "字段说明与用户说法映射": [{"表名","字段名","字段说明","用户说法","单位"}],
  "指标计算规则": [{"指标名","计算规则","涉及字段"}],
  "时间字段": [{"字段名","类型","格式"}],
  "业务词映射": [{"业务词","标准说法"}],
  "SQL生成规则": [{"场景","规则"}]
}
```
**程序校验**（复用 validate_assets 语义）：
- 5 章节 key 齐全
- 字段说明映射：字段名存在于确认逻辑模型（_validate_spec_fields 逻辑）、用户说法 ≥3
- 指标涉及字段存在于字段集合

**产物**：`work/<数据集名>/analysis2-spec-fields-part.json`

### 3.3 Step C：schema/入库材料

`prompts/分析2.schema.prompt.md`，LLM 输出：
```json
{
  "tables": [{"表名","表说明","columns":[{"字段名","字段类型","是否可空","主键","默认值","说明","源列","长度","精度","标度","索引"}],"表关系"}],
  "清洗规则": [{"表名","字段名","规则","说明"}]
}
```
**程序校验**：_validate_column_constraints（约束合法）+ 源列存在于结构描述

**产物**：`work/<数据集名>/analysis2-schema-part.json`

### 3.4 Step D：检索Chunk

`prompts/分析2.chunk.prompt.md`，LLM 输出：
```json
{ "检索Chunk": [{"topic","标题","内容","用途说明","可回答问题"}] }
```
**程序校验**：_validate_chunk_purity（无 schema 细节）+ 实体覆盖（topic 非空、内容含业务实体关键词）

**产物**：`work/<数据集名>/analysis2-chunks-part.json`

### 3.5 合并（scripts/merge_analysis2.py）

```python
def merge(structure_part, fields_part, schema_part, chunks_part, dataset_name):
    """拼装 analysis2.json（四部分结构一致），处理说明自动生成，jsonschema 自检。"""
    analysis2 = {
        "数据库说明书": {**structure_part, **fields_part},
        "检索Chunk": chunks_part["检索Chunk"],
        "数据库schema与入库材料": schema_part,
        "处理说明": f"四步子工作流合并生成，时间 {now}",
    }
    # jsonschema.validate(analysis2, schema_analysis2.json)
    return analysis2
```
- 断点续跑：4 个 part 文件已存在则跳过对应子步骤
- 合并失败（jsonschema）→ 报告具体缺部分，进入对应子步骤修正

## 4. 数据流

```
结构描述 + analysis1
  → StepA 骨架 → 校验 → [修正≤3]
  → StepB 字段细节 → 校验 → [修正≤3]
  → StepC schema → 校验 → [修正≤3]
  → StepD chunk → 校验 → [修正≤3]
  → merge_analysis2 → analysis2.json → 下游 render/validate 不变
```

## 5. 测试策略

| 层级 | 覆盖 | 断言 |
|---|---|---|
| 单元（merge） | 合并结构 | 11 章节完整、处理说明自动生成、jsonschema 通过 |
| 单元（子步骤校验） | 缺章节 | 6/5 章节 key 缺失报 error |
| 单元（依赖顺序） | Step A 失败 | B/C/D 不执行 |
| 单元（约束/纯净性） | 复用校验 | 约束非法/Chunk 含 schema 细节拦截 |
| 端到端 | LNG 样例 4 步 | 分步生成→合并→渲染→一致性，下游无回归 |

## 6. 风险与对策

- [子步骤间一致性（B 字段 vs C schema）] → 依赖顺序 + 各自校验 + 最终 validate_assets 一致性兜底
- [Step D Chunk 数多仍大] → Chunk 分批为开放扩展点（Chunk 数 > 阈值时每批 3-5 个），本 change 先行单批，模型实测超限再启用
- [合并结构漂移] → jsonschema 自检 + 既有下游测试兜底
- [处理说明自动生成内容简略] → 记录子步骤状态与时间，满足 schema（string）即可

## 7. Spec Patch 记录

无——open 阶段 delta spec（4 步子工作流/依赖顺序/合并一致/处理说明自动生成）已覆盖。

## 8. 验收标准

1. 4 个子 prompt 创建，每步 LLM 小输出
2. merge_analysis2 合并结构一致，处理说明自动生成，jsonschema 通过
3. 子步骤校验 + 修正循环（≤3）生效，依赖顺序拦截
4. LNG 样例 4 步跑通，说明书 11 章节完整，下游无回归
5. 全量测试通过（100 + 新增）
