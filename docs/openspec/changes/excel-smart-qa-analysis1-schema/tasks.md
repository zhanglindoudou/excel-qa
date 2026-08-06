## 1. schema 扩展

- [x] 1.1 扩展 `templates/schema_analysis1.json`：字段语义 items 新增可选 `来源Sheet`、`业务角色`（enum identifier/dimension/measure/attribute/time）；`字段类型建议` enum 细化为 integer/decimal/text/date/datetime/boolean/mixed
- [x] 1.2 扩展候选逻辑模型字段 items：新增可选 `业务角色`、`来源Sheet`
- [x] 1.3 更新 `tests/test_schemas.py`：新字段合法输出通过校验、业务角色非法 enum 校验失败、细化类型可接受

## 2. 程序校验适配

- [x] 2.1 修改 `scripts/validate_logical.py`：类型一致性校验支持 number↔integer/decimal、date↔date/datetime 兼容映射
- [x] 2.2 新增 `来源Sheet` 存在性校验（warning 级，可选字段缺失不报错）
- [x] 2.3 更新 `tests/test_validate_logical.py` 相关测试

## 3. 验证与收尾

- [ ] 3.1 用 LNG 样例重新跑分析1（扩写 prompt 输出经 jsonschema 校验通过）
- [ ] 3.2 全量测试 `python -m pytest tests/ -q` 全绿
- [ ] 3.3 代码审查（review_mode standard 最终轻量审查）
