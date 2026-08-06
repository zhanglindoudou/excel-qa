---
archived-with: 2026-08-06-excel-smart-qa-asset-quality
status: final
---
﻿---
change: excel-smart-qa-asset-quality
design-doc: docs/superpowers/specs/2026-08-06-excel-smart-qa-asset-quality-design.md
base-ref: a07656983e6a83640cc8aa9e842c81dae57f3718
---

# excel-smart-qa 资产质量优化 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 优化 excel-smart-qa Skill 的资产质量与交付路径（输出目录、schema 约束、报告行数、表头兜底、质量回归测试），全部为通用机制，对新 Excel 同样适用。

**Architecture:** 在既有五阶段流水线上做增量增强：render_assets 改输出路径与建表 SQL 渲染、parse_excel 加表头候选、validate_logical 复用行数修正、新增质量回归测试。不重写架构、不新增依赖。

**Tech Stack:** Python 3.10 / openpyxl / pandas / jsonschema / pytest

## Global Constraints

- 产物语言：zh-CN（代码注释/报告/prompt 中文，标识符英文）
- 输出路径：资产 → `data/knowledge-assets/<数据集名>/`（BREAKING，SKILL.md 同步更新）
- schema 约束：VARCHAR 长度、DECIMAL 精度/标度、索引标记（可选字段，缺约束回退默认并记警告）
- 表头兜底：`header_candidates` 为可选字段，旧结构描述无此字段不报错
- 质量回归：命中率 ≥ 80%、SQL 缺字段 = 0（阈值可调）
- TDD：每任务先失败测试 → 实现 → 通过 → 提交
- 全量回归：`python -m pytest .opencode/skills/excel-smart-qa/tests/ -q` 必须全绿（含既有 81 个）

---

- [x] Task 1: 输出目录调整（tasks.md 1.1-1.4）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/render_assets.py`（main 参数默认值）
- Modify: `.opencode/skills/excel-smart-qa/SKILL.md`（路径约定）
- Modify: `.gitignore`
- Modify: `.opencode/skills/excel-smart-qa/tests/test_render_assets.py`

**Interfaces:**
- Consumes: 无（独立改动）
- Produces: `render_assets.main()` 的 `--output` 默认值 = `data/knowledge-assets`；`render()` 签名不变

- [x] **Step 1: 写失败测试**

在 `tests/test_render_assets.py` 追加：
```python
def test_main_default_output_dir(tmp_path):
    """--output 缺省时应指向 data/knowledge-assets。"""
    import argparse
    from scripts import render_assets
    # main 的 argparse 默认值断言
    ap = render_assets._build_parser()
    ns = ap.parse_args(["--structure", "s.json", "--analysis1", "a1.json",
                        "--analysis2", "a2.json", "--name", "数据集"])
    assert ns.output == "data/knowledge-assets"
```

- [x] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_render_assets.py::test_main_default_output_dir -v`
Expected: FAIL（AttributeError: _build_parser 不存在）

- [x] **Step 3: 实现**

将 `render_assets.py` 的 `main()` 中 argparse 定义提取为模块级函数 `_build_parser()`，`--output` 参数加 `default="data/knowledge-assets"`：
```python
def _build_parser():
    ap = argparse.ArgumentParser(description="阶段四：知识资产生成与渲染")
    ap.add_argument("--structure", required=True)
    ap.add_argument("--analysis1", required=True)
    ap.add_argument("--analysis2", required=True)
    ap.add_argument("--output", default="data/knowledge-assets", help="output 根目录")
    ap.add_argument("--name", required=True, help="数据集名")
    return ap
```
`main()` 改为 `args = _build_parser().parse_args(argv)`。

- [x] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_render_assets.py -v`
Expected: PASS（含既有用例 + 新用例）

- [x] **Step 5: 更新 SKILL.md 与 .gitignore**

- SKILL.md 中所有 `output/<数据集名>/` → `data/knowledge-assets/<数据集名>/`；渲染命令 `--output output` → `--output data/knowledge-assets`（或省略参数用默认值）
- `.gitignore` 追加一行 `data/knowledge-assets/`

- [x] **Step 6: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/render_assets.py .opencode/skills/excel-smart-qa/SKILL.md .gitignore .opencode/skills/excel-smart-qa/tests/test_render_assets.py
git commit -m "feat(skill): 资产输出目录移至 data/knowledge-assets"
```

---

