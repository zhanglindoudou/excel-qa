---
archived-with: 2026-08-06-excel-smart-qa-analysis2-workflow
status: final
---
﻿---
change: excel-smart-qa-analysis2-workflow
design-doc: docs/superpowers/specs/2026-08-06-excel-smart-qa-analysis2-workflow-design.md
base-ref: 702981cf658a0faf6dfa196db3ac513c42486e17
---

# Analysis2 子工作流（4 步）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 Analysis2 从单次整体 LLM 生成拆为 4 步子工作流（说明书·结构骨架→字段细节→schema→Chunk），每步小输出+校验+修正循环，合并为 analysis2.json 保持下游不变。

**Architecture:** 4 个子 prompt + 中间 part JSON + merge_analysis2 合并脚本；校验复用 validate_assets 既有函数；SKILL 会话内多步推进。

**Tech Stack:** Python 3.10 / jsonschema / pytest

## Global Constraints

- 产物语言：zh-CN（prompt/注释/报告中文）
- 合并产物 analysis2.json 结构必须与现有一致（四部分），下游 render/validate 零改动
- 每步子步骤 LLM 小输出（≤2K token），程序校验 + 修正循环 ≤3
- 依赖顺序：Step A → B → C → D，前序失败后续不执行
- 处理说明由合并脚本自动生成
- TDD：每任务先失败测试 → 实现 → 通过 → 提交
- 全量回归：`python -m pytest .opencode/skills/excel-smart-qa/tests/ -q` 全绿（含既有 100）

---

