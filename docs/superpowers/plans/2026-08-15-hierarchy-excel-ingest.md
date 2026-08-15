# 层级序号 Excel 解析入库实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让入库管线支持「序号列编码层级」的报表式 Excel：解析层程序化识别层级（任意深度/格式变体/空序号叶子行），建模为层级表 + 明细表两张表入库。

**Architecture:** 新增确定性纯函数模块 `scripts/hierarchy.py`（模式识别、级别推断、路径构建、表结构草案、合计校验），parse_excel 接线输出 `hierarchy` 段到结构描述.json（单一事实源）；分析2 schema 步骤注入程序草案、LLM 只注释；load_to_db 按层级分流装载两表；render_assets 渲染说明书层级章节；问答 SQL prompt 注入路径列用法。非层级表全程零影响（hierarchy 缺失即回退）。

**Tech Stack:** Python 3.10（skill 包）、openpyxl、pytest（skill 测试套件）、FastAPI backend（仅 Task 3 注入改动）。

## Global Constraints

- 测试命令：`cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/ -v`（本机用 `docker/backend/.venv/bin/python`）
- 结构描述.json 增量加 `hierarchy` 键，**非层级表不输出该键**（向后兼容，所有既有断言不破）
- 行归属判定只看序号格式，与其他列是否有值无关
- 序号列原始值保留在明细表中，不丢弃
- 表名/列名/类型在程序草案中固定，LLM 只允许填 `说明`/`索引`/`表说明`/`清洗规则`/`表关系`
- 路径分隔符 `/`；名称缺失时以序号值占位
- 提交规范：`feat:`/`fix:`/`docs:` + 中文说明

---

### Task 1: hierarchy.py 核心纯函数（模式识别 / 级别推断 / 路径 / 草案 / 合计校验）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/hierarchy.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_hierarchy.py`

**Interfaces:**
- Consumes: 无（纯函数模块，不依赖 parse_excel 其他模块；仅 `_TYPE_MAP` 由 `_infer_type` 结果字符串映射）
- Produces（后续任务依赖的签名）:
  - `pattern_of(value) -> tuple[str, int]` — 模式族名 + 点分式段数（非点分式为 0）；空值返回 `("EMPTY", 0)`；无法识别返回 `("OTHER", 0)`
  - `detect_hierarchy(sheet: dict, matrix: list[list]) -> dict | None` — sheet 为 `_build_sheet` 产物（含 `columns`/`fields`/`header_row`），matrix 为 values_only 原始矩阵；返回 hierarchy 段或 None。**这是 parse_excel 接线的唯一入口**
  - `draft_errors(structure: dict, tables: list[dict]) -> list[dict]` — 校验分析2 schema part 的表集合是否与程序草案一致，返回错误列表（Task 3 使用）
  - hierarchy 段结构（Task 2 写入结构描述.json）：
    ```json
    {
      "seq_col": "序号",
      "name_col": "项目名称",
      "level_specs": [{"level": 1, "pattern": "chinese", "example": "一"}],
      "rows": [{"row": 2, "level": 1, "name": "建设库", "path": "建设库", "parent_path": null, "is_detail": false}],
      "draft": {"groups_table": "..._groups", "detail_table": "...", "groups_columns": [...], "detail_columns": [...]},
      "sum_check": {"2": {"长度 （公里）": "total"}}
    }
    ```
  - rows 中 row 为 1-based Excel 行号；is_detail=true 为叶子行（明细）；draft 的 columns 元素形如 `{"字段名", "字段类型", "源列", "派生", "说明"}`（派生 ∈ `id|level|parent|path|None`，源列为 null 时派生非 None）

- [ ] **Step 1: 写失败测试 — pattern_of 模式分类**

```python
# tests/test_hierarchy.py
# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.hierarchy import pattern_of

def test_pattern_chinese():
    assert pattern_of("一") == ("CHINESE", 0)
    assert pattern_of("十") == ("CHINESE", 0)

def test_pattern_paren():
    assert pattern_of("（一）") == ("PAREN", 0)
    assert pattern_of("(二)") == ("PAREN", 0)

def test_pattern_plain():
    assert pattern_of("1") == ("PLAIN", 0)
    assert pattern_of("26") == ("PLAIN", 0)

def test_pattern_dot():
    assert pattern_of("1.1") == ("DOT", 2)
    assert pattern_of("1.1.1") == ("DOT", 3)

def test_pattern_empty_other():
    assert pattern_of(None) == ("EMPTY", 0)
    assert pattern_of("") == ("EMPTY", 0)
    assert pattern_of("合计") == ("OTHER", 0)
    assert pattern_of("A") == ("LETTER", 0)
    assert pattern_of("①") == ("CIRCLED", 0)
```

- [ ] **Step 2: 运行确认失败**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_hierarchy.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'scripts.hierarchy'`

- [ ] **Step 3: 实现 pattern_of**

```python
# scripts/hierarchy.py
# -*- coding: utf-8 -*-
"""层级序号识别：确定性纯函数模块（spec: 2026-08-15-hierarchy-excel-ingest-design.md）。

仅做客观结构识别，不推断业务含义。模式→级别映射从行序推断（不硬编码），
空序号+有数据的行视为最近层级行的子行（叶子）。非层级表调用方不输出 hierarchy 键。
"""
import re

CHINESE = re.compile(r"^[一二三四五六七八九十百]+$")
PAREN = re.compile(r"^[（(][一二三四五六七八九十百]+[）)]$")
PLAIN = re.compile(r"^\d+$")
DOT = re.compile(r"^\d+(\.\d+)+$")
CIRCLED = re.compile(r"^[①②③④⑤⑥⑦⑧⑨⑩]+$")
LETTER = re.compile(r"^[A-Za-z]$")
SUMMARY_WORDS = ("合计", "总计", "小计", "Grand Total")


def pattern_of(value):
    """返回 (模式族名, 点分式段数)。空→EMPTY，无法识别→OTHER。"""
    if value is None or str(value).strip() == "":
        return "EMPTY", 0
    s = str(value).strip()
    if CHINESE.match(s):
        return "CHINESE", 0
    if PAREN.match(s):
        return "PAREN", 0
    if PLAIN.match(s):
        return "PLAIN", 0
    if DOT.match(s):
        return "DOT", s.count(".") + 1
    if CIRCLED.match(s):
        return "CIRCLED", 0
    if LETTER.match(s):
        return "LETTER", 0
    return "OTHER", 0
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_hierarchy.py -v`
Expected: PASS（7 tests）

- [ ] **Step 5: 写失败测试 — 级别推断与路径（含空序号叶子、级别跳变、重名组）**

```python
# 追加到 tests/test_hierarchy.py
from scripts.hierarchy import classify_rows

def _sheet(name_col_idx=1, seq_col_idx=0):
    return {"name": "S", "header_row": 1, "columns": [
        {"name": "序号", "col_idx": 0}, {"name": name_col_idx and "项目名称", "col_idx": 1}]}

def test_classify_three_levels():
    # 一 → （一） → 1 三级，重名二级组（支线管道出现两次）
    rows = [["一", "建设库"], ["（一）", "支线管道"], ["1", "中俄东线南段"],
            ["（二）", "互联互通"], ["1", "鄂安沧管道"], ["二", "前期库"],
            ["（一）", "支线管道"], ["1", "广东省管网"]]
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 2, 3, 2, 3, 1, 2, 3]
    assert out[0]["path"] == "建设库" and out[0]["parent_path"] is None
    assert out[1]["path"] == "建设库/支线管道"
    assert out[2]["path"] == "建设库/支线管道" and out[2]["is_detail"] is True
    assert out[4]["path"] == "建设库/互联互通"     # 序号 1 重新计数，父级正确
    assert out[6]["path"] == "前期库/支线管道"     # 重名组由完整路径区分
    assert out[7]["path"] == "前期库/支线管道"

def test_classify_empty_seq_leaf():
    # 参考文件 2 形态：序号在上级行，叶子行序号为空
    rows = [["1", "北京"], [None, "燕山石化"], ["2", "天津"],
            [None, "天津石化*"], [None, "大港石化*"], ["22", "重庆"]]
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 2, 1, 2, 2, 1]
    assert out[1]["parent_path"] == "北京" and out[1]["is_detail"] is True
    assert out[4]["parent_path"] == "天津"
    assert out[5]["is_detail"] is False and out[5]["path"] == "重庆"  # 无子行的上级行

