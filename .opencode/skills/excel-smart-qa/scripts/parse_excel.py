# -*- coding: utf-8 -*-
"""阶段一：Excel 客观结构解析（Task 2）。

仅做客观提取，不推断任何业务含义。输出结构描述 JSON：
{
  "file": {"path", "name"},
  "sheets": [{"name", "header_row", "columns": [{"name", "col_idx"}],
              "data_range": {"start_row", "end_row", "start_col", "end_col"},
              "merged_cells": [[r1,c1,r2,c2], ...],
              "fields": {"<列名>": {"type", "samples", "null_rate", "unique_count", "min", "max", "枚举值"}}}],
  "total_rows": int
}
"""

import argparse
import os
import re
import sys
from collections import Counter
from datetime import date, datetime

import openpyxl
import pandas as pd

from scripts import common
from scripts import hierarchy

MAX_PARSE_ENUM_VALUES = 200  # 字段枚举值注入上限(与 render_assets 对齐;全列去重完整,仅截断)
ENUM_JUDGE_LIMIT = 100  # 枚举判定阈值: 文本字段 unique_count<=100 视为可枚举,否则自由文本
FREE_TEXT_ENUM_PREVIEW = 50  # free_text 字段枚举值示例上限(排序后仅取前 50)

# 无效值识别（通用，不针对任何表）：状态类枚举中语义明确否定的值。
# 仅强否定词族——弱词（关闭/终止/过期等正常终态）不识别，避免误排。
_INVALID_VALUE_WORDS = (
    "取消", "删除", "作废", "失效", "失败", "拒绝", "退货", "撤销", "拒付", "吊销", "注销",
    "canceled", "cancelled", "deleted", "invalid", "failed", "returned",
    "void", "rejected",
)
# 前缀例外：未/非/待/在 开头不算无效（未取消=有效、待审核=处理中、在售=有效）
_INVALID_EXCLUDE_PREFIXES = ("未", "非", "待", "在")

# 状态类列名词族：只有状态语义的列才做无效值识别。
# 背景：备注列的「质量问题退货」命中关键词「退货」被误判为无效值，说明书
# 标注「统计默认排除」导致 LLM 错误过滤——备注/类别等非状态列不得识别。
_STATUS_COLUMN_WORDS = ("状态", "status", "阶段", "phase", "审核", "审批",
                        "生命周期", "lifecycle")


def _is_status_column(col_name: str) -> bool:
    """列名是否属于状态语义（通用词族，不针对任何表）。"""
    low = str(col_name).lower()
    return any(w in low for w in _STATUS_COLUMN_WORDS)


def _is_invalid_value(value) -> bool:
    """值是否属于「无效」语义（状态枚举的通用语言规律）。"""
    s = str(value).strip().lower()
    if not s:
        return False
    if any(s.startswith(p) for p in _INVALID_EXCLUDE_PREFIXES):
        return False
    return any(w in s for w in _INVALID_VALUE_WORDS)

# 允许的清洗规则白名单（Task 3/4 校验共用）
ALLOWED_CLEANING_RULES = {
    "trim",
    "date_format",
    "currency_unify",
    "percent_convert",
    "empty_policy",
    "unit_unify",
    "enum_map",
}

_DATE_RE = re.compile(r"^\d{4}[-/年]\d{1,2}([-/月]\d{1,2}日?)?$")
_NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")


def _is_empty(v):
    """空值判定：None 或空白字符串。"""
    return v is None or (isinstance(v, str) and v.strip() == "")


def _serialize(v):
    """将单元格值转为 JSON 可序列化形式（字符串 strip 首尾空格）。

    与入库 strip（load_to_db._adapt_value）两端统一：'L360M(X52M) ' 与
    'L360M(X52M)' 合并为同一枚举值，避免 = 精确匹配漏数据。
    """
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, str):
        return v.strip()
    return v


def _infer_type(values):
    """字段类型推断：text|number|date|boolean|mixed|empty。"""
    counts = {"empty": 0, "number": 0, "date": 0, "text": 0, "boolean": 0}
    for v in values:
        if v is None or (isinstance(v, str) and v.strip() == ""):
            counts["empty"] += 1
        elif isinstance(v, bool):
            counts["boolean"] += 1
        elif isinstance(v, (datetime, date)):
            counts["date"] += 1
        elif isinstance(v, (int, float)):
            counts["number"] += 1
        else:
            s = str(v).strip()
            if _DATE_RE.match(s):
                counts["date"] += 1
            elif _NUM_RE.fullmatch(s):
                counts["number"] += 1
            else:
                counts["text"] += 1
    nonempty = counts["number"] + counts["date"] + counts["text"] + counts["boolean"]
    if nonempty == 0:
        return "empty"
    for t in ("number", "date", "text", "boolean"):
        if counts[t] == nonempty:
            return t
    return "mixed"