- [x] Task 2: schema 建表定义增强（tasks.md 2.1-2.3）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/templates/schema_analysis2.json`
- Modify: `.opencode/skills/excel-smart-qa/scripts/render_assets.py`（_render_create_sql）
- Modify: `.opencode/skills/excel-smart-qa/scripts/validate_assets.py`（约束合法性校验）
- Modify: `.opencode/skills/excel-smart-qa/tests/test_render_assets.py`
- Modify: `.opencode/skills/excel-smart-qa/tests/test_schemas.py`

**Interfaces:**
- Consumes: `_safe_identifier`（render_assets 现有）
- Produces: columns 可选字段 `长度`/`精度`/`标度`/`索引`；`_render_create_sql` 渲染约束；缺约束回退 `VARCHAR(255)`/`DECIMAL(18,2)` 且 `render()` 返回的 warnings 列表

- [x] **Step 1: 写失败测试**

在 `tests/test_render_assets.py` 追加：
```python
def test_create_sql_with_constraints():
    t = {
        "表名": "t", 
        "columns": [
            {"字段名": "name", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "长度": 50},
            {"字段名": "amount", "字段类型": "DECIMAL", "是否可空": True, "主键": False, "精度": 12, "标度": 2},
            {"字段名": "code", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "长度": 10, "索引": "unique"},
        ],
    }
    sql = render_assets._render_create_sql(t)
    assert "VARCHAR(50)" in sql
    assert "DECIMAL(12,2)" in sql
    assert "UNIQUE" in sql

def test_create_sql_constraint_fallback(tmp_path):
    t = {"表名": "t", "columns": [
        {"字段名": "a", "字段类型": "VARCHAR", "是否可空": True, "主键": False},
        {"字段名": "b", "字段类型": "DECIMAL", "是否可空": True, "主键": False},
    ]}
    sql, warnings = render_assets._render_create_sql_with_warnings(t)
    assert "VARCHAR(255)" in sql
    assert "DECIMAL(18,2)" in sql
    assert len(warnings) == 2
```

- [x] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_render_assets.py::test_create_sql_with_constraints tests/test_render_assets.py::test_create_sql_constraint_fallback -v`
Expected: FAIL（约束未渲染）

- [x] **Step 3: 扩展 schema**

`templates/schema_analysis2.json` 的 `columns.items.properties` 追加（optional，不加入 required）：
```json
"长度": { "type": "integer", "minimum": 1 },
"精度": { "type": "integer", "minimum": 1 },
"标度": { "type": "integer", "minimum": 0 },
"索引": { "enum": ["none", "index", "unique"] }
```

- [x] **Step 4: 实现约束渲染**

`render_assets.py` 修改 `_render_create_sql`：
- 保持现有签名（测试 1 用）；新增内部 `_render_create_sql_with_warnings(table)` 返回 `(sql, warnings)`，`_render_create_sql` 调它只返回 sql
- VARCHAR：`长度` → `VARCHAR(n)`；缺 → `VARCHAR(255)` + warning
- DECIMAL：`精度`+`标度` → `DECIMAL(p,s)`；缺 → `DECIMAL(18,2)` + warning
- 索引=unique → 列定义追加 `UNIQUE`；索引=index → 追加 `INDEX`；主键字段不追加 UNIQUE
- `render()` 收集各表 warnings，追加到处理报告「schema 约束回退」章节

- [x] **Step 5: 更新 schema 测试**

`tests/test_schemas.py` 追加：
```python
def test_analysis2_optional_constraints_pass():
    schema = _load_schema("schema_analysis2.json")
    v = jsonschema.Draft202012Validator(schema)
    good = { ... }  # 用 test_analysis2_valid_sample_passes 的 good，columns 加 长度/精度/标度/索引 字段
    assert v.is_valid(good)

def test_analysis2_constraint_types_enforced():
    schema = _load_schema("schema_analysis2.json")
    v = jsonschema.Draft202012Validator(schema)
    bad = { ... }  # 长度 设为 "abc"（非整数）
    assert not v.is_valid(bad)
```

- [x] **Step 6: 实现校验**

`validate_assets.py` 对 columns 约束字段做合法性检查（长度/精度/标度正整数、索引枚举合法），非法记 warning（不阻塞）：
```python
# 在 _validate_spec_fields 或新增函数
VALID_INDEX = {"none", "index", "unique"}
def _validate_column_constraints(analysis2, errors):
    for t in analysis2["数据库schema与入库材料"]["tables"]:
        for c in t.get("columns", []):
            for field in ("长度", "精度", "标度"):
                v = c.get(field)
                if v is not None and (not isinstance(v, int) or v <= 0):
                    errors.append(_warning("CONSTRAINT_INVALID", f"字段约束非法: {c.get('字段名')}.{field}={v}"))
            idx = c.get("索引")
            if idx is not None and idx not in VALID_INDEX:
                errors.append(_warning("CONSTRAINT_INVALID", f"索引标记非法: {c.get('字段名')}.索引={idx}"))
```