def test_classify_level_jump():
    rows = [["一", "A"], ["1", "A1"], ["1.1", "A1.1"]]   # 一 → 1 → 1.1 三级
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 2, 3]

def test_classify_dot_only():
    rows = [["1.1", "A"], ["1.2", "B"], ["2.1", "C"]]    # 只有点分式：平级
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 1, 1]

def test_classify_blank_and_summary_rows():
    rows = [["一", "建设库"], [None, None], ["合计", "总计"],
            ["1", "中俄东线南段"]]
    out = classify_rows(rows, 0, 1)
    # 空白行与合计行不进入层级树（剔除），明细行正常
    assert len(out) == 2 and out[0]["name"] == "建设库" and out[1]["name"] == "中俄东线南段"
```

- [ ] **Step 6: 运行确认失败**

Run: `python3 -m pytest tests/test_hierarchy.py -v`
Expected: FAIL — `ImportError: cannot import name 'classify_rows'`

- [ ] **Step 7: 实现 classify_rows（级别推断 + 栈式父级 + 空序号叶子 + 剔除规则）**

```python
# 追加到 scripts/hierarchy.py

def _is_summary_row(row):
    return any(
        isinstance(v, str) and (v.strip() in ("—", "-") or any(k in v for k in SUMMARY_WORDS))
        for v in row if v is not None
    )