def _is_code_like(values):
    """编码列形态：全部非空值为纯数字串，且存在前导零值（长度>1 且 '0' 开头）。

    编码列以数字存储但语义是标识符（学号/区码/分机号/行政区划码）。判据：
    - ``isdigit()`` 覆盖 int/float→str 与原生数字串；小数（'3.5'）非 isdigit，不误判。
    - 前导零是编码的强特征：真实数值不会以 0 打头。DOC='00'、NCESDist='0691051'
      命中；Enrollment='1200'、AvgScrRead='450' 不命中。
    - 阈值「≥1 个前导零」而非比例：短码列（DOC 2 位）前导零占比可能低但仍是编码。
    """
    strs = [str(v).strip() for v in values if not _is_empty(v)]
    strs = [s for s in strs if s]
    if len(strs) < 2:
        return False
    if not all(s.isdigit() for s in strs):   # 全纯数字（含 Excel 数字转字符串）
        return False
    return any(len(s) > 1 and s[0] == "0" for s in strs)  # 存在前导零


_UNIT_VALUE_RE = re.compile(r"^-?\d+(?:\.\d+)?\s*([^\d.\s]+)$")


def _detect_unit_suffix(values):
    """带单位数值列识别（P0-3）：文本值形如 '30天'/'18.21%'/'500米'。

    规则（宁严勿松，防误判自由文本/编码列）：
    1. 至少 2 个非空值
    2. ≥90% 非空值匹配「数值+单位后缀」形态（^数字[单位]$，如 L485M(X52M)
       以字母开头不匹配）
    3. 后缀一致性：单一后缀覆盖 ≥80% 的匹配值
    返回统一后缀（如 '天'/'%'），不满足返回 None。
    """
    nonempty = [str(v).strip() for v in values if not _is_empty(v)]
    nonempty = [v for v in nonempty if v]
    if len(nonempty) < 2:
        return None
    matched = []
    for v in nonempty:
        m = _UNIT_VALUE_RE.match(v)
        if m:
            matched.append(m.group(1))
    if not matched or len(matched) / len(nonempty) < 0.9:
        return None
    suffix, n = Counter(matched).most_common(1)[0]
    if n / len(matched) >= 0.8:
        return suffix
    return None


def _judge_enum(field_type, unique_count):
    """字段枚举判定：enum|free_text|skip。

    - text 且 unique_count<=100 → enum（可完整枚举）
    - text 且 unique_count>100 → free_text（取值多, 仅示例）
    - 其他类型(number/date/bool 等) → skip（不产出枚举值）
    """
    if field_type == "text":
        return "enum" if unique_count <= ENUM_JUDGE_LIMIT else "free_text"
    return "skip"


def _header_heuristic(matrix):
    """表头行启发式定位：收集「非空单元格数 >= 2、其下有非空数据、且表头特征明显」的候选行。

    表头特征：候选行的非空值中「在下方行中不重复」的比例越高越像表头
    （表头名唯一，数据值会在多行重复）。返回 (selected_0based, candidates_0based_list)。
    多候选时按数据完整性评分选最完整者。

    复杂度：O(rows × cols)，**不是** O(rows²)。三个「下方量」全部用后缀信息
    一次算出，每个单元格只被访问常数次：
      - likeness[i]：后缀值计数（从下往上增量维护的 Counter）
      - completeness[i]：非空格数的后缀和
      - 「下方是否有数据」：等价于 i < last_nonempty_row（最后一个含非空格
        的行号），一个整数即替代原来每行一次的全量 any() 扫描
    旧实现对每个候选行都重建全量下方集合/重扫下方所有行，在 BIRD
    california_schools.schools（17686 行 × 49 列）上单 sheet 即 >200s，
    叠加后超过 ingest 的 600s 硬超时（见 tests::test_header_heuristic_is_linear_time）。

    等价性由 8000 组随机矩阵与 git HEAD 原实现逐一对齐验证（0 差异）。
    """
    n = len(matrix)
    if n == 0:
        return 0, [0]

    # 单次自下而上扫描：likeness 与 completeness 的后缀信息
    below_counts = Counter()   # 严格在当前行之下的值出现次数（_serialize 归一）
    suffix_nonempty = 0        # 严格在当前行之下的非空单元格总数
    likeness = [0.0] * n
    completeness = [0] * n
    row_nonempty = [0] * n     # 各行自己的非空格数
    last_nonempty_row = -1     # 最后一个含非空格的行号（「下方有数据」的判据）

    for idx in range(n - 1, -1, -1):
        likeness[idx] = _likeness_from(matrix[idx], below_counts)
        completeness[idx] = suffix_nonempty
        ne = 0
        for c in matrix[idx]:
            if _is_empty(c):
                continue
            ne += 1
            below_counts[_serialize(c)] += 1
            suffix_nonempty += 1
        row_nonempty[idx] = ne
        if ne >= 1 and last_nonempty_row == -1:
            last_nonempty_row = idx

    candidates = []
    for i in range(n):
        if row_nonempty[i] < 2:
            continue
        # 「其下有非空数据」⇔ 存在 j>i 且 row_nonempty[j]>=1 ⇔ i < last_nonempty_row。
        # 最后一行因此天然被排除（它下方必然无数据）。
        if i >= last_nonempty_row:
            break
        # 表头特征过滤：候选行的表头特征分须高于 0.5（多数值在下方不重复）
        # 排除「整行都是数据值重复/唯一」的纯数据行
        if likeness[i] <= 0.5:
            continue
        candidates.append(i)
    if not candidates:
        return 0, [0]

    # 主序：表头特征分（likeness）——真实表头的值几乎不在下方重复（≈1.0），
    # 半行说明/枚举说明行（如「所属主体: 中石化,中石油…」）likeness 显著更低。
    # 决胜：数据完整性——likeness 相同时（如真实表头与其下方数据行），
    # 靠上的候选包含更多后续数据（含真表头行自身），完整性更高者胜出。
    selected = max(candidates, key=lambda i: (likeness[i], completeness[i]))
    return selected, candidates


