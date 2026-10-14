---
change: code-column-detection
design-doc: openspec/changes/code-column-detection/design.md
base-ref: 236cb3e5030c8610d14273f9877e76e0705b7260
---

# 编码列识别（code_like）实现计划

## 任务总览

| # | 任务 | 依赖 | 验收依据 |
|---|---|---|---|
| T1 | parse_excel 产出 code_like 统计项 | - | spec: code-column / parse 阶段标记编码列 |
| T2 | validate_logical 消费 code_like 豁免 TYPE_MISMATCH | T1 | spec: code-column / 校验豁免编码列 number→text |

## T1: parse_excel 产出 code_like

**目标**：在字段 profiling 中全列扫描，输出 `code_like` 布尔项。
**文件**：`.opencode/skills/excel-smart-qa/scripts/parse_excel.py`
**接口**：
```python
def _is_code_like(values) -> bool:
    """全部非空值为纯数字串(isdigit) 且存在前导零值(len>1 且 '0' 开头) → True。"""
```
fields dict 增加 `"code_like": _is_code_like(nonempty_values)`（约 line 310-315 输出处）。
**测试**（tests/test_parse_excel.py，先失败）：
- NCESDist 型 ['0691051','0691052'] → code_like True
- DOC 型 ['00','01',...,'78']（部分前导零）→ True
- Enrollment 型 ['1200','350']（无前导零）→ False
- AvgScrRead ['450','500'] → False
- 含字母 ['A1','B2'] → False
- 小数 ['3.5','2.0'] → False（isdigit 排除）
- 单值/空 → False
**验收**：`_is_code_like` 对真实 california_schools 各编码列返回 True、普通数值列 False。

## T2: validate_logical 消费 code_like

**目标**：TYPE_MISMATCH 豁免条件加入 code_like。
**文件**：`.opencode/skills/excel-smart-qa/scripts/validate_logical.py`
**接口**：
```python
def _is_code_column(col_name, stats=None) -> bool:
    # 保留原词法分支；追加：if stats and stats.get("code_like"): return True
```
调用点（line ~133）由 `_is_code_column(col)` 改为 `_is_code_column(col, stats)`。
**测试**（tests/test_validate_logical.py，先失败）：
- 缩写编码列 'NCESDist'（无词法命中）+ code_like=True + number→text → 无 TYPE_MISMATCH
- 普通数值列 '运量' + code_like=False + number→text → 仍报 TYPE_MISMATCH
- 旧 structure 字段无 code_like 键 + number→text（非词法列）→ 不抛异常，按词法判定
- 回归：'County Code'（词法命中）number→text 仍豁免
**验收**：test_validate_logical.py 全绿；california_schools 分析1 不再因这批编码列死循环。