def _empty(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def classify_rows(rows, seq_col_idx, name_col_idx):
    """行序推断级别并构建路径。返回 rows 列表（见模块 docstring）。

    规则（spec §5.1.3/5.1.4/5.1.5）：
    - 空白行 / 含合计/总计/小计的行 → 剔除，不进入层级树
    - 序号匹配模式的非空行 → 层级行（模式首次出现 → 栈内最大级别+1；
      点分式 → 最近祖先级别 + 段数 - 1；无祖先 → 段数）
    - 序号为空但有数据的行 → 最近层级行的子行（级别 = 父级级别 + 1，叶子）
    - 序号无模式但非空（OTHER）→ 明细行，并入最近父级（附 kind=other 标记）
    - 父级 = 最近更高级别行；级别倒退时弹栈
    """
    level_of = {}       # pattern -> level
    stack = []          # (row_idx, level, path)
    out = []
    for i, row in enumerate(rows):
        seq = row[seq_col_idx] if seq_col_idx < len(row) else None
        name = row[name_col_idx] if name_col_idx < len(row) else None
        if _empty(seq) and _empty(name):
            continue                        # 空白行
        if _is_summary_row(row):
            continue                        # 合计/总计/小计行剔除
        pat, depth = pattern_of(seq)
        if pat == "OTHER":
            lvl = stack[-1][1] + 1 if stack else 1
            out.append({"row": i + 1, "level": lvl, "name": _name_of(name, seq),
                        "path": _path_of(stack, lvl, _name_of(name, seq)),
                        "parent_path": stack[-1][2] if stack else None,
                        "is_detail": True, "kind": "other"})
            continue
        if pat == "EMPTY":
            lvl = stack[-1][1] + 1 if stack else 1     # 空序号叶子（§5.1.4）
            nm = _name_of(name, seq)
            out.append({"row": i + 1, "level": lvl, "name": nm,
                        "path": _path_of(stack, lvl, nm),
                        "parent_path": stack[-1][2] if stack else None,
                        "is_detail": True})
            continue
        if pat not in level_of:
            if pat == "DOT":
                # 点分式：最近祖先级别 + 段数 - 1；无祖先时 = 段数 - 1（相对级别，顶层为 1）
                lvl = (stack[-1][1] if stack else 0) + depth - 1
            else:
                lvl = stack[-1][1] + 1 if stack else 1
            level_of[pat] = lvl
        lvl = level_of[pat]
        while stack and stack[-1][1] >= lvl:
            stack.pop()
        nm = _name_of(name, seq)
        path = stack[-1][2] + "/" + nm if stack else nm
        parent_path = stack[-1][2] if stack else None
        stack.append((i, lvl, path))
        out.append({"row": i + 1, "level": lvl, "name": nm, "path": path,
                    "parent_path": parent_path, "is_detail": False})
    return out


def _name_of(name, seq):
    """名称缺失时以序号值占位（spec §5.1.6）。"""
    if name is None or (isinstance(name, str) and name.strip() == ""):
        return str(seq).strip() if seq is not None else ""
    return str(name).strip()


def _path_of(stack, lvl, nm):
    if not stack or stack[-1][1] >= lvl:
        return nm
    return stack[-1][2] + "/" + nm
```

- [ ] **Step 8: 运行确认通过**

Run: `python3 -m pytest tests/test_hierarchy.py -v`
Expected: PASS（全部测试）

- [ ] **Step 9: 写失败测试 — 序号列识别与验证闸门（detect_hierarchy 前置逻辑）**

```python
# 追加到 tests/test_hierarchy.py
from scripts.hierarchy import find_seq_col

def test_find_seq_col_by_name():
    cols = [{"name": "项目名称"}, {"name": "序号"}, {"name": "长度 （公里）"}]
    assert find_seq_col(cols, [["一"]]) == 1

def test_find_seq_col_fallback_score():
    # 无候选列名 → 按模式占比评分取列（序号在 idx0）
    cols = [{"name": "项目名称"}, {"name": "组"}]
    matrix = [["一", "x"], ["1", "y"], ["（一）", "z"]]
    assert find_seq_col(cols, matrix) == 0

def test_find_seq_col_rejects_flat_serial():
    # 平级流水号 1..100：单一模式、无嵌套 → 验证失败返回 None（防误判闸门）
    cols = [{"name": "序号"}]
    matrix = [[str(i), f"n{i}"] for i in range(1, 101)]
    assert find_seq_col(cols, matrix) is None

def test_find_seq_col_accepts_empty_seq_leaf():
    # 参考文件 2：序号 1..31 + 空序号叶子行 → 验证通过
    cols = [{"name": "序号"}]
    matrix = [[str(i), f"g{i}"] for i in range(1, 11)]
    matrix.extend([[None, f"leaf{i}"] for i in range(20)])
    assert find_seq_col(cols, matrix) == 0
```

- [ ] **Step 10: 运行确认失败**

Run: `python3 -m pytest tests/test_hierarchy.py -v`
Expected: FAIL — `ImportError: cannot import name 'find_seq_col'`

- [ ] **Step 11: 实现 find_seq_col（列名候选 + 层级形态验证 + 特征评分）**

```python
# 追加到 scripts/hierarchy.py

_SEQ_COL_CANDIDATES = ("序号", "序", "编号", "no.", "no", "#")


def find_seq_col(columns, matrix):
    """序号列识别（spec §5.1.1）：列名候选匹配 → 层级形态验证 → 无命中时特征评分。

    返回列索引；不是层级列返回 None。
    验证：模式族占比 ≥ 80%（非空值）且存在真实父子关系
    （有子行的行：空序号叶子行存在，或存在多级别）。
    """
    def _nonempty_vals(col_idx):
        return [r[col_idx] for r in matrix
                if col_idx < len(r) and not _empty(r[col_idx])]

    def _validate(col_idx):
        vals = _nonempty_vals(col_idx)
        if not vals:
            return False
        pats = [pattern_of(v)[0] for v in vals]
        known = sum(1 for p in pats if p != "OTHER")
        if known / len(pats) < 0.8:
            return False
        # 真实父子关系：空序号+有数据行（任意其他列非空）或多级别
        has_empty_leaf = any(
            _empty(r[col_idx]) and any(not _empty(r[j]) for j in range(len(r)) if j != col_idx)
            for r in matrix
        )
        levels = set()
        for r in matrix:
            p, _ = pattern_of(r[col_idx] if col_idx < len(r) else None)
            if p != "EMPTY" and p != "OTHER":
                levels.add(p)
        return has_empty_leaf or len(levels) >= 2

    # 1. 列名候选
    for idx, c in enumerate(columns):
        nm = str(c["name"]).strip().lower()
        if any(cand in nm for cand in _SEQ_COL_CANDIDATES):
            if _validate(idx):
                return idx
            return None
    # 2. 特征评分：模式族占比最高且 ≥80% 的列
    best = None
    best_ratio = 0.8
    for idx, c in enumerate(columns):
        vals = _nonempty_vals(idx)
        if not vals:
            continue
        pats = [pattern_of(v)[0] for v in vals]
        ratio = sum(1 for p in pats if p != "OTHER") / len(pats)
        if ratio >= best_ratio and _validate(idx):
            best, best_ratio = idx, ratio
    return best
```

- [ ] **Step 12: 运行确认通过**

Run: `python3 -m pytest tests/test_hierarchy.py -v`
Expected: PASS

- [ ] **Step 13: 写失败测试 — 表结构草案与合计校验**

```python
# 追加到 tests/test_hierarchy.py
from scripts.hierarchy import build_draft, sum_check

def test_build_draft_two_tables():
    sheet = {"name": "12_支线管道建设库", "columns": [
        {"name": "序号", "col_idx": 0}, {"name": "项目名称", "col_idx": 1},
        {"name": "长度 （公里）", "col_idx": 2}],
        "fields": {"序号": {"type": "mixed"}, "项目名称": {"type": "text"},
                   "长度 （公里）": {"type": "number"}}}
    rows = [{"row": 2, "level": 1, "name": "建设库", "path": "建设库",
             "parent_path": None, "is_detail": False},
            {"row": 4, "level": 3, "name": "中俄东线南段", "path": "建设库/支线管道",
             "parent_path": "建设库/支线管道", "is_detail": True}]
    draft = build_draft(sheet, rows, 0)
    assert draft["groups_table"] == "12_支线管道建设库_groups"
    assert draft["detail_table"] == "12_支线管道建设库"
    g_names = [c["字段名"] for c in draft["groups_columns"]]
    assert "id" in g_names and "路径" in g_names and "层级级别" in g_names
    d_names = [c["字段名"] for c in draft["detail_columns"]]
    assert "路径" in d_names and "长度 （公里）" in d_names
    # 派生列标记
    by_name = {c["字段名"]: c for c in draft["detail_columns"]}
    assert by_name["路径"]["派生"] == "path" and by_name["路径"]["源列"] is None
    assert by_name["长度 （公里）"]["派生"] is None and by_name["长度 （公里）"]["源列"] == "长度 （公里）"

def test_sum_check_total_vs_attribute():
    # 建设库行长度=1000 = 全部叶子后代之和（600+400）→ total；
    # 前期库行 1000 ≠ 叶子之和 500 → attribute；支线管道行无值 → 不参与
    matrix = [[None, "建设库", "1000"], [None, "支线管道", None],
              [None, "中俄东线南段", "600"], [None, "鄂安沧管道", "400"],
              [None, "前期库", "1000"], [None, "深圳LNG外输管道", "500"]]
    rows = [{"row": 2, "level": 1, "is_detail": False, "path": "建设库", "parent_path": None},
            {"row": 3, "level": 2, "is_detail": False, "path": "建设库/支线管道", "parent_path": "建设库"},
            {"row": 4, "level": 3, "is_detail": True, "path": "建设库/支线管道", "parent_path": "建设库/支线管道"},
            {"row": 5, "level": 3, "is_detail": True, "path": "建设库/支线管道", "parent_path": "建设库/支线管道"},
            {"row": 6, "level": 1, "is_detail": False, "path": "前期库", "parent_path": None},
            {"row": 7, "level": 3, "is_detail": True, "path": "前期库/干线管道", "parent_path": "前期库/干线管道"}]
    sc = sum_check(matrix, rows, [2])
    assert sc["2"]["长度 （公里）"] == "total"
    assert sc["6"]["长度 （公里）"] == "attribute"
    assert "3" not in sc   # 无值的层级行不参与
```

- [ ] **Step 14: 运行确认失败**

Run: `python3 -m pytest tests/test_hierarchy.py -v`
Expected: FAIL — `ImportError: cannot import name 'build_draft'`

- [ ] **Step 15: 实现 build_draft 与 sum_check**

```python
# 追加到 scripts/hierarchy.py

# 字段画像类型 → SQL 类型（draft 固定；文本给 VARCHAR(200)，数值 DECIMAL(18,2)）
_TYPE_MAP = {
    "text": "VARCHAR(200)", "number": "DECIMAL(18,2)", "date": "DATE",
    "boolean": "BOOLEAN", "mixed": "TEXT", "empty": "TEXT",
}


def build_draft(sheet, rows, seq_col_idx):
    """由层级行结果生成两张表的列清单（表名/字段名/类型固定，LLM 不得改动）。

    层级表：id + 序号 + 名称列 + 层级级别/父级名称/路径（派生）+ 该级行非空列的并集
    明细表：id + 序号 + 名称列 + 父级名称/路径（派生）+ 全部原始列
    """
    name_col = sheet["columns"][1]["name"] if len(sheet["columns"]) > 1 else None
    group_rows = [r for r in rows if not r["is_detail"]]
    group_nonempty = {}
    # 层级表非空列并集：需要原始矩阵判定，此处由调用方注入 sheet["_group_cols"]
    extra_cols = sheet.get("_group_cols", [])

    def _base_cols(with_level_parent=True):
        cols = [{"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id",
                 "说明": "程序生成主键（自增）"},
                {"字段名": "序号", "字段类型": "VARCHAR(20)", "源列": sheet["columns"][seq_col_idx]["name"],
                 "派生": None, "说明": "Excel 序号列原始值"}]
        if name_col:
            cols.append({"字段名": name_col, "字段类型": _TYPE_MAP.get(sheet["fields"].get(name_col, {}).get("type"), "TEXT"),
                         "源列": name_col, "派生": None, "说明": "名称列（含层级行与明细行名称）"})
        if with_level_parent:
            cols += [{"字段名": "层级级别", "字段类型": "INT", "源列": None, "派生": "level",
                      "说明": "层级深度（1=最高级）"},
                     {"字段名": "父级名称", "字段类型": "VARCHAR(200)", "源列": None, "派生": "parent",
                      "说明": "直接父级名称，根级为空"},
                     {"字段名": "路径", "字段类型": "VARCHAR(500)", "源列": None, "派生": "path",
                      "说明": "完整路径，如「建设库/支线管道」，/ 分隔"}]
        return cols

    def _src_cols(col_names):
        out = []
        for c in sheet["columns"]:
            if c["name"] in col_names:
                out.append({"字段名": c["name"],
                            "字段类型": _TYPE_MAP.get(sheet["fields"].get(c["name"], {}).get("type"), "TEXT"),
                            "源列": c["name"], "派生": None,
                            "说明": sheet["fields"].get(c["name"], {}).get("type", "") + " 列"})
        return out

    groups_cols = _base_cols()
    detail_cols = _base_cols(with_level_parent=False) + \
        [{"字段名": "父级名称", "字段类型": "VARCHAR(200)", "源列": None, "派生": "parent", "说明": "直接父级名称"},
         {"字段名": "路径", "字段类型": "VARCHAR(500)", "源列": None, "派生": "path", "说明": "完整路径"}]
    sheet_cols = [c["name"] for c in sheet["columns"]]
    detail_cols += _src_cols(sheet_cols)
    groups_cols += _src_cols(extra_cols)
    return {
        "groups_table": sheet["name"] + "_groups",
        "detail_table": sheet["name"],
        "groups_columns": groups_cols,
        "detail_columns": detail_cols,
    }


def sum_check(matrix, rows, value_cols):
    """程序合计校验（spec §5.4）：上级行数值列 ≈ 直接子行之和 → total，否则 attribute。

    返回 {行号(1-based str): {列名: "total"|"attribute"}}；仅对有值的数值列判定。
    容差：|v - sum| / max(|sum|, 1) < 0.01 视为合计。
    """
    def _num(v):
        try:
            f = float(v)
            return f
        except (TypeError, ValueError):
            return None

    details = [r for r in rows if r["is_detail"]]
    out = {}
    for r in rows:
        if r["is_detail"]:
            continue
        # 全部叶子后代（路径前缀匹配），非仅直接子级——合计 = 各级明细之和
        subs = [d for d in details if d["path"].startswith(r["path"] + "/")]
        if not subs:
            continue
        row_vals = {}
        for col in value_cols:
            v = _num(matrix[r["row"] - 1][col]) if r["row"] - 1 < len(matrix) and col < len(matrix[r["row"] - 1]) else None
            if v is None:
                continue
            s = 0.0
            for s_r in subs:
                s_v = _num(matrix[s_r["row"] - 1][col]) if s_r["row"] - 1 < len(matrix) and col < len(matrix[s_r["row"] - 1]) else None
                if s_v is not None:
                    s += s_v
            if s and abs(v - s) / max(abs(s), 1.0) < 0.01:
                row_vals[col] = "total"
            else:
                row_vals[col] = "attribute"
        if row_vals:
            out[str(r["row"])] = row_vals
    return out


def draft_errors(structure, tables):
    """校验分析2 schema part 的表集合与程序草案一致（spec §5.2 强制校验）。

    返回错误列表 [{severity, code, message, path}]；无层级返回 []。
    """
    errors = []
    for sheet in structure["sheets"]:
        h = sheet.get("hierarchy")
        if not h:
            continue
        draft = h["draft"]
        by_name = {t["表名"]: t for t in tables}
        want = {"groups": draft["groups_table"], "detail": draft["detail_table"]}
        for role, tname in want.items():
            t = by_name.get(tname)
            if not t:
                errors.append({"severity": "error", "code": "HIER_TABLE_MISSING",
                               "message": f"层级表 {tname}（{role}）缺失", "path": None})
                continue
            want_cols = draft["groups_columns"] if role == "groups" else draft["detail_columns"]
            have = {c["字段名"]: c for c in t.get("columns", [])}
            for wc in want_cols:
                hc = have.get(wc["字段名"])
                if not hc:
                    errors.append({"severity": "error", "code": "HIER_COL_MISSING",
                                   "message": f"{tname} 缺字段: {wc['字段名']}", "path": None})
                    continue
                if hc.get("源列") != wc["源列"] or hc.get("字段类型") != wc["字段类型"]:
                    errors.append({"severity": "error", "code": "HIER_COL_MISMATCH",
                                   "message": f"{tname}.{wc['字段名']} 与草案不一致（源列/类型固定）", "path": None})
            for extra in set(have) - {c["字段名"] for c in want_cols}:
                errors.append({"severity": "error", "code": "HIER_COL_EXTRA",
                               "message": f"{tname} 多出草案外字段: {extra}", "path": None})
    return errors
```

> 注：`build_draft` 中 `sheet["_group_cols"]`（层级行非空列并集）由 Task 2 的 detect_hierarchy 在调用前写入 sheet 字典，作为纯函数参数透传。

- [ ] **Step 16: 运行确认通过**

Run: `python3 -m pytest tests/test_hierarchy.py -v`
Expected: PASS

- [ ] **Step 17: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/hierarchy.py .opencode/skills/excel-smart-qa/tests/test_hierarchy.py
git commit -m "feat: 层级序号识别纯函数模块 — 模式分类/级别推断/空序号叶子/草案/合计校验"
```

---

### Task 2: parse_excel 接线 — 结构描述.json 输出 hierarchy 段

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/parse_excel.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_parse_excel.py`（追加）
- Create fixture: `.opencode/skills/excel-smart-qa/tests/fixtures/hierarchy/12_支线管道建设库.xlsx`、`17_炼厂加工量预测.xlsx`（从 /tmp 拷贝，先例：samples/ 已存 xlsx）

**Interfaces:**
- Consumes: Task 1 的 `detect_hierarchy` 尚未定义——本任务在 parse_excel 内实现 `detect_hierarchy(sheet, matrix)` 的装配逻辑（Task 1 只定义了其签名约定；为保持任务独立，装配函数放本任务并复用 Task 1 的 `find_seq_col`/`classify_rows`/`build_draft`/`sum_check`）。修正：**detect_hierarchy 放本任务实现**，接口签名同 Task 1 Interfaces（后续任务按此签名使用）
- Produces: 结构描述.json 每 sheet 可选 `hierarchy` 键（非层级表不输出）

- [ ] **Step 1: 拷贝参考文件为测试 fixture**

```bash
mkdir -p tests/fixtures/hierarchy
cp /tmp/12_支线管道建设库.xlsx tests/fixtures/hierarchy/
cp /tmp/17_炼厂加工量预测.xlsx tests/fixtures/hierarchy/
```

- [ ] **Step 2: 写失败测试 — 两个参考文件的层级输出**

```python
# 追加到 tests/test_parse_excel.py
import os
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "hierarchy")

