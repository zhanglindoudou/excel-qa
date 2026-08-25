## Why

分析2 子工作流当前严格串行（A→B→C→D，「前序步骤未通过不得进入下一步」），但 Step D（检索 Chunk）的 prompt 输入注入段只引用结构描述与分析1——不依赖 A/B/C 任何产出。后果：Step C（schema）修正 3 轮耗尽失败时流水线终止，Chunk 资产从未产出，而 Chunk 与 Schema 的错误正交，互不相关却互相拖累。

## What Changes

- **依赖解耦**：Step D 仅依赖基础输入，与 A/B/C 产出无依赖，可与 C 并行或先行（SKILL.md 阶段四编排修订）。
- **降级模式**：Step C 修正耗尽时流水线不终止，进入降级模式继续产出 Chunk/说明书/索引等其余资产；缺 database_schema.json，处理/校验报告标注降级状态。
- **恢复路径**：修复 C 后按断点续跑语义重跑（全量合并 → 重渲染自动补出 schema 资产并刷新报告）。
- `merge_analysis2` 新增 `--skip-schema`；render/validate 从 analysis2.json 缺键自检出降级（交接物自描述，无标志传播）。

## Impact

- 代码：`scripts/common.py`（判定函数）、`scripts/merge_analysis2.py`、`scripts/render_assets.py`、`scripts/validate_assets.py`、`tests/`（merge/render/validate/e2e 降级用例）
- 编排：`SKILL.md` 阶段四/五与入库/落地/向量化文案
- 契约：`docs/openspec/specs/knowledge-asset-generation/spec.md`（子步骤顺序与依赖 / 合并产物一致性 / schema 输出三处修订）
- 兼容性：正常模式产物结构与行为零变化（jsonschema 完整自检保留）；降级产物有意不含 schema 键
