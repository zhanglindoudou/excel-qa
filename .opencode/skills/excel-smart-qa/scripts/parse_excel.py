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
from datetime import date, datetime

import openpyxl
import pandas as pd

from scripts import common

MAX_PARSE_ENUM_VALUES = 200  # 字段枚举值注入上限(与 render_assets 对齐;全列去重完整,仅截断)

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
    """将单元格值转为 JSON 可序列化形式。"""
    if isinstance(v, (datetime, date)):
        return v.isoformat()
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


def _header_heuristic(matrix):
    """表头行启发式定位：收集「非空单元格数 >= 2、其下有非空数据、且表头特征明显」的候选行。

    表头特征：候选行的非空值中「在下方行中不重复」的比例越高越像表头
    （表头名唯一，数据值会在多行重复）。返回 (selected_0based, candidates_0based_list)。
    多候选时按数据完整性评分选最完整者。
    """

    def _header_likeness(idx):
        """候选行表头特征分：非空值中「下方不重复」的占比（0~1）。"""
        row = matrix[idx]
        nonempty = [c for c in row if not _is_empty(c)]
        if not nonempty:
            return 0.0
        below_vals = {
            _serialize(c)
            for r in matrix[idx + 1:]
            for c in r
            if not _is_empty(c)
        }
        unique_count = sum(
            1 for c in nonempty if _serialize(c) not in below_vals
        )
        return unique_count / len(nonempty)

    candidates = []
    for i, row in enumerate(matrix):
        nonempty = sum(1 for c in row if not _is_empty(c))
        if nonempty < 2:
            continue
        has_data_below = any(
            not _is_empty(c) for r in matrix[i + 1:] for c in r
        )
        if not has_data_below:
            continue
        # 表头特征过滤：候选行的表头特征分须高于 0.5（多数值在下方不重复）
        # 排除「整行都是数据值重复/唯一」的纯数据行
        if _header_likeness(i) <= 0.5:
            continue
        candidates.append(i)
    if not candidates:
        return 0, [0]

    def _data_completeness(idx):
        """候选行数据完整性评分：其下方全部非空单元格总数。

        候选行后方的行（含可能的真实表头行与数据行）整体计入——多候选场景中，
        真实表头后方的数据行非空最多，故完整性最高者胜出。
        """
        total = 0
        for r in matrix[idx + 1:]:
            if not any(not _is_empty(c) for c in r):
                continue  # 空行跳过不中断（表头与数据间可能有空行）
            total += sum(1 for c in r if not _is_empty(c))
        return total

    selected = max(candidates, key=_data_completeness)
    return selected, candidates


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
        fields[col["name"]] = {
            "type": _infer_type(values),
            "samples": [_serialize(v) for v in nonempty_values[:3]],
            "null_rate": round(
                sum(1 for v in values if _is_empty(v)) / len(values), 4
            ) if values else 1.0,
            "unique_count": len({_serialize(v) for v in nonempty_values}),
            "min": min(numeric_values) if numeric_values else None,
            "max": max(numeric_values) if numeric_values else None,
            "枚举值": sorted({_serialize(v) for v in nonempty_values}, key=str)[:MAX_PARSE_ENUM_VALUES]
            if 0 < len({_serialize(v) for v in nonempty_values})
            else None,
        }

    # 数据区域（1-based 坐标）
    start_row = header_idx + 2  # 数据从表头下一行开始
    end_row = start_row + max(last_data_row_idx, 0) if last_data_row_idx >= 0 else start_row

    return {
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