def test_hierarchy_pipeline_file1(tmp_path):
    """参考文件 1：一/（一）/1 三级，上级行无数据。"""
    src = os.path.join(FIXTURES, "12_支线管道建设库.xlsx")
    out = os.path.join(tmp_path, "out.xlsx")
    with open(src, "rb") as f:
        data = f.read()
    with open(out, "wb") as f:
        f.write(data)
    r = parse_excel.parse(out, "12_支线管道建设库.xlsx")
    s = r["sheets"][0]
    h = s["hierarchy"]
    assert h["seq_col"] == "序号"
    levels = [x["level"] for x in h["rows"]]
    assert levels == [1, 2, 3, 3, 3, 2, 3, 1, 2, 3, 3, 2, 3, 3, 2, 3]
    assert h["rows"][0]["path"] == "建设库"
    assert h["rows"][1]["path"] == "建设库/支线管道"
    assert h["rows"][2]["is_detail"] is True
    assert h["draft"]["groups_table"] == "12_支线管道建设库_groups"
    # 层级行序号是 一/（一），明细行是 1/2/3

def test_hierarchy_pipeline_file2(tmp_path):
    """参考文件 2：上级行带合计数据 + 空序号叶子行 + 无子行上级行。"""
    src = os.path.join(FIXTURES, "17_炼厂加工量预测.xlsx")
    out = os.path.join(tmp_path, "out.xlsx")
    with open(src, "rb") as f:
        data = f.read()
    with open(out, "wb") as f:
        f.write(data)
    r = parse_excel.parse(out, "17_炼厂加工量预测.xlsx")
    s = r["sheets"][0]
    h = s["hierarchy"]
    assert h["seq_col"] == "序号"
    detail = [x for x in h["rows"] if x["is_detail"]]
    nodes = [x for x in h["rows"] if not x["is_detail"]]
    assert len(detail) > 0 and len(nodes) > 0
    assert nodes[0]["level"] == 1
    assert detail[0]["level"] == 2 and detail[0]["parent_path"] == nodes[0]["path"]
    # 合计校验：天津行 = 子行之和 → total（sum_check 值 dict 中某数值列标 total）
    assert any(row_sc.get("2026年") == "total" for row_sc in h["sum_check"].values())

def test_hierarchy_absent_for_flat(tmp_path):
    """平级流水号表不输出 hierarchy 键（向后兼容）。"""
    out = tmp_path / "flat.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["序号", "名称", "数值"])
    for i in range(1, 40):
        ws.append([i, f"行{i}", i * 1.5])
    wb.save(out)
    r = parse_excel.parse(str(out))
    assert "hierarchy" not in r["sheets"][0]
```

- [ ] **Step 3: 运行确认失败**

Run: `python3 -m pytest tests/test_parse_excel.py -v`
Expected: FAIL — `KeyError: 'hierarchy'`（尚未输出）

- [ ] **Step 4: 实现 detect_hierarchy 并接线 parse_excel._build_sheet**

```python
# scripts/hierarchy.py 追加（装配函数，Task 1 的 find_seq_col/classify_rows/build_draft/sum_check 复用）

