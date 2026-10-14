---
change: code-column-detection
date: 2026-10-14
base-ref: 236cb3e5030c8610d14273f9877e76e0705b7260
result: PASS
---

# code-column-detection 验证报告

## 测试执行

| 命令 | 结果 | 备注 |
|---|---|---|
| `pytest tests/test_parse_excel.py -q` | 51 passed | 含 7 个 _is_code_like 单元 + 1 真实数据集成 |
| `pytest tests/test_validate_logical.py -q` | 29 passed | 含 4 个 code_like 豁免/兼容测试 |
| `pytest tests/ -q -k "code or mismatch"` | 21 passed, 353 deselected | 全仓相关回归无破坏 |
| 端到端 run_eval_bird（三库各10题） | california_schools **首次入库成功** | 死循环实测解除 |

## 逐条核验

| # | requirement / scenario | 结论 | 证据 |
|---|---|---|---|
| R1/S1 | 前导零定长编码列 → code_like=true | PASS | test_is_code_like_leading_zero_fixed_length(['0691051','0691052']→True)；真实 NCESDist='0691051' 集成断言 True |
| R1/S2 | 混合前导零短码列 → true | PASS | test_is_code_like_partial_leading_zero_short(['00','01','02','78']→True)；真实 DOC 集成断言 True |
| R1/S3 | 普通数值列(无前导零) → false | PASS | test_is_code_like_plain_numbers_no_leading_zero + avg_score_values；真实 Enrollment/AvgScrRead 集成 False |
| R1/S4 | 非纯数字列 → false | PASS | test_is_code_like_with_letters(['A1','B2'])、test_is_code_like_decimals_excluded(['3.5','2.0'])、empty_and_single_value |
| R2/S1 | 缩写编码列靠 code_like 豁免 | PASS | test_code_like_exempts_lexically_unmatched_column('NCESDist'+code_like=True+number→text⇒无TYPE_MISMATCH)；真实 schools.NCESDist._is_code_column=True |
| R2/S2 | 词法命中仍豁免(回归保护) | PASS | test_lexical_hit_still_exempt_without_code_like('County Code')；真实 frpm.County Code/District Code 豁免=True |
| R2/S3 | 普通数值列仍报错(防过度放宽) | PASS | test_not_code_like_numeric_column_still_mismatch('运量'+code_like=False⇒仍报) |
| R2/S4 | 旧 structure 无 code_like 键向后兼容 | PASS | test_missing_code_like_key_is_backward_compatible(无键不抛异常,退化为词法判定) |

## 发现的问题

无 FAIL。实现与 spec 完全一致。

补充观察（非本 change 范围，记录备查）：
- `Ext`(分机号) 因碰巧含前导零被 code_like 判 True——语义上确为标识符，判 True 无害；且豁免仅作用 number→text 方向，LLM 若坚持 number 不会被强制改。风险可控。

## 端到端验证（超出单测的关键验收）

三个缺陷联动后完整链路实测：
- 修复前：california_schools 分析1 修正超限（3轮+兜底全失败），整库无法入库。
- 修复后：california_schools **入库成功**，三库各10题全部跑通，judge 基线 46.67%（14/30）。
- 失败分布：入库失败 0 / 检索失败 0 / 空结果闸门 0 —— 基础设施类失败清零，剩余均为语义层"结果错误"。

## 未覆盖 / 未验证

无 UNVERIFIED 条目。所有 requirement/scenario 均有自动化测试或真实数据证据支撑。