- [x] **Step 7: 运行确认通过**

Run: `python -m pytest tests/test_render_assets.py tests/test_schemas.py -v`
Expected: PASS

- [x] **Step 8: 提交**

```bash
git add .opencode/skills/excel-smart-qa/templates/schema_analysis2.json .opencode/skills/excel-smart-qa/scripts/render_assets.py .opencode/skills/excel-smart-qa/scripts/validate_assets.py .opencode/skills/excel-smart-qa/tests/test_render_assets.py .opencode/skills/excel-smart-qa/tests/test_schemas.py
git commit -m "feat(skill): schema 建表约束增强与回退"
```

---

- [x] Task 3: 处理报告行数修正（tasks.md 3.1-3.2）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/render_assets.py`（render_processing_report）
- Modify: `.opencode/skills/excel-smart-qa/tests/test_render_assets.py`

**Interfaces:**
- Consumes: `validate_logical.corrected_total_rows(structure, analysis)`（已有）
- Produces: `render_processing_report(structure, analysis1, analysis2, dataset_name, ...)` 新增 analysis1 参数

- [x] **Step 1: 写失败测试**

在 `tests/test_render_assets.py` 追加：
```python
def test_processing_report_corrected_rows(tmp_path):
    from scripts import validate_logical
    st = _structure()  # 复用现有，构造 total_rows 含残留
    st["sheets"][0]["data_range"]["end_row"] = 53
    st["total_rows"] = 51
    a1 = _analysis1()
    a1["表头确认"] = {"表头行号": 4, "列名修正": []}
    report = render_assets.render_processing_report(st, a1, _analysis2(), "数据集A")
    assert "总行数: 49" in report  # 53 - 4 = 49
```

- [x] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_render_assets.py::test_processing_report_corrected_rows -v`
Expected: FAIL（行数仍显示 51 或签名不符）

- [x] **Step 3: 实现**

`render_assets.py`：
- 顶部 `from scripts.validate_logical import corrected_total_rows`
- `render_processing_report(structure, analysis1, analysis2, dataset_name, validation_ok=True, rounds=0)` 签名新增 analysis1
- `f"- 总行数: {corrected_total_rows(structure, analysis1)}"` 替换 `structure['total_rows']`
- `render()` 内调用处传入 analysis1

- [x] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_render_assets.py -v`
Expected: PASS

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/render_assets.py .opencode/skills/excel-smart-qa/tests/test_render_assets.py
git commit -m "feat(skill): 处理报告行数应用表头修正"
```

---

- [x] Task 4: 表头启发式程序化兜底（tasks.md 4.1-4.3）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/parse_excel.py`（_header_heuristic、_build_sheet）
- Modify: `.opencode/skills/excel-smart-qa/scripts/validate_logical.py`（可选读取 header_candidates）
- Modify: `.opencode/skills/excel-smart-qa/tests/test_parse_excel.py`

**Interfaces:**
- Consumes: 无
- Produces: `_build_sheet` 输出新增 `header_candidates`（1-based 列表）；`_header_heuristic` 返回 `(选中的0-based行, 全部候选0-based行列表)`

- [x] **Step 1: 写失败测试**

在 `tests/test_parse_excel.py` 追加：
```python
def test_header_candidates_recorded(tmp_path):
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["标题行"])                        # 候选1: 非空≥2? 否（1个）
    ws.append(["年份", "运量"])                   # 候选1: 其后有数据
    ws.append(["华东", 120])                     # 数据
    ws.append(["华北", 90])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    sheet = r["sheets"][0]
    assert "header_candidates" in sheet
    assert sheet["header_row"] in sheet["header_candidates"]

def test_header_candidates_multi_row_data_integrity(tmp_path):
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["年份", "2026", "LNG接收站名称", "省"])   # 残留分组表头（行1）
    ws.append(["年份", "LNG接收站名称", "省", "LNG进口量（亿方）"])  # 真实表头（行2）
    ws.append(["2026", "站A", "河北省", 22.73])
    ws.append(["2026", "站B", "广东省", 56.98])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    sheet = r["sheets"][0]
    # 真实表头（行2，数据完整）应被选中，而非残留分组表头（行1）
    assert sheet["header_row"] == 2
    assert len(sheet["header_candidates"]) >= 2
