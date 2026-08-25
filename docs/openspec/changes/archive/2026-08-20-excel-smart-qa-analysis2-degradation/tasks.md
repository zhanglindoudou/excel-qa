## 1. 程序层降级判定与合并

- [x] 1.1 `scripts/common.py` 新增 `is_analysis2_degraded`（键缺失即降级）
- [x] 1.2 `scripts/merge_analysis2.py` `--skip-schema` 降级合并（省略 schema 键、轻量断言替代 jsonschema、处理说明标注）+ 互斥校验
- [x] 1.3 `tests/test_merge_analysis2.py` 降级 3 用例

## 2. 渲染与校验降级守卫

- [x] 2.1 `scripts/render_assets.py`：主流程单守卫（cleaning/schema/派生标记）、`_render_index` schema 条目条件化、`asset_files(degraded)`、处理报告 marker 刷新 + `render_processing_report(degraded=)`
- [x] 2.2 `scripts/validate_assets.py`：`_validate_relations`/`draft_errors` 降级跳过、校验报告降级 header 行
- [x] 2.3 `tests/test_render_assets.py` 降级 4 用例、`tests/test_validate_assets.py` 降级 4 用例
- [x] 2.4 `tests/test_e2e.py` 降级流水线 1 用例

## 3. 编排与契约

- [x] 3.1 `SKILL.md` 阶段四 D 独立 + 降级模式小节（触发/合并命令/不可用能力/恢复路径/--all 禁止）+ 阶段五/入库/落地/向量化/使用说明文案
- [x] 3.2 live spec 三处 requirement 修订（子步骤顺序与依赖 / 合并产物一致性 / schema 输出豁免）
- [x] 3.3 全量测试 `python -m pytest tests/ -q`：新增用例全绿，基线预存失败（db_utils 环境变量污染 2、e2e 层级误判回归 4、prompt_quality 1）不在本批次