def _likeness_from(row, below_counts):
    """候选行表头特征分：非空值中「在下方未出现」的占比（0~1）。

    below_counts 为该行以下区域的值计数（_serialize 归一），命中即为重复。
    与旧的「重建下方集合再判 in」等价，但省去每行一次全量集合构造。
    """
    nonempty = [c for c in row if not _is_empty(c)]
    if not nonempty:
        return 0.0
    unique_count = sum(1 for c in nonempty
                      if _serialize(c) not in below_counts)
    return unique_count / len(nonempty)


def _build_sheet(name, matrix, merged_ranges):
    """由原始行矩阵构建一个 Sheet 的结构描述。"""
    header_idx, header_candidates = _header_heuristic(matrix)
    header_row = matrix[header_idx] if header_idx < len(matrix) else []
    data_rows = matrix[header_idx + 1:] if header_idx + 1 < len(matrix) else []

    # 数据区域列范围（跳过全空行/空列）
    start_col = None
    end_col = None
    last_data_row_idx = -1
    for ri, row in enumerate(data_rows):
        has_data = False
        for ci, c in enumerate(row):
            if not _is_empty(c):
                has_data = True
                start_col = ci if start_col is None else min(start_col, ci)
                end_col = ci if end_col is None else max(end_col, ci)
        if has_data:
            last_data_row_idx = ri
    if start_col is None:
        # 全空数据：以表头非空列定义列范围
        start_col = 0
        end_col = len(header_row) - 1
        last_data_row_idx = -1

    # 列清单
    columns = []
    for ci in range(start_col, end_col + 1):
        raw = header_row[ci] if ci < len(header_row) else None
        col_name = str(raw).strip() if not _is_empty(raw) else f"未命名列{ci + 1}"
        columns.append({"name": col_name, "col_idx": ci})

    # 字段画像
    fields = {}
    for col in columns:
        ci = col["col_idx"]
        values = [row[ci] if ci < len(row) else None for row in data_rows]
        nonempty_values = [v for v in values if not _is_empty(v)]
        numeric_values = [
            float(v)
            for v in nonempty_values
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        ]
        unique_vals = sorted({_serialize(v) for v in nonempty_values}, key=str)
        field_type = _infer_type(values)
        unique_count = len(unique_vals)
        judgement = _judge_enum(field_type, unique_count)
        # P0-3：带单位数值列识别（'30天'/'18.21%'），供说明书标注与 SQL 生成 CAST
        unit_suffix = _detect_unit_suffix(nonempty_values) if field_type == "text" else None
        # 枚举值按判定输出: enum 完整注入(≤100 不触发 200 截断);
        # free_text 排序后取前 50 示例; skip 清空(数字/日期等不再注入截断枚举)
        if judgement == "enum":
            enum_values = unique_vals[:MAX_PARSE_ENUM_VALUES] if unique_vals else None
        elif judgement == "free_text":
            enum_values = unique_vals[:FREE_TEXT_ENUM_PREVIEW]
        else:
            enum_values = []
        fields[col["name"]] = {
            "type": field_type,
            "samples": [_serialize(v) for v in nonempty_values[:3]],
            "null_rate": round(
                sum(1 for v in values if _is_empty(v)) / len(values), 4
            ) if values else 1.0,
            "unique_count": unique_count,
            # 编码列形态（code-column-detection T1）：全纯数字且存在前导零，
            # 供 validate_logical 豁免 number→text 的 TYPE_MISMATCH
            "code_like": _is_code_like(nonempty_values),
            "min": min(numeric_values) if numeric_values else None,
            "max": max(numeric_values) if numeric_values else None,
            "枚举判定": judgement,
            "数值单位": unit_suffix,
            "含空值": any(_is_empty(v) for v in values),
            "枚举值": enum_values,
            # 无效值识别（仅状态类枚举字段有意义）：状态列的否定语义值，
            # 供说明书标注「统计默认排除」与 SQL 生成按标注过滤；
            # 备注/类别等非状态列不做识别（防备注值被误当无效状态过滤）
            "无效值": [v for v in unique_vals if _is_invalid_value(v)]
            if judgement == "enum" and _is_status_column(col["name"]) else [],
        }

    # 数据区域（1-based 坐标）
    start_row = header_idx + 2  # 数据从表头下一行开始
    end_row = start_row + max(last_data_row_idx, 0) if last_data_row_idx >= 0 else start_row

    sheet = {
        "name": name,
        "header_row": header_idx + 1,
        "header_candidates": [c + 1 for c in header_candidates],
        "columns": columns,
        "data_range": {
            "start_row": start_row,
            "end_row": end_row,
            "start_col": start_col + 1,
            "end_col": end_col + 1,
        },
        "merged_cells": [
            [mr.min_row, mr.min_col, mr.max_row, mr.max_col] for mr in merged_ranges
        ],
        "fields": fields,
    }
    # 层级结构识别（spec 2026-08-15-hierarchy-excel-ingest-design.md §5.1）：
    # 非层级表返回 None，不输出 hierarchy 键（向后兼容）
    hier = hierarchy.detect_hierarchy(sheet, matrix)
    if hier:
        sheet["hierarchy"] = hier
    return sheet


