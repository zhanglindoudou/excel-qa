## Context

分析2 子工作流四步的依赖真相（prompt 输入注入段证实）：A→B→C 串行（B 依赖 A 表清单、C 依赖 B 字段信息），Step D 只依赖结构描述 + analysis1。原 SKILL.md 规定 D 在 C 之后串行执行，C 失败即整体终止。

## Goals / Non-Goals

**Goals:**
- Step C 失败不拖累 Chunk 产出（降级模式），错误隔离完整生效
- 恢复路径清晰：修复 C → 全量合并 → 重渲染自动补全
- 正常模式产物结构与校验强度零变化

**Non-Goals:**
- 不改 templates/schema_analysis2.json（降级产物有意不合规）
- 不改 validate_analysis2_parts.py（C 门禁照旧严格）
- 不改 load_to_db/materialize/vectorize_chunks 等（缺文件自然失败，SKILL 层面禁止）
- 不给 render/validate 加 CLI 标志（交接物自描述）

## Decisions

### D1: 降级状态表示 — analysis2.json 缺键自描述
合并产物不含「数据库schema与入库材料」键即降级（`common.is_analysis2_degraded` 唯一权威判定），render/validate 自检出，无标志传播。键存在但为空 dict 不算降级。

### D2: merge 降级路径 — `--skip-schema` 显式触发
- 正常模式：jsonschema 完整自检保留（校验强度不减）
- 降级模式：跳过完整 jsonschema（模板顶层 required 含 schema 键必然失败），改轻量断言（说明书章节齐全 + 检索Chunk 存在），处理说明标注降级与恢复路径
- `--skip-schema` 与 `--schema` 同时给出时打印 warning 并忽略 schema（确定性）

### D3: render 降级守卫 — 主流程单守卫
`_cleaning_rules_map` + `_render_database_schema` + 派生标记注入整体移入 `if not degraded:` 块（`_render_database_schema` 返回值被 3 处消费，函数内返回 None 会分散守卫）；`_render_index` 函数内自检省略 schema 条目；`asset_files(degraded)` 剔除 database_schema.json；处理报告「文件不存在或降级 marker 与状态不符」时覆盖写（恢复后报告自动刷新，防「文件存在即跳过」残留旧状态）。

### D4: validate 降级守卫 — 跳过表关系与 draft_errors
`_validate_relations` 与 `draft_errors` 移入 `if not degraded:` 块（draft_errors 对空 tables 会给层级数据集误报 HIER_*）；其余校验（说明书字段/指标/Chunk 纯净性）强度不减；校验报告追加降级 header 行（不混入 error/warning 清单，避免被修正循环误消费）。

## Risks / Trade-offs

- [降级数据集说明书缺枚举标注（enum 映射依赖 schema tables）] → 处理报告显式标注，恢复后重渲染自动恢复
- [层级数据集降级时 draft_errors 强校验跳过] → tables 整体缺失本无校验对象；单测 test_validate_degraded_hierarchy_skips_hier_errors 锁行为
- [处理报告 marker 对比基于文本包含「降级模式」] → DEGRADED_REPORT_MARKER 常量统一，单测锁刷新双向行为

## Migration Plan

1. common.py 判定函数 → 2. merge + 单测 → 3. render + 单测 → 4. validate + 单测 → 5. e2e 降级路径 → 6. SKILL.md + live spec 修订 → apply 归档
