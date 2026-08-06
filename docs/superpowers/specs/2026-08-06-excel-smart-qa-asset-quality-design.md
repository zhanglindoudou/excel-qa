---
comet_change: excel-smart-qa-asset-quality
role: technical-design
canonical_spec: openspec
archived-with: 2026-08-06-excel-smart-qa-asset-quality
status: final
---

# excel-smart-qa 资产质量优化 技术设计

## 1. 背景与目标

`excel-smart-qa` Skill 已能产出完整 6+N 知识资产，但实际使用（LNG 接收站数据解析）暴露资产质量与交付路径问题。本设计深化 open 阶段 design.md 的 D1-D6 决策，给出可落地的实现细节。目标：输出路径清晰、schema 生产级、报告行数准确、表头程序化兜底、质量回归可复用。全部优化为**通用机制**——对任意新 Excel 均适用，不针对特定数据集特化。

## 2. 现状约束

- 架构：opencode + skill 编排，Python 确定性程序，LLM 两次分析由会话模型承担
- 现状代码：`render_assets.py`（渲染）、`parse_excel.py`（解析）、`validate_logical.py`（校验）、`validate_assets.py`（一致性校验）、`templates/schema_analysis{1,2}.json`、`prompts/`
- 分支已有两笔未归档修改：`d8a824a`（表头行号/列名修正应用）、`017b5f5`（分析2 prompt Chunk 实体覆盖）
- 输出路径现状：`output/<数据集名>/` 位于 skill 目录内

## 3. 设计方案

### 3.1 输出目录调整（Q1）

**改动**：
- `render_assets.py` `main()`：`--output` 参数 `default="data/knowledge-assets"`，`render()` 保持接收 output_dir 参数（纯函数可测）
- `SKILL.md`：全部 `output/<数据集名>/` 路径说明改为 `data/knowledge-assets/<数据集名>/`；使用说明标注 BREAKING
- `.gitignore`：新增 `data/knowledge-assets/`

**边界**：`render()` 纯函数签名不变（接收显式 output_dir），仅 `main()` 默认值变化，测试传显式临时路径不受影响。

### 3.2 schema 建表定义增强（Q2）

**schema 扩展**（`templates/schema_analysis2.json`，columns items，additionalProperties 已为 true 故向后兼容）：
```json
"长度": { "type": "integer", "minimum": 1 },
"精度": { "type": "integer", "minimum": 1 },
"标度": { "type": "integer", "minimum": 0 },
"索引": { "enum": ["none", "index", "unique"] }
```
（可选字段，非 required——旧 LLM 输出仍通过校验）

**渲染**（`_render_create_sql`）：
- VARCHAR + 长度 → `VARCHAR(n)`；缺长度 → `VARCHAR(255)` + warning
- DECIMAL + 精度/标度 → `DECIMAL(p,s)`；缺 → `DECIMAL(18,2)` + warning
- 索引=unique → 追加 `UNIQUE`；索引=index → 追加 `INDEX`（列级）；主键字段不再重复加 UNIQUE
- 警告汇总进处理报告「schema 约束回退」章节

**校验**：`validate_assets.py` 对 columns 的约束字段做合法性检查（长度/精度为正整数、索引枚举合法），非法记 warning 不阻塞。

### 3.3 处理报告行数修正（Q3）

- `render_assets.py` 导入 `validate_logical.corrected_total_rows`，`render_processing_report(structure, analysis1, analysis2, ...)` 新增 analysis1 参数
- 报告「总行数」字段：`corrected_total_rows(structure, analysis1)`（表头修正后有效行数）
- 兼容：`render_processing_report` 签名变更，更新所有调用点与测试

### 3.4 表头启发式程序化兜底（Q4）

**`parse_excel.py`**：
- `_header_heuristic(matrix)` 增强：收集所有「非空单元格 ≥2 且其下有非空数据」的候选行；多候选时按「候选行之后连续数据行的非空单元格总数」降序，选数据最完整者
- `_build_sheet` 输出新增 `header_candidates`：全部候选表头行号（1-based 列表），含选定的 header_row
- 结构描述字段可选，旧结构描述无此字段时下游不报错

**`validate_logical.py`**：
- `corrected_total_rows` 保持现状（基于 `表头确认.表头行号`）；`header_candidates` 仅作为校验辅助信息（可选），不作为硬依赖

### 3.5 质量回归测试（Q5）

**`tests/test_quality_regression.py`**：
- Chunk 命中率：内置 13 个典型 query（总览/实体/同义词/口径类），对样例资产 chunks 断言命中率 ≥ 80%
- SQL 可达性：内置 4 个典型业务问题（总量/分省/单站/最大），断言说明书别名映射 + schema 字段足以生成 SQL（缺字段 = 0）
- 命中判定：关键词/同义词集合匹配（query → 应命中的语义关键词）
- 测试资产：重新生成样例资产至新目录后指向其路径
- **设计约束**：query 集合按数据集专属——本测试固定于样例数据，新数据集需扩展 query 集合（文档化说明）

### 3.6 未归档修改纳入（Q6）

- `d8a824a`、`017b5f5` 已提交在分支，作为本 change 基线
- 本 change 任务验证其正确性 + 配套测试，不重复实现

## 4. 数据流

```
新 Excel
  → parse_excel.py（增强表头启发式 + header_candidates）
  → 结构描述.json
  → 分析1（表头确认修正）
  → validate_logical.py（表头修正应用 + corrected_total_rows）
  → 分析2（新 prompt 规则 → Chunk 实体/同义词 + schema 约束）
  → render_assets.py（data/knowledge-assets/ 输出 + 约束渲染 + 报告行数修正）
  → validate_assets.py（一致性 + 约束合法性）
  → 资产 + 报告
  → test_quality_regression.py（命中率 + SQL 可达）
```

## 5. 测试策略

| 层级 | 覆盖 | 断言 |
|---|---|---|
| 单元（render） | 输出路径/约束渲染/回退 | 新路径、VARCHAR(n)/DECIMAL(p,s)/INDEX、回退警告 |
| 单元（parse） | 表头候选 | header_candidates 正确、字段画像不污染 |
| 单元（validate） | 行数修正 | 表头修正后行数 |
| 回归 | Chunk 命中率 | ≥ 80% |
| 回归 | SQL 可达性 | 缺字段 = 0 |
| 端到端 | 全流水线 | 重新生成样例资产成功 |

## 6. 风险与对策

- [schema 约束依赖 LLM 给长度/精度] → 回退默认 + warning，不阻塞；LLM 训练提示词引导
- [header_candidates 仍可能含误判候选] → 仅辅助确认，选中逻辑保守（数据完整性优先）
- [输出路径 BREAKING] → SKILL.md 标注 + 迁移说明
- [回归测试 query 主观] → 阈值保守（≥80%），样例固定保证可重复

## 7. Spec Patch 记录

无——open 阶段 3 个 delta spec 已覆盖全部需求（knowledge-asset-generation schema/目录/报告行数、excel-structure-parsing 表头候选、knowledge-asset-validation 质量回归）。

## 8. 验收标准

1. 资产输出至 `data/knowledge-assets/<数据集名>/`，skill 目录无 `output/`
2. `database_schema.json` 的 create_sql 含字段长度/精度/索引；缺约束有回退与警告
3. 表头修正场景下处理报告行数 = 修正后有效行数
4. 结构描述含 `header_candidates`；多表头/残留行场景数据区域正确
5. 质量回归测试通过（命中率 ≥ 80%、SQL 缺字段 = 0）
6. 全量测试通过（含既有 81 个）