def _parse_xlsx(path, file_name=None):
    """.xlsx：openpyxl 读取。优先默认模式；含图表/条件格式导致读取失败时降级 read_only 模式。"""
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
    except Exception:
        # 降级：read_only 跳过图表/扩展对象解析（部分含图表的 xlsx 默认模式会崩）
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    result = {"file": {"path": path, "name": file_name or os.path.basename(path)}, "sheets": [], "total_rows": 0}
    for ws in wb.worksheets:
        matrix = [list(r) for r in ws.iter_rows(values_only=True)]
        if not matrix or not any(not _is_empty(c) for row in matrix for c in row):
            continue  # 空 Sheet 跳过
        # read_only 模式无 merged_cells 属性（不加载合并信息），降级为空列表
        merged = getattr(ws, "merged_cells", None)
        merged_ranges = list(merged.ranges) if merged is not None else []
        sheet = _build_sheet(ws.title, matrix, merged_ranges)
        result["sheets"].append(sheet)
        result["total_rows"] += (
            sheet["data_range"]["end_row"] - sheet["data_range"]["start_row"] + 1
        )
    return result


def _parse_xls(path, file_name=None):
    """.xls：pandas + xlrd 读取（xlrd 2.x 无格式信息，merged_cells 留空）。"""
    result = {"file": {"path": path, "name": file_name or os.path.basename(path)}, "sheets": [], "total_rows": 0}
    sheets = pd.read_excel(path, sheet_name=None, header=None, engine="xlrd")
    for name, df in sheets.items():
        matrix = df.fillna("").values.tolist()
        if not matrix or not any(not _is_empty(c) for row in matrix for c in row):
            continue
        sheet = _build_sheet(str(name), matrix, [])
        result["sheets"].append(sheet)
        result["total_rows"] += (
            sheet["data_range"]["end_row"] - sheet["data_range"]["start_row"] + 1
        )
    return result


def parse(path, original_name=None):
    """入口：校验文件并按扩展名分发。

    original_name：上传时的原始文件名（中文原名）；缺省用路径 basename。
    用于「来源Excel」等展示字段，避免暴露 task_id 内部文件名。
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"文件不存在: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xlsx":
        return _parse_xlsx(path, original_name)
    if ext == ".xls":
        return _parse_xls(path, original_name)
    raise ValueError(f"不支持的格式: {ext or '无扩展名'}（仅支持 .xlsx / .xls）")


def main(argv=None):
    ap = argparse.ArgumentParser(description="阶段一：Excel 客观结构解析")
    ap.add_argument("--input", required=True, help="Excel 文件路径")
    ap.add_argument("--outdir", required=True, help="work 根目录")
    ap.add_argument("--name", required=True,
                    help="数据集内部标识（uuid）——work 目录名；展示名走 --original-name/任务记录 dataset")
    ap.add_argument("--original-name", default=None,
                    help="上传时的原始文件名（中文原名），缺省用输入路径 basename")
    args = ap.parse_args(argv)

    structure = parse(args.input, args.original_name)
    dd = common.DatasetDir(args.outdir, args.name)
    out = dd.work_path("结构描述.json")
    common.save_json(structure, out)
    print(f"结构描述已写入: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
