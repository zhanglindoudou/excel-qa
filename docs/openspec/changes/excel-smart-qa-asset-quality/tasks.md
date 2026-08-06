## 1. 输出目录调整

- [x] 1.1 修改 `render_assets.py`：`--output` 默认值改为 `data/knowledge-assets`，输出根目录逻辑同步
- [x] 1.2 更新 `SKILL.md`：输出路径约定改为 `data/knowledge-assets/<数据集名>/`，更新使用说明与前置检查
- [x] 1.3 更新 `.gitignore`：忽略 `data/knowledge-assets/`
- [x] 1.4 新增/更新测试：断言渲染输出到 `data/knowledge-assets/<数据集名>/`（替换旧 `output/` 断言）

## 2. schema 建表定义增强

- [x] 2.1 扩展 `templates/schema_analysis2.json`：columns 增加可选约束字段（VARCHAR 长度、DECIMAL 精度/标度、索引标记）
- [x] 2.2 修改 `render_assets.py` 的 `_render_create_sql`：渲染 VARCHAR(n)、DECIMAL(p,s)、索引（INDEX/UNIQUE）；约束缺失时回退默认值并记警告
- [x] 2.3 更新测试：断言 create_sql 含长度/精度/索引，缺失约束有回退与警告

## 3. 处理报告行数修正

- [x] 3.1 修改 `render_assets.py`：`render_processing_report` 调用 `corrected_total_rows`（自 validate_logical 导入）输出有效行数
- [x] 3.2 更新测试：表头修正场景下处理报告行数为修正后值

## 4. 表头启发式程序化兜底

- [x] 4.1 修改 `parse_excel.py`：`_build_sheet` 生成 `header_candidates`（候选表头行 1-based 列表），启发式优先选「其后连续数据完整」的候选
- [x] 4.2 更新 `validate_logical.py`：`header_candidates` 存在时辅助表头行号校验（可选字段，缺失不报错）
- [x] 4.3 更新测试：多表头行/残留行场景下 header_candidates 正确、数据区域不污染

## 5. 质量回归测试

- [x] 5.1 新增 `tests/test_quality_regression.py`：内置典型 query 集合，对样例资产断言 Chunk 命中率 ≥ 80%
- [x] 5.2 同测试文件：内置典型业务问题，断言 SQL 可达性（缺字段 = 0）
- [x] 5.3 将质量回归测试纳入 `SKILL.md` 使用说明（可选运行）

## 6. 端到端验证与收尾

- [ ] 6.1 重新生成 v2 样例资产至新目录 `data/knowledge-assets/`，验证五阶段流水线 + 全部测试通过
- [ ] 6.2 验证未归档修改（d8a824a、017b5f5）在本 change 下正确生效（表头修正、prompt 增强）
- [ ] 6.3 全量回归：`python -m pytest .opencode/skills/excel-smart-qa/tests/ -q` 全部通过
- [ ] 6.4 代码审查（按 review_mode standard 执行最终轻量审查）