def detect_hierarchy(sheet, matrix):
    """入口：sheet 为 _build_sheet 产物（须含 columns/fields/header_row/name），
    matrix 为原始行矩阵（values_only）。非层级返回 None。

    流程：找序号列（find_seq_col）→ classify_rows → 层级行非空列并集 →
    build_draft → sum_check → 组装 hierarchy 段。
    """
    seq_idx = find_seq_col(sheet["columns"], matrix)
    if seq_idx is None:
        return None
    rows = classify_rows(matrix, seq_idx, 1 if len(sheet["columns"]) > 1 else None)
    if not rows or not any(not r["is_detail"] for r in rows):
        return None  # 全是叶子/无层级行 → 非层级
    # 层级行非空列并集（不含序号列/名称列）
    group_rowset = {r["row"] - 1 for r in rows if not r["is_detail"]}
    extra = []
    for col in sheet["columns"]:
        ci = col["col_idx"]
        if ci == seq_idx or ci == 1:
            continue
        if any(ci < len(matrix[r]) and not _empty(matrix[r][ci]) for r in group_rowset):
            extra.append(col["name"])
    sheet["_group_cols"] = extra
    draft = build_draft(sheet, rows, seq_idx)
    value_cols = [ci for ci, c in enumerate(sheet["columns"])
                  if sheet["fields"].get(c["name"], {}).get("type") == "number"]
    sc = sum_check(matrix, rows, value_cols)
    seq_col_name = sheet["columns"][seq_idx]["name"]
    name_col_name = sheet["columns"][1]["name"] if len(sheet["columns"]) > 1 else None
    patterns = []
    for r in rows:
        p, _ = pattern_of(matrix[r["row"] - 1][seq_idx] if seq_idx < len(matrix[r["row"] - 1]) else None)
        if p != "EMPTY" and p != "OTHER" and p not in [x["pattern"] for x in patterns]:
            patterns.append({"level": r["level"], "pattern": p,
                             "example": str(matrix[r["row"] - 1][seq_idx])})
    return {
        "seq_col": seq_col_name,
        "name_col": name_col_name,
        "level_specs": patterns,
        "rows": rows,
        "draft": draft,
        "sum_check": sc,
    }
```

```python
# scripts/parse_excel.py 修改（_build_sheet 末尾、return 前）
# 导入（文件顶部，from scripts import common 之后）：
#   from scripts.hierarchy import detect_hierarchy
    # 层级结构识别（spec 2026-08-15-hierarchy-excel-ingest-design.md §5.1）：
    # 非层级表返回 None，不输出 hierarchy 键（向后兼容）
    hierarchy = detect_hierarchy(sheet, matrix)
    if hierarchy:
        sheet["hierarchy"] = hierarchy
```

- [ ] **Step 5: 运行确认通过**

Run: `python3 -m pytest tests/test_parse_excel.py -v`
Expected: PASS（既有全部测试 + 3 个新测试）

- [ ] **Step 6: 运行全量 skill 测试确认无回归**

Run: `python3 -m pytest tests/ -v`
Expected: PASS

- [ ] **Step 7: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/parse_excel.py .opencode/skills/excel-smart-qa/scripts/hierarchy.py .opencode/skills/excel-smart-qa/tests/test_parse_excel.py .opencode/skills/excel-smart-qa/tests/fixtures/hierarchy/
git commit -m "feat: 解析层层级识别接线 — 结构描述输出 hierarchy 段（含草案/合计校验）"
```

---

### Task 3: 分析层 — prompt 注入 + backend 草案注入 + 表结构一致性校验

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/prompts/分析1.prompt.md`
- Modify: `.opencode/skills/excel-smart-qa/prompts/分析2.schema.prompt.md`
- Modify: `.opencode/skills/excel-smart-qa/prompts/分析2.chunk.prompt.md`
- Modify: `.opencode/skills/excel-smart-qa/scripts/validate_analysis2_parts.py`
- Modify: `.opencode/skills/excel-smart-qa/scripts/validate_assets.py`
- Modify: `docker/backend/app/ingest_service.py`（_run_analysis2）
- Test: `.opencode/skills/excel-smart-qa/tests/test_hierarchy.py`（追加 draft_errors 测试）

**Interfaces:**
- Consumes: `draft_errors(structure, tables)`（Task 1）；结构描述 hierarchy 段（Task 2）
- Produces: 分析2 schema part 的 tables 固定为两张层级表；validate_analysis2_parts（schema part）与 validate_assets 输出 HIER_* 错误

- [ ] **Step 1: 写失败测试 — draft_errors 校验**

```python
# 追加到 tests/test_hierarchy.py
from scripts.hierarchy import draft_errors

def _struct_with_hierarchy():
    return {"sheets": [{"name": "S", "hierarchy": {
        "draft": {
            "groups_table": "S_groups", "detail_table": "S",
            "groups_columns": [{"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id", "说明": ""}],
            "detail_columns": [{"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id", "说明": ""},
                               {"字段名": "长度", "字段类型": "DECIMAL(18,2)", "源列": "长度", "派生": None, "说明": ""}],
        }}}]}

def test_draft_errors_ok():
    tables = [{"表名": "S_groups", "表说明": "", "columns": [
        {"字段名": "id", "字段类型": "INT", "源列": None}], "表关系": []},
        {"表名": "S", "表说明": "", "columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None},
            {"字段名": "长度", "字段类型": "DECIMAL(18,2)", "源列": "长度"}], "表关系": []}]
    assert draft_errors(_struct_with_hierarchy(), tables) == []

def test_draft_errors_missing_and_mismatch():
    tables = [{"表名": "S", "表说明": "", "columns": [
        {"字段名": "id", "字段类型": "INT", "源列": None},
        {"字段名": "长度", "字段类型": "VARCHAR(200)", "源列": "长度"}], "表关系": []}]
    errs = draft_errors(_struct_with_hierarchy(), tables)
    codes = [e["code"] for e in errs]
    assert "HIER_TABLE_MISSING" in codes and "HIER_COL_MISMATCH" in codes
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_hierarchy.py -v`
Expected: FAIL — `ImportError: cannot import name 'draft_errors'`（Task 1 已实现则直接通过；若未实现按 Step 3 补齐）

- [ ] **Step 3: 校验器接线 — validate_analysis2_parts（schema part）与 validate_assets**

```python
# scripts/validate_analysis2_parts.py 修改：
#   顶部导入：from scripts.hierarchy import draft_errors
#   validate_part 的 elif part_name == "schema": 分支内追加：
        errs = draft_errors(structure, data.get("tables", []))
        errors.extend(errs)
```

```python
# scripts/validate_assets.py 修改：
#   顶部导入：from scripts.hierarchy import draft_errors
#   validate() 函数体追加（既有 checks 之后、return 之前）：
    # 层级表结构一致性（spec §5.2 强制校验：表集合必须与程序草案一致）
    hier_errors = []
    for sheet in structure["sheets"]:
        h = sheet.get("hierarchy")
        if h:
            hier_errors.extend(draft_errors(structure, analysis2.get("数据库schema与入库材料", {}).get("tables", [])))
    errors.extend(hier_errors)
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_hierarchy.py tests/test_validate_assets.py tests/test_validate_analysis2_parts.py -v`
Expected: PASS

- [ ] **Step 5: 分析1 prompt 追加层级说明**

在 `prompts/分析1.prompt.md` 末尾新增（追加在「输入」段之后）：

```markdown
## 层级表识别（可选，仅在结构描述含 hierarchy 段时生效）

若结构描述中某 Sheet 含 `hierarchy` 段，说明该 Sheet 是**序号列编码层级**的报表式结构：
- `level_specs` 列出了每级序号格式（如 级别1=中文数字「一」，级别2=（一），级别3=纯数字）
- `hierarchy.rows` 标注了每行的级别、是否明细行、完整路径
- **上级行（非明细行）可能带有数值数据**（合计值或独立属性），且用户会直接查询
- 业务分析（候选逻辑模型/字段语义）请按层级语义理解：名称列同时含分类名与明细名

无 hierarchy 段的 Sheet 忽略本节。
```

- [ ] **Step 6: 分析2.schema prompt 追加层级例外规则**

在 `prompts/分析2.schema.prompt.md` 的「表设计规则」后新增：

```markdown
### 层级表例外（仅在结构描述含 hierarchy 段时生效）

当结构描述含 `hierarchy` 段时，**本 Sheet 必须输出程序给定的两张表，覆盖上方所有设计规则**：

1. **表名/字段名/字段类型/源列必须与 hierarchy.draft 完全一致**，不得改名、拆列、合并、增减
2. 允许填写的仅有：每列 `说明`、`索引`、`表说明`、`清洗规则`、`表关系`
3. 两张表：`{draft.groups_table}`（层级表：每个上级行一行，含层级级别/父级名称/路径）
   与 `{draft.detail_table}`（明细表：叶子行全部数据，含父级名称/路径）
4. 派生列（`派生` 非空：id/level/parent/path）为程序下填，说明照抄草案，禁止改动
5. 层级表的数值列口径：上级行数值可能是「合计值」或「独立属性」，
   请在 `说明` 中注明（可参考 hierarchy.sum_check：total=合计值，attribute=独立属性）