- [x] Task 1: 子 prompt 拆分（tasks.md 1.1-1.4）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/prompts/分析2.结构骨架.prompt.md`
- Create: `.opencode/skills/excel-smart-qa/prompts/分析2.字段细节.prompt.md`
- Create: `.opencode/skills/excel-smart-qa/prompts/分析2.schema.prompt.md`
- Create: `.opencode/skills/excel-smart-qa/prompts/分析2.chunk.prompt.md`

**Interfaces:**
- Consumes: 无（独立 prompt 文件）
- Produces: 4 个子 prompt，供 SKILL 编排（Task 3）引用

- [x] **Step 1: 写失败测试**

新增 `tests/test_prompts.py`：
```python
# -*- coding: utf-8 -*-
"""子 prompt 文件存在性与关键结构测试。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PROMPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")

SUB_PROMPTS = [
    "分析2.结构骨架.prompt.md",
    "分析2.字段细节.prompt.md",
    "分析2.schema.prompt.md",
    "分析2.chunk.prompt.md",
]

def test_sub_prompts_exist():
    for f in SUB_PROMPTS:
        assert os.path.exists(os.path.join(PROMPTS, f)), f"缺失子 prompt: {f}"

def test_sub_prompts_nonempty():
    for f in SUB_PROMPTS:
        content = open(os.path.join(PROMPTS, f), encoding="utf-8").read()
        assert len(content) > 200, f"{f} 内容过短"

def test_structure_prompt_covers_six_sections():
    c = open(os.path.join(PROMPTS, "分析2.结构骨架.prompt.md"), encoding="utf-8").read()
    for k in ["整体说明", "表清单与粒度", "表关系", "字段分类", "统计口径", "特殊数据处理"]:
        assert k in c, f"结构骨架 prompt 缺章节: {k}"

def test_fields_prompt_covers_five_sections():
    c = open(os.path.join(PROMPTS, "分析2.字段细节.prompt.md"), encoding="utf-8").read()
    for k in ["字段说明与用户说法映射", "指标计算规则", "时间字段", "业务词映射", "SQL生成规则"]:
        assert k in c, f"字段细节 prompt 缺章节: {k}"

def test_prompts_require_write_file():
    for f in SUB_PROMPTS:
        c = open(os.path.join(PROMPTS, f), encoding="utf-8").read()
        assert "写入文件" in c or "写文件" in c, f"{f} 未要求写文件"
```

- [x] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_prompts.py -v`
Expected: FAIL（4 个 prompt 文件不存在）

- [x] **Step 3: 创建 4 个子 prompt**

每个 prompt 结构：角色/任务/输入（SKILL 注入）/输出 JSON 结构（对应 part）/输出要求（写入 `work/<数据集名>/analysis2-*-part.json`）/硬性约束/常见错误修正指引。参照现有 `分析2.prompt.md` 的风格，但只输出本步骤的 part 结构（见 Design Doc 3.1-3.4）。

- [x] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_prompts.py -v`
Expected: PASS（5 用例）

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/prompts/ .opencode/skills/excel-smart-qa/tests/test_prompts.py
git commit -m "feat(skill): 分析2 四步子 prompt"
```

---

- [x] Task 2: 合并脚本与子步骤校验（tasks.md 2.1-2.3）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/merge_analysis2.py`
- Create: `.opencode/skills/excel-smart-qa/scripts/validate_analysis2_parts.py`
- Create: `.opencode/skills/excel-smart-qa/tests/test_merge_analysis2.py`
- Create: `.opencode/skills/excel-smart-qa/tests/test_validate_analysis2_parts.py`

**Interfaces:**
- Consumes: `validate_assets._validate_column_constraints`、`_validate_chunk_purity`（复用）；`common.load_json/save_json`
- Produces: `merge_analysis2.merge(structure_part, fields_part, schema_part, chunks_part, dataset_name) -> dict`；`validate_analysis2_parts.validate_part(part_name, data, structure, analysis1) -> errors`

- [x] **Step 1: 写失败测试**（merge）

`tests/test_merge_analysis2.py`：
```python
# -*- coding: utf-8 -*-
"""merge_analysis2 合并测试。"""
import json
import os
import sys

import jsonschema
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import merge_analysis2

TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

def _parts():
    return {
        "structure": {
            "整体说明": "测试", "表清单与粒度": [{"表名": "t", "表说明": "x", "粒度": "行"}],
            "表关系": [], "字段分类": [], "统计口径": [], "特殊数据处理": [],
        },
        "fields": {
            "字段说明与用户说法映射": [{"表名": "t", "字段名": "a", "字段说明": "x", "用户说法": ["甲", "乙", "丙"], "单位": None}],
            "指标计算规则": [], "时间字段": [], "业务词映射": [], "SQL生成规则": [],
        },
        "schema": {
            "tables": [{"表名": "t", "表说明": "x",
                        "columns": [{"字段名": "a", "字段类型": "VARCHAR", "是否可空": True, "主键": False,
                                     "默认值": None, "说明": "x", "源列": "a", "长度": 50}], "表关系": []}],
            "清洗规则": [],
        },
        "chunks": {"检索Chunk": [{"topic": "t1", "标题": "h", "内容": "业务描述", "用途说明": "u"}]},
    }

def test_merge_structure_complete():
    p = _parts()
    out = merge_analysis2.merge(p["structure"], p["fields"], p["schema"], p["chunks"], "数据集")
    # 说明书 11 章节完整
    spec = out["数据库说明书"]
    for k in ["整体说明", "表清单与粒度", "表关系", "字段分类", "统计口径", "特殊数据处理",
              "字段说明与用户说法映射", "指标计算规则", "时间字段", "业务词映射", "SQL生成规则"]:
        assert k in spec, f"说明书缺章节: {k}"
    assert out["检索Chunk"] == p["chunks"]["检索Chunk"]
    assert out["数据库schema与入库材料"] == p["schema"]
    assert isinstance(out["处理说明"], str) and len(out["处理说明"]) > 0

def test_merge_passes_jsonschema():
    p = _parts()
    out = merge_analysis2.merge(p["structure"], p["fields"], p["schema"], p["chunks"], "数据集")
    schema = json.load(open(os.path.join(TEMPLATES, "schema_analysis2.json"), encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(out)

def test_merge_missing_part_raises():
    p = _parts()
    with pytest.raises(ValueError, match="结构骨架"):
        merge_analysis2.merge({}, p["fields"], p["schema"], p["chunks"], "数据集")
```

- [x] **Step 2: 写失败测试**（子步骤校验）

`tests/test_validate_analysis2_parts.py`：
```python
# -*- coding: utf-8 -*-
"""子步骤校验测试。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import validate_analysis2_parts


