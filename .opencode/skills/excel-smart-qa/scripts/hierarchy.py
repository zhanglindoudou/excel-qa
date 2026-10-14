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
# 字段名清洗（I1）：保留中文（CJK 统一表意文字 一-鿿）/字母/数字/下划线，其余替换为下划线
_ILLEGAL_FIELD_RX = re.compile(r"[^一-鿿A-Za-z0-9_]")
_UNDERSCORE_RX = re.compile(r"_+")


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
    - 最深级别行 → 明细行（is_detail=True，路径 = 父级路径；spec §5.1.6）
    """
    level_of = {}       # pattern -> level（DOT 不入缓存，见下）
    stack = []          # (row_idx, level, path)
    out = []
    out_pats = []       # (pattern, depth, level)——与 out 同步，DOT 定级回看用（I1）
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
            out_pats.append((pat, depth, lvl))
            continue
        if pat == "EMPTY":
            lvl = stack[-1][1] + 1 if stack else 1     # 空序号叶子（§5.1.4）
            nm = _name_of(name, seq)
            out.append({"row": i + 1, "level": lvl, "name": nm,
                        "path": _path_of(stack, lvl, nm),
                        "parent_path": stack[-1][2] if stack else None,
                        "is_detail": True})
            out_pats.append((pat, depth, lvl))
            continue
        if pat == "DOT":
            # 点分式（I1 最终审查）：不入 level_of 缓存。候选级别 = 1 + 最近前驱行 r'
            # 的级别，其中 r' 不是 DOT，或 r' 是 DOT 且段数 < 当前段数；
            # 无满足前驱 → 级别 1。之后照常栈式归并与路径构建。
            lvl = 1
            for op, od, ol in reversed(out_pats):
                if op != "DOT" or od < depth:
                    lvl = ol + 1
                    break
        else:
            if pat not in level_of:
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
        out_pats.append((pat, depth, lvl))
    # 最深级别行 → 明细行（path 保持完整路径含自身名——与空序号叶子形态一致；
    # 统一后「某组下明细」查询一律 LIKE '组/%'，sum_check 前缀匹配天然成立）
    max_level = max((r["level"] for r in out), default=0)
    for r in out:
        if r["level"] == max_level and not r["is_detail"]:
            r["is_detail"] = True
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


_SEQ_COL_CANDIDATES = ("序号", "序", "编号", "no.", "no", "#")

# 层级表「分组（上级）行数」上限：超过即判为非层级，不产出 hierarchy 段。
# 真层级表的骨架是「一个组挂多条明细」，组数通常个位到百级；宽事实表被误判时
# 几乎每行都成组（BIRD frpm ~9,941 组）。sum_check 逐组×逐数值列判定并整体
# 序列化进 structure JSON → 分析 prompt 达 5.37M tokens > 模型上限 1,048,576，
# 入库失败。识别启发式无法可靠分离二者，故以产物规模作硬护栏。
MAX_HIERARCHY_GROUP_ROWS = 500


def find_seq_col(columns, matrix):
    """序号列识别（spec §5.1.1）：列名候选匹配 → 层级形态验证 → 无命中时特征评分。

    返回 columns 列表位置（非矩阵列索引——调用方须经 columns[idx]["col_idx"]
    转换，start_col>0 时二者不等）；不是层级列返回 None。
    验证：模式族占比 ≥ 80%（非空值）且存在真实父子关系
    （有子行的行：空序号叶子行存在，或存在多级别）。
    """
    def _nonempty_vals(col_idx):
        return [r[col_idx] for r in matrix
                if col_idx < len(r) and not _empty(r[col_idx])]

    def _validate(col_idx, name_evidence=False):
        vals = _nonempty_vals(col_idx)
        if not vals:
            return False
        pats = [pattern_of(v)[0] for v in vals]
        known = sum(1 for p in pats if p != "OTHER")
        if known / len(pats) < 0.8:
            return False
        # 真实父子关系：空序号+有数据行（任意其他列非空）或多级别
        # （行短于列索引视为列上无值，不构成空序号叶子）
        has_empty_leaf = any(
            col_idx < len(r) and _empty(r[col_idx]) and any(not _empty(r[j]) for j in range(len(r)) if j != col_idx)
            for r in matrix
        )
        levels = set()
        for r in matrix:
            p, _ = pattern_of(r[col_idx if col_idx < len(r) else 0]
                             if col_idx < len(r) else None)
            if p != "EMPTY" and p != "OTHER":
                levels.add(p)
        # ── 序号基数闸门（核心判据）───────────────────────────────
        # 层级序号的本质是「每个编号标识一个组/条目」，序号列的**去重值数应接近
        # 行数**；反之，外键列（同一 district_id 对应几十所学校）、布尔列（0/1）、
        # 度量列（分数/经纬度）的值大量重复，基数远低于行数。
        # 实测分界（uniq_vals / 数据行数）：
        #   真层级样例：中文三级 0.714、点分多层级 1.0、序号+空叶 0.333
        #   BIRD 误判列：Charter(Y/N) 0.000、NCESDist 0.067、race_id 0.081、
        #              AvgScrRead 0.119
        # 取 0.25 作阈值（落在两侧最值之间且偏向真侧，宁可漏判不误伤大表）。
        # 旧实现完全没有这条闸门，只凭「有空值行」+「模式规整」就认定层级，于是
        # 宽表里零星空值让任意 PLAIN/DOT 列都能凑出层级证据；sum_check 随之对
        # 近万「分组行」逐列判定，产出 6.3M 字符塞进分析 prompt
        # （5.37M tokens > 模型上限 1,048,576），入库直接失败。
        SEQ_MIN_UNIQ_RATIO = 0.25
        n_rows = len(matrix)
        if n_rows > 0 and len(set(map(str, vals))) / n_rows < SEQ_MIN_UNIQ_RATIO:
            return False
        HIER_FAMILIES = {"CHINESE", "PAREN", "CIRCLED", "LETTER"}
        # 「点分层级号」的严格形态：**每个** DOT 值的每一段都是正整数且 ≤ 2 位
        # （1.2 / 3.1.4）。拦住小数度量：Latitude=37.658212 第二段 6 位超限；
        # Percent Eligible Free=0.5197… 首段 0 非正整数。
        dotted_vals = [v for v in vals if pattern_of(v)[0] == "DOT"]
        int_dotted = bool(dotted_vals) and all(
            seg.isdigit() and int(seg) > 0 and len(seg) <= 2
            for v in dotted_vals
            for seg in str(v).strip().split("."))
        if dotted_vals and not int_dotted:
            return False
        if len(levels) >= 2 and not has_empty_leaf:
            # 「多级别」证据须来自真正的层级编号模式。纯数值指标列（如「场均进球」
            # 0.3/2）会凑出 DOT+PLAIN 两模式而误判为层级并丢表——其 DOT 是小数度量
            # （含前导零小数段），非层级点分号（各段为正整数）。故：仅当存在空序号叶子，
            # 或多级别里至少有一个是 CHINESE/PAREN/CIRCLED/LETTER（真层级标记族），
            # 或 DOT 段的每一段都是正整数（形如 1.2/3.1.4）时，才认可多级别。
            if not (levels & HIER_FAMILIES) and not int_dotted:
                return False
        return has_empty_leaf or len(levels) >= 2



    # 1. 列名候选
    for idx, c in enumerate(columns):
        nm = str(c["name"]).strip().lower()
        if any(cand in nm for cand in _SEQ_COL_CANDIDATES):
            if _validate(c.get("col_idx", idx), name_evidence=True):
                return idx
            return None
    # 2. 特征评分：模式族占比 ≥80% 且通过验证的列中取占比最高者；平局取先出现列（F4）
    best = None
    best_ratio = 0.0
    for idx, c in enumerate(columns):
        vals = _nonempty_vals(c.get("col_idx", idx))
        if not vals:
            continue
        pats = [pattern_of(v)[0] for v in vals]
        ratio = sum(1 for p in pats if p != "OTHER") / len(pats)
        if ratio >= 0.8 and _validate(c.get("col_idx", idx)) and ratio > best_ratio:
            best, best_ratio = idx, ratio
    return best


# 字段画像类型 → SQL 类型（draft 固定；裸类型 + 独立约束键，与既有管线格式一致——
# 分析2 模板规范与 render_assets._type_with_constraint 均为「类型=VARCHAR + 长度键」，
# 曾用内联类型（VARCHAR(200)）导致 LLM 产物（VARCHAR + 长度=200）永远校验不过）
_TYPE_MAP = {
    "text": "VARCHAR", "number": "DECIMAL", "date": "DATE",
    "boolean": "BOOLEAN", "mixed": "TEXT", "empty": "TEXT",
}


def _constraint_keys(ftype, length=200):
    """SQL 类型 → 约束键（VARCHAR 给长度，DECIMAL 给精度/标度，其余无）。"""
    if ftype == "VARCHAR":
        return {"长度": length}
    if ftype == "DECIMAL":
        return {"精度": 18, "标度": 2}
    return {}


def _draft_col(fname, ftype, src, der, note, length=200):
    """统一构造草案列：裸类型 + 独立约束键。"""
    col = {"字段名": fname, "字段类型": ftype, "源列": src, "派生": der, "说明": note}
    col.update(_constraint_keys(ftype, length))
    return col


def _clean_field_name(name, col_pos, used):
    """确定性清洗原始列名 → SQL 合法字段名（I1 修复）。

    非法字符（非中文/字母/数字/下划线，如空格/全角括号）→ 下划线；连续下划线折叠、
    首尾下划线去除；清洗后为空 → 回退「列{列位置+1}」；与已用字段名碰撞 →
    追加 _2/_3… 去重。**源列保持原始列名不变**（load 按源列映射单元格）。
    """
    cleaned = _ILLEGAL_FIELD_RX.sub("_", str(name))
    cleaned = _UNDERSCORE_RX.sub("_", cleaned).strip("_")
    if not cleaned:
        cleaned = f"列{col_pos + 1}"
    base, n = cleaned, 2
    while cleaned in used:
        cleaned = f"{base}_{n}"
        n += 1
    used.add(cleaned)
    return cleaned


def build_draft(sheet, rows, seq_col_idx):
    """由层级行结果生成两张表的列清单（表名/字段名/类型固定，LLM 不得改动）。

    层级表：id + 序号 + 名称列 + 层级级别/父级名称/路径（派生）+ 该级行非空列的并集
    明细表：id + 序号 + 名称列 + 父级名称/路径（派生）+ 全部原始列
    源自原始列名的字段名经 _clean_field_name 确定性清洗为 SQL 合法标识符；
    序号/层级级别/父级名称/路径/id 等 base 固定名不变；源列保持原始列名。
    """
    name_col = sheet["columns"][1]["name"] if len(sheet["columns"]) > 1 else None
    # 层级表非空列并集：需要原始矩阵判定，此处由调用方注入 sheet["_group_cols"]
    extra_cols = sheet.get("_group_cols", [])
    # base 列清单已含的字段名（序号列 + 名称列），_src_cols 跳过，避免重复列（F1）
    base_fields = {sheet["columns"][seq_col_idx]["name"]}
    if name_col:
        base_fields.add(name_col)

    def _base_cols(with_level_parent=True, used=None):
        used = used if used is not None else set()
        # M4：派生固定名先占用 used，再清洗来源列名——名称列恰为「路径」「父级名称」
        # 等派生名时清洗为 路径_2/父级名称_2，防两列同名字段
        used.add("id")
        used.add("序号")
        used.update(("父级名称", "路径"))
        if with_level_parent:
            used.add("层级级别")
        cols = [_draft_col("id", "INT", None, "id", "程序生成主键（自增）"),
                _draft_col("序号", "VARCHAR", sheet["columns"][seq_col_idx]["name"], None,
                           "Excel 序号列原始值", length=20)]
        if name_col:
            fname = _clean_field_name(name_col, 1, used)
            ftype = _TYPE_MAP.get(sheet["fields"].get(name_col, {}).get("type"), "TEXT")
            cols.append(_draft_col(fname, ftype, name_col, None,
                                   "名称列（含层级行与明细行名称）"))
        if with_level_parent:
            cols += [_draft_col("层级级别", "INT", None, "level", "层级深度（1=最高级）"),
                     _draft_col("父级名称", "VARCHAR", None, "parent",
                                "直接父级名称，根级为空", length=200),
                     _draft_col("路径", "VARCHAR", None, "path",
                                "完整路径，如「建设库/支线管道」，/ 分隔", length=500)]
        return cols

    def _src_cols(col_names, used):
        out = []
        for pos, c in enumerate(sheet["columns"]):
            if c["name"] in col_names and c["name"] not in base_fields:
                ftype = _TYPE_MAP.get(sheet["fields"].get(c["name"], {}).get("type"), "TEXT")
                out.append(_draft_col(_clean_field_name(c["name"], pos, used), ftype,
                                      c["name"], None,
                                      sheet["fields"].get(c["name"], {}).get("type", "") + " 列"))
        return out

    groups_used = set()
    groups_cols = _base_cols(used=groups_used)
    detail_used = set()
    detail_cols = _base_cols(with_level_parent=False, used=detail_used)
    detail_used.update(("父级名称", "路径"))
    detail_cols += [_draft_col("父级名称", "VARCHAR", None, "parent", "直接父级名称", length=200),
                    _draft_col("路径", "VARCHAR", None, "path", "完整路径", length=500)]
    sheet_cols = [c["name"] for c in sheet["columns"]]
    detail_cols += _src_cols(sheet_cols, detail_used)
    groups_cols += _src_cols(extra_cols, groups_used)
    # M5：表名清洗——sheet 名含空格/全角括号等非法字符时清洗为 SQL 合法标识符
    # （两表名共用 used 防碰撞，后缀 _groups 保留）
    tables_used = set()
    detail_table = _clean_field_name(sheet["name"], 0, tables_used)
    groups_table = _clean_field_name(detail_table + "_groups", 0, tables_used)
    return {
        "groups_table": groups_table,
        "detail_table": detail_table,
        "groups_columns": groups_cols,
        "detail_columns": detail_cols,
    }


def sum_check(matrix, rows, value_cols, columns=None):
    """程序合计校验（spec §5.4）：上级行数值列 ≈ 全部叶子后代之和 → total，否则 attribute。

    返回 {行号(1-based str): {列名: "total"|"attribute"}}；仅对有值的数值列判定。
    列名由 columns（sheet["columns"] 形如 [{"name": ...}]，按列索引对齐）解析，
    未传或越界时回退为列索引字符串。容差：|v - sum| / max(|sum|, 1) < 0.01 视为合计。
    """
    def _num(v):
        try:
            f = float(v)
            return f
        except (TypeError, ValueError):
            return None

    def _col_name(col):
        # M6：按 col_idx 查名（start_col>0 时列表位置 ≠ 矩阵列索引，
        # 旧实现按列表位置取名会把「数值」错写成数字串）
        if columns:
            for c in columns:
                if c.get("col_idx") == col and c.get("name"):
                    return c["name"]
        return str(col)

    details = [r for r in rows if r["is_detail"]]
    out = {}
    for r in rows:
        if r["is_detail"]:
            continue
        # 全部叶子后代（路径前缀匹配——明细 path 恒为「组路径/自身名」），
        # 非仅直接子级——合计 = 各级明细之和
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
                row_vals[_col_name(col)] = "total"
            else:
                row_vals[_col_name(col)] = "attribute"
        if row_vals:
            out[str(r["row"])] = row_vals
    return out


def _type_signature(col):
    """类型归一化签名：裸类型 + 长度/精度/标度键组合（对齐分析2 模板规范）。

    比较时字段类型与约束键合并判定——LLM 产物为「VARCHAR + 长度=20」独立键格式，
    draft 同格式；类型字符串带内联括号（VARCHAR(20)）时按裸类型比较。
    """
    t = str(col.get("字段类型") or "").split("(")[0].strip()
    if t == "VARCHAR":
        return (t, col.get("长度"))
    if t == "DECIMAL":
        return (t, col.get("精度"), col.get("标度"))
    return (t,)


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
                if hc.get("源列") != wc["源列"] or _type_signature(hc) != _type_signature(wc):
                    errors.append({"severity": "error", "code": "HIER_COL_MISMATCH",
                                   "message": f"{tname}.{wc['字段名']} 与草案不一致（源列/类型固定）", "path": None})
            for extra in set(have) - {c["字段名"] for c in want_cols}:
                errors.append({"severity": "error", "code": "HIER_COL_EXTRA",
                               "message": f"{tname} 多出草案外字段: {extra}", "path": None})
    return errors


def detect_hierarchy(sheet, matrix):
    """入口：sheet 为 _build_sheet 产物（须含 columns/fields/data_range），
    matrix 为原始行矩阵（values_only，含表头行）。非层级返回 None。

    流程：数据区切片 → 找序号列（find_seq_col）→ classify_rows → 行号偏移
    （数据区相对 → Excel 绝对）→ 层级行非空列并集 → build_draft → sum_check
    → 组装 hierarchy 段。seq_col/name_col 键为列名。

    规模护栏：分组行数超过 MAX_HIERARCHY_GROUP_ROWS 时直接判为非层级并返回 None，
    详见该常量注释。
    """
    start = sheet["data_range"]["start_row"]
    data_matrix = matrix[start - 1:]  # 数据区矩阵（不含表头，1-based start_row）
    seq_idx = find_seq_col(sheet["columns"], data_matrix)
    if seq_idx is None:
        return None
    if len(sheet["columns"]) <= 1:
        return None  # 单列表无名称列，不构成层级表（build_draft 亦要求名称列）
    # find_seq_col 返回 columns 列表位置；矩阵索引须经 col_idx 转换
    # （start_col>0 时列表位置 ≠ 矩阵列索引，直接混用会静默丢失层级识别）
    seq_col_ci = sheet["columns"][seq_idx]["col_idx"]
    name_col_ci = sheet["columns"][1]["col_idx"]
    rows = classify_rows(data_matrix, seq_col_ci, name_col_ci)
    if not rows or not any(not r["is_detail"] for r in rows):
        return None  # 全是叶子/无层级行 → 非层级
    # ── 产物规模护栏 ─────────────────────────────────────────────
    # 分组（上级）行数超过上限即判为非层级表，不产出 hierarchy 段。
    # 依据：真层级表的骨架是「一个组挂多条明细」，组数通常个位到百级；
    # 而宽事实表被误判时几乎每行都成了组（BIRD frpm ~9,941 组、schools
    # 12,646 组）。sum_check 对每个组 × 每个数值列逐一判定并全部序列化进
    # structure JSON，整体注入分析 LLM prompt 后达 5.37M tokens
    # （> 模型上限 1,048,576），入库直接失败。
    # 识别启发式无法可靠区分二者（基数、点分段长、组占比均试过重叠），
    # 故以产物规模为硬护栏：宁可漏判超大「伪层级」，也不让入库整链崩掉。
    group_rows = sum(1 for r in rows if not r["is_detail"])
    if group_rows > MAX_HIERARCHY_GROUP_ROWS:
        return None
    # 行号偏移：数据区相对行号 → Excel 绝对行号（sum_check/level_specs 用完整 matrix）
    offset = start - 1
    for r in rows:
        r["row"] += offset
    # 层级行非空列并集（不含序号列/名称列）——build_draft 前置
    group_rowset = {r["row"] - 1 for r in rows if not r["is_detail"]}
    extra = []
    for col in sheet["columns"]:
        ci = col["col_idx"]
        if ci == seq_col_ci or ci == name_col_ci:
            continue
        if any(ci < len(matrix[r]) and not _empty(matrix[r][ci]) for r in group_rowset):
            extra.append(col["name"])
    sheet["_group_cols"] = extra
    draft = build_draft(sheet, rows, seq_idx)  # build_draft 内部用 columns 列表位置查名
    sheet.pop("_group_cols", None)  # 内部装配键不落入结构描述 JSON
    # 数值列排除序号列（层级标识非数值指标，避免「序号: attribute」噪音）
    value_cols = [c["col_idx"] for c in sheet["columns"]
                  if c["col_idx"] != seq_col_ci
                  and sheet["fields"].get(c["name"], {}).get("type") == "number"]
    sc = sum_check(matrix, rows, value_cols, columns=sheet["columns"])
    seq_col_name = sheet["columns"][seq_idx]["name"]
    name_col_name = sheet["columns"][1]["name"]
    patterns = []
    for r in rows:
        p, _ = pattern_of(matrix[r["row"] - 1][seq_col_ci] if seq_col_ci < len(matrix[r["row"] - 1]) else None)
        if p != "EMPTY" and p != "OTHER" and p not in [x["pattern"] for x in patterns]:
            patterns.append({"level": r["level"], "pattern": p,
                             "example": str(matrix[r["row"] - 1][seq_col_ci])})
    return {
        "seq_col": seq_col_name,
        "name_col": name_col_name,
        "level_specs": patterns,
        "rows": rows,
        "draft": draft,
        "sum_check": sc,
    }
