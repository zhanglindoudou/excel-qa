---
archived-with: 2026-08-06-excel-smart-qa-analysis1-schema
status: final
---
﻿---
change: excel-smart-qa-analysis1-schema
design-doc: docs/superpowers/specs/2026-08-06-excel-smart-qa-analysis1-schema-design.md
base-ref: 92eb55712d3c33186fb94784111b0e498c889966
---

# 分析1 扩写提示词与 Schema 对齐 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 `templates/schema_analysis1.json` 与 `scripts/validate_logical.py` 更新到与扩写的 `prompts/分析1.prompt.md` 一致（来源Sheet/业务角色/类型细化），保持向后兼容。

**Architecture:** schema 新增可选字段（来源Sheet/业务角色）、字段类型建议 enum 扩展（+integer/decimal/datetime）、validate_logical 类型家族映射（number/date 家族放宽）+ 来源Sheet warning 校验。不改变下游 analysis2/render。

**Tech Stack:** Python 3.10 / jsonschema / pytest

## Global Constraints

- 产物语言：zh-CN（注释/报告中文，标识符英文）
- 向后兼容：新 schema 字段全部可选（非 required），旧 LLM 输出仍通过校验
- 类型家族白名单：仅 number↔{number,integer,decimal}、date↔{date,datetime} 放宽；text/mixed/boolean/empty 不放宽
- 来源Sheet 校验为 warning 级（不存在报 warning，缺失字段不检查）
- TDD：每任务先失败测试 → 实现 → 通过 → 提交
- 全量回归：`python -m pytest .opencode/skills/excel-smart-qa/tests/ -q` 必须全绿（含既有 93）

---

- [x] Task 1: schema_analysis1.json 扩展（tasks.md 1.1-1.3）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/templates/schema_analysis1.json`
- Modify: `.opencode/skills/excel-smart-qa/tests/test_schemas.py`

**Interfaces:**
- Consumes: 无
- Produces: 字段语义 items 新增 `来源Sheet`/`业务角色`（可选）、`字段类型建议` enum 7 值；候选模型字段新增 `业务角色`/`来源Sheet`（可选）

- [x] **Step 1: 写失败测试**

在 `tests/test_schemas.py` 追加：
```python
# ---- Task 1: 扩写 prompt schema 对齐 ----

def test_analysis1_new_fields_pass():
    """来源Sheet/业务角色/细化类型为合法输出，应通过校验。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    good = {
        "业务理解": "测试",
        "字段语义": [
            {"列名": "运量", "业务含义": "运量", "字段类型建议": "decimal", "来源Sheet": "主表", "业务角色": "measure"}
        ],
        "候选逻辑模型": [{
            "表名": "t", "表说明": "t", "粒度": "行",
            "字段": [{"字段名": "vol", "来源列": "运量", "来源Sheet": "主表", "业务角色": "measure",
                      "字段类型": "DECIMAL", "字段说明": "运量", "主键": False}],
            "表关系": [],
        }],
        "数据处理方案": [],
        "无依据推断说明": "",
    }
    assert v.is_valid(good)

def test_analysis1_integer_decimal_accepted():
    """字段类型建议 integer/decimal/datetime 应被 enum 接受。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    for t in ["integer", "decimal", "datetime"]:
        good = {
            "业务理解": "测试",
            "字段语义": [{"列名": "c", "业务含义": "x", "字段类型建议": t}],
            "候选逻辑模型": [{"表名": "t", "表说明": "t", "粒度": "行",
                              "字段": [{"字段名": "f", "来源列": "c", "字段类型": "INT",
                                        "字段说明": "x", "主键": False}], "表关系": []}],
            "数据处理方案": [], "无依据推断说明": "",
        }
        assert v.is_valid(good), f"类型 {t} 应被接受"