def _structure():
    return {
        "file": {"name": "t.xlsx"},
        "sheets": [{"name": "主表", "columns": [{"name": "a", "col_idx": 0}],
                    "fields": {"a": {"type": "text", "samples": ["x"], "null_rate": 0.0,
                                     "unique_count": 1, "min": None, "max": None}}}],
        "total_rows": 1,
    }


def _analysis1():
    return {"候选逻辑模型": [{"表名": "t", "字段": [{"字段名": "a", "来源列": "a"}]}]}


def test_structure_part_missing_section():
    data = {"整体说明": "x", "表清单与粒度": [], "表关系": [], "字段分类": [], "统计口径": []}
    errs = validate_analysis2_parts.validate_part("structure", data, _structure(), _analysis1())
    assert any("特殊数据处理" in e["message"] for e in errs)


def test_fields_part_unknown_field():
    data = {"字段说明与用户说法映射": [{"表名": "t", "字段名": "ghost", "字段说明": "x",
                                      "用户说法": ["a", "b", "c"], "单位": None}],
            "指标计算规则": [], "时间字段": [], "业务词映射": [], "SQL生成规则": []}
    errs = validate_analysis2_parts.validate_part("fields", data, _structure(), _analysis1())
    assert any("ghost" in e["message"] for e in errs)


def test_valid_parts_pass():
    st = _structure()
    a1 = _analysis1()
    for name, data in [
        ("structure", {"整体说明": "x", "表清单与粒度": [{"表名": "t", "表说明": "x", "粒度": "行"}],
                       "表关系": [], "字段分类": [], "统计口径": [], "特殊数据处理": []}),
        ("fields", {"字段说明与用户说法映射": [{"表名": "t", "字段名": "a", "字段说明": "x",
                                            "用户说法": ["甲", "乙", "丙"], "单位": None}],
                    "指标计算规则": [], "时间字段": [], "业务词映射": [], "SQL生成规则": []}),
        ("schema", {"tables": [{"表名": "t", "表说明": "x",
                                "columns": [{"字段名": "a", "字段类型": "VARCHAR", "是否可空": True,
                                             "主键": False, "默认值": None, "说明": "x", "源列": "a"}],
                                "表关系": []}], "清洗规则": []}),
        ("chunks", {"检索Chunk": [{"topic": "t", "标题": "h", "内容": "业务描述", "用途说明": "u"}]}),
    ]:
        errs = validate_analysis2_parts.validate_part(name, data, st, a1)
        assert not any(e["severity"] == "error" for e in errs), f"{name}: {errs}"
```

- [x] **Step 3: 运行确认失败**

Run: `python -m pytest tests/test_merge_analysis2.py tests/test_validate_analysis2_parts.py -v`
Expected: FAIL（模块不存在）

- [x] **Step 4: 实现**

`scripts/merge_analysis2.py`：
```python
# -*- coding: utf-8 -*-
"""将 4 个子步骤产物合并为 analysis2.json（结构一致）。"""

import json
import os
import sys
from datetime import datetime

from scripts import common

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

REQUIRED_STRUCTURE = ["整体说明", "表清单与粒度", "表关系", "字段分类", "统计口径", "特殊数据处理"]
REQUIRED_FIELDS = ["字段说明与用户说法映射", "指标计算规则", "时间字段", "业务词映射", "SQL生成规则"]


def _require_keys(data, keys, name):
    missing = [k for k in keys if k not in data]
    if missing:
        raise ValueError(f"{name} part 缺少章节: {missing}")