```

- [x] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_parse_excel.py::test_header_candidates_recorded tests/test_parse_excel.py::test_header_candidates_multi_row_data_integrity -v`
Expected: FAIL（无 header_candidates 字段）

- [x] **Step 3: 实现**

`parse_excel.py`：
- `_header_heuristic(matrix)` 改为收集所有候选（非空≥2 且其下有非空数据）行，返回 `(selected_0based, candidates_0based_list)`；选择逻辑：多候选时按「候选行之后连续数据行的非空单元格总数」降序选最大者（数据完整性优先）；单候选直接选
- `_build_sheet` 接收候选列表，输出 `header_candidates = [c+1 for c in candidates]`（1-based）；`header_row = selected+1` 不变
- 保持 `_parse_xlsx`/`_parse_xls` 调用适配

- [x] **Step 4: 更新 validate_logical（可选读取）**

`validate_logical.py`：
- `corrected_total_rows` 保持基于 `表头确认.表头行号`
- 新增辅助：结构描述含 `header_candidates` 时，校验报告的「表头候选」信息可选展示（不新增硬校验，缺失不报错）

- [x] **Step 5: 运行确认通过**

Run: `python -m pytest tests/test_parse_excel.py tests/test_validate_logical.py -v`
Expected: PASS

- [x] **Step 6: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/parse_excel.py .opencode/skills/excel-smart-qa/scripts/validate_logical.py .opencode/skills/excel-smart-qa/tests/test_parse_excel.py
git commit -m "feat(skill): 表头启发式候选与数据完整性优先"
```

---

- [x] Task 5: 质量回归测试（tasks.md 5.1-5.3）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/tests/test_quality_regression.py`
- Modify: `.opencode/skills/excel-smart-qa/SKILL.md`（可选运行说明）

**Interfaces:**
- Consumes: 样例资产（v2 重新生成到 `data/knowledge-assets/` 后）；`validate_logical.corrected_total_rows`
- Produces: 无（测试文件）

- [x] **Step 1: 写测试**

创建 `tests/test_quality_regression.py`：
```python
# -*- coding: utf-8 -*-
"""质量回归：Chunk 命中率 + SQL 可达性。query 集合按样例数据集专属。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "data", "knowledge-assets", "LNG接收站-进口量-预测-年")

# (query, 应命中的关键词集合)
QUERIES = [
    ("中国LNG进口量预测", ["LNG", "进口量", "预测"]),
    ("接收站有哪些", ["接收站"]),
    ("各省进口对比", ["各省", "分省"]),
    ("液化天然气接收站分布", ["液化天然气", "接收站", "分布"]),
    ("唐山接收站", ["唐山"]),
    ("天然气供应", ["天然气", "供应"]),
    ("进口能力", ["进口能力", "进口量"]),
    ("区域分布", ["区域", "分布"]),
    ("广东省有哪些接收站", ["广东省", "接收站"]),
    ("深圳大鹏LNG", ["深圳大鹏"]),
    ("进口量单位是什么", ["单位", "亿方", "口径"]),
    ("江苏有几个接收站", ["江苏省", "接收站"]),
]

def _load_chunks():
    chunks = []
    root = os.path.join(ASSETS, "chunks")
    if not os.path.isdir(root):
        return []
    for d, _dirs, files in os.walk(root):
        for fn in files:
            if fn == "chunk.json":
                chunks.append(json.load(open(os.path.join(d, fn), encoding="utf-8")))
    return chunks

def test_chunk_hit_rate():
    chunks = _load_chunks()
    assert chunks, f"样例资产缺失: {ASSETS}"
    texts = [c["内容"] for c in chunks]
    hits = sum(1 for _q, kws in QUERIES if any(k in txt for c in texts for k in kws for txt in [c]))
    assert hits / len(QUERIES) >= 0.8, f"命中率 {hits}/{len(QUERIES)} < 80%"

def test_sql_reachability():
    schema_path = os.path.join(ASSETS, "database_schema.json")
    meta_path = os.path.join(ASSETS, "database_metadata.json")
    assert os.path.exists(schema_path) and os.path.exists(meta_path)
    schema = json.load(open(schema_path, encoding="utf-8"))
    meta = json.load(open(meta_path, encoding="utf-8"))
    table = schema["tables"][0]
    col_names = {c["字段名"] for c in table["columns"]}
    # 典型业务问题的必需字段
    cases = [
        (["import_volume"], "总量"),
        (["import_volume", "province"], "分省"),
        (["station_name"], "清单"),
        (["station_name", "import_volume"], "最大站"),
    ]
    for need, label in cases:
        missing = [n for n in need if n not in col_names]
        assert not missing, f"{label}: 缺字段 {missing}"
```