```

- [ ] **Step 7: 分析2.chunk prompt 追加层级粒度要求**

在 `prompts/分析2.chunk.prompt.md` 末尾新增：

```markdown
## 层级表 Chunk 粒度（仅在结构描述含 hierarchy 段时生效）

对含 `hierarchy` 段的 Sheet，检索 Chunk 必须覆盖**各级粒度**：
- 总览级：整个数据集的主题（如「建设库与前期库的分类结构」）
- 分类级：每个一级/二级分类的主题（如「干线管道项目」）
- 明细级：具体项目/记录主题（如「中俄东线南段」）
「可回答问题」示例应覆盖跨级查询（如「建设库下支线管道有哪些项目」「干线管道总长度」），
重名分类需带路径表述（如「前期库的支线管道」）。
```

- [ ] **Step 8: backend _run_analysis2 注入草案（schema part）**

```python
# docker/backend/app/ingest_service.py 修改（_run_analysis2 内，
# p == "schema" 的 user_prompt 组装处，_DEPENDS_ON 注入之后）：

        if p == "schema":
            with open(structure, encoding="utf-8") as _f:
                _struct = json.load(_f)
            hier_blocks = []
            for sheet in _struct.get("sheets", []):
                h = sheet.get("hierarchy")
                if h:
                    hier_blocks.append(
                        f"## 程序生成的表结构草案（{sheet['name']}，必须逐字段一致）\n"
                        f"```json\n{json.dumps(h['draft'], ensure_ascii=False, indent=2)}\n```\n"
                        f"## 层级行路径（{sheet['name']}，供理解层级语义）\n"
                        f"```json\n{json.dumps({'rows': h['rows'], 'sum_check': h['sum_check']}, ensure_ascii=False, indent=2)[:4000]}\n```\n"
                    )
            if hier_blocks:
                user_prompt += "\n\n" + "\n".join(hier_blocks)
                # 修正循环同样注入（修正时保持与草案一致）
                fix_prompt += "\n\n" + "\n".join(hier_blocks)
```

- [ ] **Step 9: 提交**

```bash
git add .opencode/skills/excel-smart-qa/prompts/ .opencode/skills/excel-smart-qa/scripts/validate_analysis2_parts.py .opencode/skills/excel-smart-qa/scripts/validate_assets.py docker/backend/app/ingest_service.py .opencode/skills/excel-smart-qa/tests/test_hierarchy.py
git commit -m "feat: 分析层层级支持 — prompt 注入草案/层级口径 + HIER_* 一致性校验"
```

---

### Task 4: 渲染与装载 — database_schema.json 嵌入 hierarchy 段 + load_to_db 两表分流

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/render_assets.py`
- Modify: `.opencode/skills/excel-smart-qa/scripts/load_to_db.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_render_assets.py`（追加）
- Test: `.opencode/skills/excel-smart-qa/tests/test_load_to_db.py`（追加）

**Interfaces:**
- Consumes: 结构描述 hierarchy 段（Task 2）；analysis2 schema part（Task 3）
- Produces: `database_schema.json` 新增 `hierarchy` 键（含 seq_col/sheet/rows/draft 表名）；load_postgres 对含 hierarchy 的 schema 两表分流装载

- [ ] **Step 1: 写失败测试 — render 嵌入 hierarchy 段**

```python
# 追加到 tests/test_render_assets.py
from scripts import render_assets

def _hier_structure():
    return {"file": {"name": "12.xlsx"}, "sheets": [{
        "name": "12_支线管道建设库", "columns": [{"name": "序号", "col_idx": 0}],
        "fields": {}, "hierarchy": {
            "seq_col": "序号", "name_col": "项目名称",
            "level_specs": [{"level": 1, "pattern": "chinese", "example": "一"}],
            "rows": [{"row": 2, "level": 1, "name": "建设库", "path": "建设库",
                      "parent_path": None, "is_detail": False},
                     {"row": 4, "level": 3, "name": "中俄东线南段", "path": "建设库/支线管道",
                      "parent_path": "建设库/支线管道", "is_detail": True}],
            "draft": {"groups_table": "12_支线管道建设库_groups",
                      "detail_table": "12_支线管道建设库",
                      "groups_columns": [], "detail_columns": []},
            "sum_check": {}}}]}

def test_render_embeds_hierarchy(tmp_path):
    structure = _hier_structure()
    analysis2 = {"数据库说明书": {"整体说明": "", "表清单与粒度": "", "表关系": "",
                    "字段分类": "", "统计口径": "", "特殊数据处理": "",
                    "字段说明与用户说法映射": [], "指标计算规则": "", "时间字段": "",
                    "业务词映射": "", "SQL生成规则": ""},
                 "检索Chunk": [],
                 "数据库schema与入库材料": {"tables": [{"表名": "12_支线管道建设库",
                     "表说明": "", "columns": [], "表关系": []}], "清洗规则": []}}
    out = render_assets.render(structure, {}, analysis2, str(tmp_path), "abc123")
    schema = common.load_json(str(tmp_path / "abc123" / "database_schema.json"))
    assert schema["hierarchy"]["groups_table"] == "12_支线管道建设库_groups"
    assert schema["hierarchy"]["rows"][0]["path"] == "建设库"
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_render_assets.py -v`
Expected: FAIL — `KeyError: 'hierarchy'`

- [ ] **Step 3: 实现 render 嵌入**

```python
# scripts/render_assets.py 修改：
#   1) _render_database_schema 签名改为 (analysis2, dataset_name, cleaning_rules, hierarchy=None)
#      函数内、return 前：
    if hierarchy is not None:
        result["hierarchy"] = hierarchy
#   2) render() 内调用处：
    hierarchy = None
    for sheet in structure.get("sheets", []):
        if sheet.get("hierarchy"):
            h = sheet["hierarchy"]
            hierarchy = {"seq_col": h["seq_col"], "sheet": sheet["name"],
                         "groups_table": h["draft"]["groups_table"],
                         "detail_table": h["draft"]["detail_table"],
                         "rows": h["rows"], "sum_check": h["sum_check"]}
            break
    schema = _render_database_schema(analysis2, display_name, cleaning_rules, hierarchy=hierarchy)
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_render_assets.py -v`
Expected: PASS

- [ ] **Step 5: 写失败测试 — load_postgres 两表分流装载**

```python
# 追加到 tests/test_load_to_db.py（沿用现有 sqlite 替身模式；
# 若现有测试用 monkeypatch 替换 db_utils.connect，本测试复用同法）

def test_load_hierarchy_two_tables(tmp_path, monkeypatch):
    from scripts import db_utils, load_to_db
    # 构造 schema（含 hierarchy 段，两表）与 excel（参考文件 1 复制）
    import shutil
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "hierarchy", "12_支线管道建设库.xlsx")
    xlsx = tmp_path / "12.xlsx"
    shutil.copy(src, xlsx)
    schema = {"database_name": "d", "tables": [
        {"表名": "12_支线管道建设库_groups", "表说明": "", "columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
            {"字段名": "序号", "字段类型": "VARCHAR(20)", "源列": "序号", "派生": None},
            {"字段名": "项目名称", "字段类型": "VARCHAR(200)", "源列": "项目名称", "派生": None},
            {"字段名": "层级级别", "字段类型": "INT", "源列": None, "派生": "level"},
            {"字段名": "父级名称", "字段类型": "VARCHAR(200)", "源列": None, "派生": "parent"},
            {"字段名": "路径", "字段类型": "VARCHAR(500)", "源列": None, "派生": "path"}],
          "表关系": []},
        {"表名": "12_支线管道建设库", "表说明": "", "columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
            {"字段名": "序号", "字段类型": "VARCHAR(20)", "源列": "序号", "派生": None},
            {"字段名": "项目名称", "字段类型": "VARCHAR(200)", "源列": "项目名称", "派生": None},
            {"字段名": "父级名称", "字段类型": "VARCHAR(200)", "源列": None, "派生": "parent"},
            {"字段名": "路径", "字段类型": "VARCHAR(500)", "源列": None, "派生": "path"},
            {"字段名": "长度 （公里）", "字段类型": "DECIMAL(18,2)", "源列": "长度 （公里）", "派生": None}],
          "表关系": []}],
        "清洗规则": [], "索引语句": [],
        "hierarchy": {"seq_col": "序号", "sheet": "12_支线管道建设库",
                      "groups_table": "12_支线管道建设库_groups",
                      "detail_table": "12_支线管道建设库",
                      "rows": [{"row": 2, "level": 1, "name": "建设库", "path": "建设库", "parent_path": None, "is_detail": False},
                               {"row": 3, "level": 2, "name": "支线管道", "path": "建设库/支线管道", "parent_path": "建设库", "is_detail": False},
                               {"row": 4, "level": 3, "name": "中俄东线南段", "path": "建设库/支线管道", "parent_path": "建设库/支线管道", "is_detail": True},
                               {"row": 9, "level": 1, "name": "前期库", "path": "前期库", "parent_path": None, "is_detail": False}],
                      "sum_check": {}}}
    schema_path = tmp_path / "database_schema.json"
    common.save_json(schema, str(schema_path))
    stats = load_to_db.load_postgres(str(schema_path), str(xlsx), "abc123", {"database": "test"}, dataset_name="d")
    # 断言：层级表 3 行（建设库/支线管道/前期库），明细表 1 行且路径下填
    assert stats["tables"]["12_支线管道建设库_groups"]["counted"] == 3
    assert stats["tables"]["12_支线管道建设库"]["counted"] == 1
```

