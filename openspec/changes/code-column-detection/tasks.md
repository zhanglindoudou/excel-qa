# code-column-detection 任务

## 1. 准备
- [x] 1.1 阅读 proposal 与 parse_excel/validate_logical 相关代码，确认改动边界（parse 产出 + validate 消费）
- [x] 1.2 补齐 delta spec 验收场景（前导零定长/混合短码/普通数值/非数字/缩写豁免/词法回归/旧structure兼容）
- [x] 1.3 确认验收标准映射到 spec 两条 requirement

## 2. 实现 — parse_excel code_like 标记
- [x] 2.1 在 tests/test_parse_excel.py 写失败测试：NCESDist/DOC 型列 code_like=true；Enrollment/AvgScrRead=false；含字母/小数=false；全同值无前导零=false
- [x] 2.2 在 parse_excel.py 加 `_is_code_like(values)` 并在 fields 输出 `code_like` 键
- [x] 2.3 跑 test_parse_excel.py 转绿（50 passed）+ 真实 california_schools 集成断言

## 3. 实现 — validate_logical 消费 code_like
- [x] 3.1 在 tests/test_validate_logical.py 写失败测试：缩写编码列(NCESDist,无词法)靠 code_like 豁免 number→text；普通数值列仍报错；旧 structure 无 code_like 键不抛异常
- [x] 3.2 `_is_code_column(col_name, stats=None)` 追加 `stats.get("code_like")` 分支；调用点传 stats
- [x] 3.3 跑 test_validate_logical.py 转绿（29 passed）+ `-k "code or mismatch"` 全仓回归 21 passed

## 4. 收尾
- [x] 4.1 跑全量 skill 测试套件，记录 passed/failed（既有 6 项环境失败除外）
- [x] 4.2 用真实 california_schools 走 parse 验证各编码列 code_like=true、普通列 false（见 test_parse_excel::test_code_like_on_real_bird_california_schools）
- [x] 4.3 勾选本文件所有任务并提交（feat: 编码列识别 code_like）