- [x] **Step 2: 运行确认失败（或跳过说明）**

Run: `python -m pytest tests/test_quality_regression.py -v`
说明：若样例资产尚未生成到新目录，先执行 Task 6 再回归本测试；本步骤先确认测试可收集（import 无误）。

- [x] **Step 3: SKILL.md 使用说明**

使用说明追加：「质量回归：`python -m pytest tests/test_quality_regression.py` 可对样例资产验证 Chunk 命中率与 SQL 可达性；新数据集需更新 QUERIES 集合。」

- [x] **Step 4: 提交**

```bash
git add .opencode/skills/excel-smart-qa/tests/test_quality_regression.py .opencode/skills/excel-smart-qa/SKILL.md
git commit -m "feat(skill): 质量回归测试（Chunk 命中率 + SQL 可达性）"
```

---

- [x] Task 6: 端到端验证与收尾（tasks.md 6.1-6.4）

**Files:**
- 运行：`data/knowledge-assets/LNG接收站-进口量-预测-年/`（重新生成）
- 运行：全量测试

**Interfaces:**
- Consumes: Task 1-5 全部产出

- [x] **Step 1: 重新生成样例资产**

用 v2 的 analysis1/analysis2（`work/LNG接收站-进口量-预测-年/`）跑流水线到新目录：
```bash
cd .opencode/skills/excel-smart-qa
python -m scripts.parse_excel --input "D:\3zhan\Downloads\LNG接收站-进口量-预测-年.xlsx" --outdir work --name "LNG接收站-进口量-预测-年"
python -m scripts.validate_logical --structure work/.../结构描述.json --analysis work/.../analysis1.json --round 1
python -m scripts.render_assets --structure ... --analysis1 ... --analysis2 ... --name "LNG接收站-进口量-预测-年"
python -m scripts.validate_assets --structure ... --analysis1 ... --analysis2 ... --chunks-dir data/knowledge-assets/.../chunks --out data/knowledge-assets/.../校验报告.md
```
（analysis1/analysis2 已存在则复用）

- [x] **Step 2: 验证资产输出位置**

断言 `data/knowledge-assets/LNG接收站-进口量-预测-年/` 含 6+N 资产；skill 目录无 `output/`

- [x] **Step 3: 运行全量测试**

Run: `python -m pytest .opencode/skills/excel-smart-qa/tests/ -q`
Expected: 全部通过（既有 81 + 新增，含质量回归）

- [x] **Step 4: 验证未归档修改生效**

确认表头修正（d8a824a）与 prompt 增强（017b5f5）在重新生成的资产中体现：database_schema.json 含约束、chunks 含实体名

- [x] **Step 5: 提交（如有资产/报告变更）**

```bash
git add data/ 2>/dev/null; git status --short
# data/knowledge-assets 被 gitignore 忽略则无需提交；仅提交代码/文档变更
```

---

## 验收标准（Definition of Done）

1. `python -m pytest .opencode/skills/excel-smart-qa/tests/ -q` 全部通过
2. 资产输出至 `data/knowledge-assets/<数据集名>/`，skill 目录无 `output/`
3. `database_schema.json` 的 create_sql 含 VARCHAR(n)/DECIMAL(p,s)/索引；缺约束回退默认 + 警告
4. 表头修正场景下处理报告行数 = 修正后有效行数
5. 结构描述含 `header_candidates`；多表头/残留行场景数据区域正确
6. 质量回归测试通过（命中率 ≥ 80%、SQL 缺字段 = 0）
7. 代码审查（review_mode standard）通过，无 CRITICAL 问题
8. build 退出：`comet guard excel-smart-qa-asset-quality build --apply` ALL PASSED → phase=verify

## 风险与对策

| 风险 | 对策 |
|---|---|
| schema 约束依赖 LLM 给长度/精度 | 回退默认 + 警告，不阻塞 |
| header_candidates 误判 | 选中逻辑保守（数据完整性优先）+ LLM 表头确认兜底 |
| 输出路径 BREAKING | SKILL.md 标注迁移说明 |
| 质量回归 query 主观 | 阈值保守（≥80%），样例固定保证可重复 |