- [ ] **Step 6: 运行确认失败**

Run: `python3 -m pytest tests/test_load_to_db.py -v`
Expected: FAIL — 层级表行数断言失败（当前逻辑读不到层级行数据）

- [ ] **Step 7: 实现 load_to_db 两表分流**

```python
# scripts/load_to_db.py 追加函数：

def _read_hierarchy_table_rows(excel_path, sheet_name, hierarchy, table_kind, columns):
    """层级表/明细表专用读取：按 hierarchy.rows 行号分流。

    table_kind: "groups" | "detail"。
    返回 rows_by_field：{字段名: [值, ...]}（仅非派生列，按行序）。
    表头行 = 第一条层级/明细行的前一行的前一……即 rows[0]["row"] - 2（0-based）；
    列映射按表头单元格文本匹配源列名。
    """
    wb = _load_workbook(excel_path)
    ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.active
    matrix = [list(r) for r in ws.iter_rows(values_only=True)]
    header_row_idx = min(r["row"] for r in hierarchy["rows"]) - 2
    header = matrix[header_row_idx] if 0 <= header_row_idx < len(matrix) else []
    col_map = {str(v): i for i, v in enumerate(header)}
    src_cols = {c["字段名"]: c["源列"] for c in columns if c.get("源列")}
    src_idxs = {}
    for name, src in src_cols.items():
        if str(src) not in col_map:
            raise ValueError(f"源列 {src} 不在表头: {header}")
        src_idxs[name] = col_map[str(src)]
    sel = [r for r in hierarchy["rows"]
           if (r["is_detail"] and table_kind == "detail")
           or (not r["is_detail"] and table_kind == "groups")]
    rows_by_field = {name: [] for name in src_cols}
    for r in sel:
        row = matrix[r["row"] - 1] if r["row"] - 1 < len(matrix) else []
        for name, idx in src_idxs.items():
            rows_by_field[name].append(row[idx] if idx < len(row) else None)
    return rows_by_field
```

```python
# scripts/load_to_db.py 的 load_postgres 修改：普通表路径分支前追加
        hierarchy = schema.get("hierarchy")
        if hierarchy and table_name in (hierarchy.get("groups_table"), hierarchy.get("detail_table")):
            kind = "groups" if table_name == hierarchy["groups_table"] else "detail"
            rows_by_field = _read_hierarchy_table_rows(
                excel_path, hierarchy["sheet"], hierarchy, kind, table["columns"])
            batches = []
            for r in hierarchy["rows"]:
                if (r["is_detail"] and kind != "detail") or (not r["is_detail"] and kind != "groups"):
                    continue
                adapted = []
                for col in table["columns"]:
                    der = col.get("派生")
                    if der == "id":
                        adapted.append(len(batches) + 1)
                    elif der == "level":
                        adapted.append(r["level"])
                    elif der == "parent":
                        adapted.append(r["parent_path"] or "")
                    elif der == "path":
                        adapted.append(r["path"])
                    elif col.get("源列"):
                        vals = rows_by_field[col["字段名"]]
                        adapted.append(_adapt_value(vals[len(batches)], col["字段名"], col["字段类型"]))
                    else:
                        raise ValueError(f"层级表未知列: {col['字段名']}")
                batches.append(adapted)
        else:
            # …原普通表路径不变…
```

> 注：`_read_hierarchy_table_rows` 与 `_read_table_rows` 不同——层级表的行号来自 `hierarchy.rows`（parse 时确定），不依赖 header 扫描；派生列（id/level/parent/path）完全由层级行信息填充，非派生列按字段名从 `rows_by_field` 取（按行序对齐，与列定义顺序无关）。

- [ ] **Step 8: 运行确认通过**

Run: `python3 -m pytest tests/test_load_to_db.py -v`
Expected: PASS（含新测试；既有测试不受影响）

- [ ] **Step 9: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/render_assets.py .opencode/skills/excel-smart-qa/scripts/load_to_db.py .opencode/skills/excel-smart-qa/tests/test_render_assets.py .opencode/skills/excel-smart-qa/tests/test_load_to_db.py
git commit -m "feat: 层级表渲染与装载 — database_schema 嵌 hierarchy 段 + 两表分流入库"
```

---

### Task 5: 说明书 — 层级章节渲染（结构说明/口径标注/合计校验/重名提示）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/render_assets.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_render_assets.py`（追加）

**Interfaces:**
- Consumes: structure 的 hierarchy 段（含 sum_check/draft 表名）；render() 已嵌入 schema hierarchy（Task 4）
- Produces: database-spec.md 追加「层级结构」章节

- [ ] **Step 1: 写失败测试 — 说明书层级章节**

```python
# 追加到 tests/test_render_assets.py
def test_spec_has_hierarchy_section(tmp_path):
    structure = _hier_structure()
    structure["sheets"][0]["hierarchy"]["sum_check"] = {"2": {"长度 （公里）": "total"}}
    analysis2 = {  # 与 test_render_embeds_hierarchy 相同的最小结构
        "数据库说明书": {"整体说明": "", "表清单与粒度": "", "表关系": "",
            "字段分类": "", "统计口径": "", "特殊数据处理": "",
            "字段说明与用户说法映射": [], "指标计算规则": "", "时间字段": "",
            "业务词映射": "", "SQL生成规则": ""},
        "检索Chunk": [],
        "数据库schema与入库材料": {"tables": [{"表名": "12_支线管道建设库",
            "表说明": "", "columns": [], "表关系": []}], "清洗规则": []}}
    render_assets.render(structure, {}, analysis2, str(tmp_path), "abc123")
    spec = (tmp_path / "abc123" / "database-spec.md").read_text(encoding="utf-8")
    assert "层级结构" in spec
    assert "建设库/支线管道" in spec
    assert "合计值" in spec and "重名" in spec
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_render_assets.py -v`
Expected: FAIL — spec 无「层级结构」章节

- [ ] **Step 3: 实现说明书层级章节**

```python
# scripts/render_assets.py 追加：

def _render_hierarchy_section(hierarchy):
    """说明书「层级结构」章节（spec §5.4）：层级说明 + 口径 + 合计校验标注 + 重名提示。"""
    lines = ["## 层级结构", ""]
    lines.append(f"- 序号列：`{hierarchy['seq_col']}`；层级关系由序号格式程序化识别（任意深度）。")
    lines.append(f"- 明细表：`{hierarchy['detail_table']}`（叶子行，含完整路径列「路径」）。")
    lines.append(f"- 层级表：`{hierarchy['groups_table']}`（每个上级行一行，含 `层级级别`/`父级名称`/`路径` 与上级行自身字段）。")
    lines.append("")
    lines.append("### 口径（强制）")
    lines.append("- **汇总统计用明细表聚合（`SUM`/`GROUP BY 路径`），层级表数值列不参与 SUM。**")
    lines.append("- 路径列用法：`路径 = 'A/B'` 精确匹配该组（不含子级）；`路径 LIKE 'A/%'` 前缀匹配（含全部子级）。")
    lines.append("")
    sc = hierarchy.get("sum_check") or {}
    if sc:
        lines.append("### 上级行数值口径（程序合计校验）")
        for row_key, cols in sorted(sc.items()):
            line = ", ".join(f"`{col}`={flag}" for col, flag in sorted(cols.items()))
            lines.append(f"- 第 {row_key} 行：{line}（total=子行之和，attribute=独立属性）")
        lines.append("")
    # 重名分组提示（不同父级下存在同名组）
    names = {}
    for r in hierarchy.get("rows", []):
        if not r["is_detail"]:
            names.setdefault(r["name"], []).append(r["path"])
    dup = {n: ps for n, ps in names.items() if len(ps) > 1}
    if dup:
        lines.append("### 重名分组（必须带完整路径限定）")
        for n, ps in dup.items():
            lines.append(f"- `{n}` 存在多个：{'、'.join(ps)}——查询该组时须用完整路径区分。")
        lines.append("")
    return "\n".join(lines)
```