def merge(structure_part, fields_part, schema_part, chunks_part, dataset_name):
    """拼装 analysis2.json，处理说明自动生成。"""
    _require_keys(structure_part, REQUIRED_STRUCTURE, "结构骨架")
    _require_keys(fields_part, REQUIRED_FIELDS, "字段细节")
    analysis2 = {
        "数据库说明书": {**structure_part, **fields_part},
        "检索Chunk": chunks_part.get("检索Chunk", []),
        "数据库schema与入库材料": schema_part,
        "处理说明": f"四步子工作流合并生成于 {datetime.now().isoformat(timespec='seconds')}（{dataset_name}）",
    }
    # jsonschema 自检
    schema_path = os.path.join(TEMPLATE_DIR, "schema_analysis2.json")
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
    import jsonschema
    jsonschema.Draft202012Validator(schema).validate(analysis2)
    return analysis2


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="合并分析2 子步骤产物")
    ap.add_argument("--structure", required=True)
    ap.add_argument("--fields", required=True)
    ap.add_argument("--schema", required=True)
    ap.add_argument("--chunks", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", required=True, help="analysis2.json 输出路径")
    args = ap.parse_args(argv)
    out = merge(
        common.load_json(args.structure),
        common.load_json(args.fields),
        common.load_json(args.schema),
        common.load_json(args.chunks),
        args.name,
    )
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    common.save_json(out, args.out)
    print(f"analysis2 已合并: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

`scripts/validate_analysis2_parts.py`（子步骤校验，复用 validate_assets 语义）：
```python
# -*- coding: utf-8 -*-
"""分析2 子步骤校验（各 part 门禁）。"""

import sys

from scripts.validate_assets import _validate_column_constraints, _validate_chunk_purity


def _error(code, message):
    return {"severity": "error", "code": code, "message": message, "path": None}


def validate_part(part_name, data, structure, analysis1):
    """校验单个子步骤产物，返回 error 列表。"""
    errors = []
    if part_name == "structure":
        for k in ["整体说明", "表清单与粒度", "表关系", "字段分类", "统计口径", "特殊数据处理"]:
            if k not in data:
                errors.append(_error("MISSING_SECTION", f"结构骨架缺章节: {k}"))
    elif part_name == "fields":
        for k in ["字段说明与用户说法映射", "指标计算规则", "时间字段", "业务词映射", "SQL生成规则"]:
            if k not in data:
                errors.append(_error("MISSING_SECTION", f"字段细节缺章节: {k}"))
        # 字段存在性
        model_fields = {f["字段名"] for t in analysis1.get("候选逻辑模型", []) for f in t.get("字段", [])}
        for f in data.get("字段说明与用户说法映射", []):
            if f.get("字段名") and f["字段名"] not in model_fields:
                errors.append(_error("UNKNOWN_FIELD", f"字段不存在: {f['字段名']}"))
            if len(f.get("用户说法", [])) < 3:
                errors.append(_error("FEW_ALIASES", f"用户说法不足 3 个: {f.get('字段名')}"))
    elif part_name == "schema":
        _validate_column_constraints({"数据库schema与入库材料": data}, errors)
        # 源列存在
        cols = {c["name"] for s in structure["sheets"] for c in s["columns"]}
        for t in data.get("tables", []):
            for c in t.get("columns", []):
                if c.get("源列") and c["源列"] not in cols:
                    errors.append(_error("UNKNOWN_SOURCE", f"源列不存在: {c['源列']}"))
    elif part_name == "chunks":
        _validate_chunk_purity({"检索Chunk": data.get("检索Chunk", [])}, errors)
        for c in data.get("检索Chunk", []):
            if not c.get("topic"):
                errors.append(_error("EMPTY_TOPIC", "Chunk topic 为空"))
    return errors
```
（validate_assets 的 `_validate_column_constraints`/`_validate_chunk_purity` 接收 analysis2 结构，此处以包装 dict 传入）

- [x] **Step 5: 运行确认通过**

Run: `python -m pytest tests/test_merge_analysis2.py tests/test_validate_analysis2_parts.py -v`
Expected: PASS（6 用例）

- [x] **Step 6: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/merge_analysis2.py .opencode/skills/excel-smart-qa/scripts/validate_analysis2_parts.py .opencode/skills/excel-smart-qa/tests/test_merge_analysis2.py .opencode/skills/excel-smart-qa/tests/test_validate_analysis2_parts.py
git commit -m "feat(skill): 分析2 合并脚本与子步骤校验"
```

---

- [x] Task 3: SKILL 编排与端到端（tasks.md 3.1-3.4）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/SKILL.md`
- Modify: `.opencode/skills/excel-smart-qa/tests/test_e2e.py`（如有断言引用旧阶段四描述）

**Interfaces:**
- Consumes: Task 1（4 子 prompt）、Task 2（merge/validate parts）

- [x] **Step 1: 更新 SKILL.md 阶段四**

将阶段四改为 4 步推进（Step A-D：加载对应子 prompt → 会话模型写 part → `validate_analysis2_parts.py` 校验 → 有 error 注入修正 → ≤3 轮 → 全部通过后 `merge_analysis2.py` 合并为 analysis2.json），更新命令与说明。

- [x] **Step 2: LNG 样例分步跑通**

```bash
cd .opencode/skills/excel-smart-qa
# 会话模型按 4 个子 prompt 生成 4 个 part（复用既有结构描述+analysis1）
# 每步: python -m scripts.validate_analysis2_parts --part <name> --data work/.../analysis2-<name>-part.json --structure ... --analysis1 ...
# 合并: python -m scripts.merge_analysis2 --structure ... --fields ... --schema ... --chunks ... --name LNG接收站-进口量-预测-年 --out work/.../analysis2.json
# 渲染: python -m scripts.render_assets --structure ... --analysis1 ... --analysis2 work/.../analysis2.json --name ...
# 一致性: python -m scripts.validate_assets ...
```
（会话模型作为 LLM 执行者按子 prompt 生成各 part；验证 4 步 → 合并 → 渲染 → 一致性全链路）

- [x] **Step 3: 全量测试**

Run: `python -m pytest .opencode/skills/excel-smart-qa/tests/ -q`
Expected: 全部通过（100 + 新增）

- [x] **Step 4: 代码审查（review_mode standard 最终轻量审查）**

主会话内联审查（子代理不可用经确认），覆盖 diff 正确性/兼容性/边界。

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/SKILL.md; git status --short
# work/ 被 gitignore，仅提交代码/文档
```

---

## 验收标准（Definition of Done）

1. `python -m pytest .opencode/skills/excel-smart-qa/tests/ -q` 全部通过
2. 4 个子 prompt 存在且覆盖对应章节（结构骨架 6/字段细节 5/schema/Chunk）
3. merge_analysis2 合并结构一致（11 章节完整），jsonschema 通过，处理说明自动生成
4. 子步骤校验门禁生效（缺章节/未知字段/约束非法拦截），依赖顺序（Step A 失败后续不执行）
5. LNG 样例 4 步分步跑通，下游 render/validate 无回归
6. 代码审查通过，无 CRITICAL
7. build 退出：`comet guard excel-smart-qa-analysis2-workflow build --apply` ALL PASSED → phase=verify

## 风险与对策

| 风险 | 对策 |
|---|---|
| 子步骤间一致性（B 字段 vs C schema） | 依赖顺序 + 各自校验 + 最终 validate_assets 兜底 |
| Step D Chunk 数多仍大 | Chunk 分批为开放扩展点，模型实测超限再启用 |
| 合并结构漂移 | jsonschema 自检 + 既有下游测试兜底 |
| 处理说明自动生成简略 | 记录子步骤状态与时间，满足 schema（string）即可 |
