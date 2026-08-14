# 枚举分析实施计划（纯 Python，TDD）

## 背景

问「L485M(X70M)管材」时 SQL 用 ILIKE 宽匹配把 296 条 L485(X70) 非 M 级误捞（42→338 条），回答失真。根因：SQL 生成时 LLM 临场判断匹配方式，且库内存在带尾随空格的值（'L360M(X52M) ' 与 'L360M(X52M)' 分裂）。

## 目标

入库时用纯 Python 对每个字段做枚举统计与判定，把"匹配方式"固化进说明书：
- 枚举字段（unique_count ≤ 100）→ 说明书标完整枚举值，SQL 用 = / IN
- 自由文本字段（unique_count > 100）→ 说明书标 20-50 示例值，SQL 用 LIKE
- 数字/日期字段 → 不枚举，标规则（日期格式、数值范围）
- 空值统一为 NULL 入库；空值作为枚举值之一（含空值标注）

## 全局约束

- 全部用 TDD（先 RED 测试后实现）；测试在容器内跑：`docker exec qa-backend sh -c 'cd /skills/excel-smart-qa && python -m pytest tests/xxx.py -q'`
- 不部署（用户要求"改完测完，先不着急更新"）；不 commit（工作区有大量未提交改动）
- 不改动既有测试的既有断言（除非行为有意变化，需说明）
- 结构描述 fields 现有字段：type/samples/null_rate/unique_count/min/max/枚举值（parse_excel.py:197-200 已实现 strip+去重+排序+200 截断，unique_count 为全量去重数）
- 中文标识符风格与现有代码一致

## Task 1：入库文本 strip（load_to_db.py）

`_adapt_value`（load_to_db.py:28）：文本值（VARCHAR 字段）入库前 `.strip()`。
- 现有逻辑：`if v is None or (isinstance(v, str) and v.strip() == ""): return None`（保留）
- 新增：VARCHAR 分支中 `isinstance(v, str)` 的值先 `v.strip()` 再返回（数字转字符串分支同样 strip）
- 测试：带前后空格的值入库后无空格；空串仍转 None；数字/日期值不受影响
- 测试文件：tests/test_load_to_db_postgres.py（FakeConn 模式，参照现有测试）

## Task 2：枚举统计与判定（parse_excel.py）

结构描述 fields.<col> 新增判定字段（中文命名，与现有风格一致）：
- `"枚举判定": "enum" | "free_text" | "skip"`
  - type == "text" 且 unique_count ≤ 100 → "enum"
  - type == "text" 且 unique_count > 100 → "free_text"
  - 其他类型（number/date 等）→ "skip"
- `"含空值": true | false`——字段原始数据中存在空值（None 或空白串）时为 true（不因 strip 改变；按原始值判断）
- `"枚举值"`（现有字段）：enum → 完整枚举值列表（现有逻辑，≤100 自然不截断）；free_text → 前 50 个示例值（排序后取前 50）；skip → 空列表
- 现有 MAX_PARSE_ENUM_VALUES=200 截断保留（enum 时不会触发，free_text 取 50）
- 测试：≤100 判 enum；>100 判 free_text（示例值 50 个）；number/date 判 skip；含空值 true；空值占比 95%+3 值 → enum 且含空值 true
- 测试文件：tests/test_parse_excel.py

## Task 3：说明书标注（render_assets.py）

`_render_database_spec_md` 的字段说明表格（现有"（取值：…）"注入逻辑在 _build_enum_map）：
- 枚举字段（枚举判定=enum）：字段说明标注 `（取值：A、B、C…，共N个，含空值NULL，用 = / IN）`——N 为 unique_count；含空值 true 时加"含空值NULL"
- 自由文本字段（free_text）：标注 `（自由文本：示例X、Y…，用 LIKE）`（示例值最多 5 个，顿号分隔）
- 日期字段（skip 且 type=date）：标注 `（日期格式：<推断格式>，范围：<min> ~ <max>）`——格式从 samples 推断（正则匹配 YYYY / YYYY-MM-DD / YYYY/MM/DD 等常见形态，取出现最多的形态；推断不出标"未识别格式"）
- 数字字段（skip 且 type=number）：标注 `（数值范围：<min> ~ <max>）`（min/max 为 None 时省略）
- 现有"（取值：…）"注入逻辑与标注合并（不重复）
- 测试：四类字段的标注断言（枚举/自由文本/日期格式/数字范围）
- 测试文件：tests/test_render_assets.py

## Task 4：SQL 提示词规则 8 追加（rag_pipeline.py）

SQL_SYSTEM_PROMPT 规则 8 **追加**（原有规则全部保留）：
- 说明书字段说明标注"用 = / IN"（枚举完整）→ 用 = / IN（多值 OR；标注"含空值NULL"时加 `OR col IS NULL`）
- 标注"用 LIKE"（自由文本）→ ILIKE（保留原命名差异处理规则）
- 标注日期格式 → 按标注格式写过滤（`col >= 'YYYY-MM-DD' AND col < '...'`）
- 禁止从精确词派生更短关键词泛化（L485M 禁止拆出 L485、X70M 禁止拆出 X70）——不同枚举值是不同的实体，不得混入
- 已有 RED 测试（tests/test_entity_gate.py 的 test_sql_prompt_exact_match_for_complete_enum / test_sql_prompt_iliike_fallback_for_incomplete_enum / test_sql_prompt_forbids_keyword_generalization）必须通过
- 测试文件：tests/test_entity_gate.py（补充断言：规则 8 追加内容存在且原规则保留）

## 完成标准

- 4 个任务全部 RED→GREEN，全量测试无新增失败
- 结构描述/说明书渲染输出符合规格
- 不部署、不 commit