```python
# scripts/render_assets.py 修改：
#   _render_database_spec_md 的调用处（render() 内）追加层级章节：
#   在 spec_md 生成后：
    if hierarchy is not None:
        spec_md += "\n\n" + _render_hierarchy_section(hierarchy)
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_render_assets.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/render_assets.py .opencode/skills/excel-smart-qa/tests/test_render_assets.py
git commit -m "feat: 说明书层级章节 — 口径标注/合计校验/重名分组提示"
```

---

### Task 6: 问答层 — SQL 生成 prompt 路径列用法

**Files:**
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`
- Test: `.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`（追加）

**Interfaces:**
- Consumes: 说明书「层级结构」章节（Task 5）——SQL_SYSTEM_PROMPT 静态规则即够，不依赖具体数据
- Produces: 层级表的 SQL 生成规则（路径列用法）

- [ ] **Step 1: 写失败测试 — prompt 包含路径规则**

```python
# 追加到 tests/test_rag_pipeline.py
from scripts.rag_pipeline import SQL_SYSTEM_PROMPT

def test_sql_prompt_has_hierarchy_path_rules():
    assert "路径" in SQL_SYSTEM_PROMPT
    assert "LIKE" in SQL_SYSTEM_PROMPT
    assert "层级表" in SQL_SYSTEM_PROMPT
```

- [ ] **Step 2: 运行确认失败**

Run: `cd .opencode/skills/excel-smart-qa-search && python3 -m pytest tests/test_rag_pipeline.py -v`
Expected: FAIL — 断言不成立

- [ ] **Step 3: 实现 SQL_SYSTEM_PROMPT 追加规则**

```python
# scripts/rag_pipeline.py 的 SQL_SYSTEM_PROMPT 末尾追加：

- 层级路径列（说明书「层级结构」章节有标注时）：按组/类过滤必须用「路径」列——
  `路径 = '父级名/组名'` 精确匹配该组（不含子级），`路径 LIKE '父级名/%'` 前缀匹配
  （含全部子级）；重名分组（说明书已列）必须带完整路径区分。
- 汇总统计：**只对明细表做聚合**（SUM/COUNT/GROUP BY 路径）；层级表数值列为
  合计/属性值（说明书已标注 total/attribute），不得参与 SUM。
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_rag_pipeline.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py .opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py
git commit -m "feat: 问答 SQL 生成支持层级表 — 路径列用法/明细表聚合规则"
```

---

### Task 7: 端到端验证 + SKILL 文档 + 技术文档更新

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/SKILL.md`（层级表说明）
- Modify: `docs/tech/ingest-pipeline.md`、`docs/tech/data-model.md`
- Test: `.opencode/skills/excel-smart-qa/tests/test_e2e.py`（追加层级 e2e）

**Interfaces:**
- Consumes: 全部前序任务产物

- [ ] **Step 1: 写失败测试 — 参考文件 1 端到端（parse→validate→render→validate_assets）**

```python
# 追加到 tests/test_e2e.py（复用现有 e2e 模式：解析→分析1/2 由参数注入）
def test_e2e_hierarchy_pipeline(tmp_path):
    """参考文件 1 走完整管线：结构描述含 hierarchy，schema 草案两表，渲染与校验通过。"""
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "hierarchy", "12_支线管道建设库.xlsx")
    xlsx = tmp_path / "12.xlsx"
    with open(src, "rb") as f:
        xlsx.write_bytes(f.read())
    structure = parse_excel.parse(str(xlsx), "12_支线管道建设库.xlsx")
    assert structure["sheets"][0]["hierarchy"]
    # 分析1/2 由 fixture 注入（同现有 e2e），断言分析2 表集合与草案一致
    draft = structure["sheets"][0]["hierarchy"]["draft"]
    tables = [{"表名": draft["groups_table"], "表说明": "", "columns": draft["groups_columns"], "表关系": []},
              {"表名": draft["detail_table"], "表说明": "", "columns": draft["detail_columns"], "表关系": []}]
    assert hierarchy_draft_errors(structure, tables) == []
```

> 注：`hierarchy_draft_errors` 若 e2e 模块不便导入，直接 `from scripts.hierarchy import draft_errors` 断言 `draft_errors(structure, tables) == []`。

- [ ] **Step 2: 运行确认通过**

Run: `python3 -m pytest tests/test_e2e.py -v`
Expected: PASS

- [ ] **Step 3: 全量回归 — 三套测试**

```bash
cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/ -v        # 入库 skill 全量
cd .opencode/skills/excel-smart-qa-search && python3 -m pytest tests/ -v # 问答 skill 全量
cd docker/backend && .venv/bin/python -m pytest tests/ -v                # backend（如环境允许）
```

Expected: 全部 PASS（backend 已知环境依赖项除外）

- [ ] **Step 4: SKILL.md 追加层级表说明**

在 `.opencode/skills/excel-smart-qa/SKILL.md` 的解析阶段说明后追加：

```markdown
### 层级序号表（结构描述含 hierarchy 段）

- 序号列编码上下级关系的报表式 Excel（任意深度/格式变体/叶子行序号可为空），
  由 `scripts/hierarchy.py` 程序化识别（不依赖 LLM）
- 入库建模为两张表：**层级表**（`{sheet}_groups`，每个上级行一行）+ **明细表**
  （叶子行全部数据，含 `父级名称`/`路径` 下填列）
- 表名/列名/类型由程序草案固定（`hierarchy.draft`），分析2 只填字段说明/口径；
  说明书含「层级结构」章节（口径标注/合计校验/重名提示）
- 校验器强制 `HIER_*` 错误：表集合与草案不一致即失败
```

- [ ] **Step 5: 技术文档更新**

- `docs/tech/ingest-pipeline.md`：管线描述追加「层级序号表」小节（解析→草案→两表装载→说明书标注），引用本 plan 与 spec
- `docs/tech/data-model.md`：资产格式补 hierarchy 段示例与两表语义（路径列/派生列/合计校验）

- [ ] **Step 6: 提交**

```bash
git add .opencode/skills/excel-smart-qa/SKILL.md .opencode/skills/excel-smart-qa/tests/test_e2e.py docs/tech/ingest-pipeline.md docs/tech/data-model.md
git commit -m "feat: 层级表端到端 e2e + SKILL 文档 + 技术文档更新"
```

---

## 自审记录

- **Spec 覆盖**：§5.1（Task 1/2）、§5.2（Task 3）、§5.3（Task 4）、§5.4（Task 5）、§5.5（Task 6）、§5.6 兼容性（Task 2 的 `hierarchy` 键可选 + flat 测试）、§6 边界表（Task 1 测试用例覆盖重名/跳变/空序号/无子行上级行/多 Sheet 由 parse 天然支持）、§7 风险（合计校验、draft_errors、路径规则）、§8 测试（全部任务 TDD）
- **暂缓项**：问答校验器对路径列用法的程序检查（spec §7 风险表提到，实际以 prompt 规则 + 说明书标注实现，避免过度设计）；多 Sheet 混合（有/无层级）的 e2e 用例（解析层天然支持，后续按需补）
- **类型一致性**：`detect_hierarchy(sheet, matrix)` 在 Task 1 Interfaces 声明、Task 2 实现，签名一致；`draft_errors(structure, tables)` 在 Task 1 实现、Task 3/7 使用；`sum_check(matrix, rows, value_cols)` Task 1 实现、Task 2 使用；database_schema.json 的 `hierarchy` 键（Task 4 产出）被 load_postgres（Task 4）消费，键名一致