def test_analysis1_invalid_business_role():
    """业务角色不在 enum 内应校验失败。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    bad = {
        "业务理解": "测试",
        "字段语义": [{"列名": "c", "业务含义": "x", "字段类型建议": "text", "业务角色": "weird"}],
        "候选逻辑模型": [{"表名": "t", "表说明": "t", "粒度": "行",
                          "字段": [{"字段名": "f", "来源列": "c", "字段类型": "VARCHAR",
                                    "字段说明": "x", "主键": False}], "表关系": []}],
        "数据处理方案": [], "无依据推断说明": "",
    }
    errors = list(v.iter_errors(bad))
    assert any("weird" in e.message for e in errors)
```

- [x] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_schemas.py -v`
Expected: FAIL（integer 不在 enum、业务角色/来源Sheet 非 additionalProperties 约束问题——enum 校验失败）

- [x] **Step 3: 实现 schema 扩展**

`templates/schema_analysis1.json`：
- `properties.字段语义.items.properties.字段类型建议.enum` → `["integer", "decimal", "text", "date", "datetime", "boolean", "mixed"]`
- 同 items 追加 `"来源Sheet": {"type": "string"}`、`"业务角色": {"enum": ["identifier", "dimension", "measure", "attribute", "time"]}`
- `properties.候选逻辑模型.items.properties.字段.items.properties` 追加 `"业务角色": {...}`、`"来源Sheet": {"type": "string"}`

- [x] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_schemas.py -v`
Expected: PASS（含新 3 用例 + 既有）

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/templates/schema_analysis1.json .opencode/skills/excel-smart-qa/tests/test_schemas.py
git commit -m "feat(skill): analysis1 schema 扩展来源Sheet/业务角色/类型细化"
```

---

- [x] Task 2: validate_logical 类型映射与来源Sheet 校验（tasks.md 2.1-2.3）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/validate_logical.py`
- Modify: `.opencode/skills/excel-smart-qa/tests/test_validate_logical.py`

**Interfaces:**
- Consumes: `_validate_semantics`（既有）
- Produces: `TYPE_FAMILIES` 常量、`_type_compatible(inferred, suggested)` 函数、来源Sheet warning（UNKNOWN_SHEET）

- [x] **Step 1: 写失败测试**

在 `tests/test_validate_logical.py` 追加：
```python
# ---- Task 2: 类型家族映射与来源Sheet ----

def test_number_family_compatible():
    """结构推断 number ↔ 建议 integer/decimal 应兼容。"""
    st = _structure()  # 运量 type=number
    a = _analysis()
    a["字段语义"][1]["字段类型建议"] = "decimal"
    errors = _errors(structure=st, analysis=a)
    assert not any("类型不一致" in e["message"] for e in errors)

def test_text_number_still_mismatch():
    """text ↔ number 仍应报类型不一致。"""
    st = _structure()
    a = _analysis()
    a["字段语义"][1]["字段类型建议"] = "text"  # 结构推断 number
    errors = _errors(structure=st, analysis=a)
    assert any("类型不一致" in e["message"] for e in errors)

def test_unknown_source_sheet_warning():
    """字段语义含不存在的来源Sheet 应报 warning（UNKNOWN_SHEET）。"""
    st = _structure()
    a = _analysis()
    a["字段语义"][0]["来源Sheet"] = "幽灵Sheet"
    errors = _errors(structure=st, analysis=a)
    assert any(e["severity"] == "warning" and "幽灵Sheet" in e["message"] for e in errors)

def test_existing_source_sheet_ok():
    """来源Sheet 存在于结构描述时不报错。"""
    st = _structure()
    a = _analysis()
    a["字段语义"][0]["来源Sheet"] = "主表"
    errors = _errors(structure=st, analysis=a)
    assert not any("来源Sheet" in e["message"] for e in errors)
```

- [x] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_validate_logical.py -v`
Expected: FAIL（decimal 建议报类型不一致；来源Sheet 无校验）

- [x] **Step 3: 实现**

`scripts/validate_logical.py`：
- 模块级常量：`TYPE_FAMILIES = {"number": {"number", "integer", "decimal"}, "date": {"date", "datetime"}}`
- `_validate_semantics` 的类型判断改为：
```python
def _type_compatible(inferred, suggested):
    if inferred == suggested:
        return True
    fam = TYPE_FAMILIES.get(inferred)
    return fam is not None and suggested in fam
```
  替换 `if suggested and suggested != stats["type"]` 为 `if suggested and not _type_compatible(stats["type"], suggested)`
- 来源Sheet 校验（warning）：`_validate_semantics` 内，item 含 `来源Sheet` 时 `_all_sheet_names(structure)` 检查，不存在 → `_warning("UNKNOWN_SHEET", f"引用了不存在的 Sheet: {sheet}", path)`

- [x] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_validate_logical.py -v`
Expected: PASS（含新 4 用例 + 既有）

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/validate_logical.py .opencode/skills/excel-smart-qa/tests/test_validate_logical.py
git commit -m "feat(skill): validate_logical 类型家族映射与来源Sheet 校验"
```

---

- [x] Task 3: 端到端验证与收尾（tasks.md 3.1-3.3）

**Files:**
- 运行：LNG 样例重新跑分析1

**Interfaces:**
- Consumes: Task 1-2 产出

- [x] **Step 1: LNG 样例重跑分析1**

```bash
cd .opencode/skills/excel-smart-qa
# 用扩写版 prompt 重新生成 analysis1（含来源Sheet/业务角色/细化类型）
python -m scripts.parse_excel --input "D:\3zhan\Downloads\LNG接收站-进口量-预测-年.xlsx" --outdir work --name "LNG接收站-进口量-预测-年"
python -m scripts.validate_logical --structure work/.../结构描述.json --analysis work/.../analysis1.json --round 1
```
（analysis1 由会话模型按扩写 prompt 重新生成，含新字段；校验应 0 error）

- [x] **Step 2: 全量测试**

Run: `python -m pytest .opencode/skills/excel-smart-qa/tests/ -q`
Expected: 全部通过（既有 93 + 新增 7）

- [x] **Step 3: 代码审查（review_mode standard 最终轻量审查）**

主会话内联审查（子代理环境不可用，此前已确认此模式），覆盖 diff 的正确性/兼容性。

- [x] **Step 4: 提交**

```bash
git add work/LNG接收站-进口量-预测-年/analysis1.json 2>/dev/null; git status --short
# work/ 被 gitignore，仅提交代码/文档变更；无资产变更则跳过
```

---

## 验收标准（Definition of Done）

1. `python -m pytest .opencode/skills/excel-smart-qa/tests/ -q` 全部通过
2. schema_analysis1.json 支持 来源Sheet/业务角色/细化类型，旧输出兼容
3. validate_logical 类型家族映射正确（number/date 兼容，text↔number 不兼容）
4. 来源Sheet warning 生效
5. LNG 样例重跑分析1 jsonschema + validate 通过
6. 代码审查通过，无 CRITICAL
7. build 退出：`comet guard excel-smart-qa-analysis1-schema build --apply` ALL PASSED → phase=verify
