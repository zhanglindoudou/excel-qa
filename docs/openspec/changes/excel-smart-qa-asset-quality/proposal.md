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
