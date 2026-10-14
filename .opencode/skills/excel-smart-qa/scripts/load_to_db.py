# -*- coding: utf-8 -*-
"""Excel → SQLite/PostgreSQL 入库脚本（按 database_schema.json 执行）。

读取 database_schema.json 的 create_sql/索引语句建表建索引，然后按
columns[].源列 从 Excel 读取数据并 INSERT。全部确定性处理，无 LLM。

用法：
  SQLite:    python -m scripts.load_to_db --schema ... --excel ... --db <output.db>
  PostgreSQL: python -m scripts.load_to_db --schema ... --excel ... --engine postgres --dataset <name> [--host ...]
"""

import argparse
import os
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime

import openpyxl

from scripts import common
from scripts import db_utils

# Excel 真实数据起始行（表头在第 4 行，数据从第 5 行起）
DATA_START_ROW = 5

# 前导数字提取：'30度'/'10万'/'35天'/'3千米'/'2.5倍' → 30/10/35/3/2.5。
# 与 gold 无类型 sqlite 语义一致（'X单位' 取前导数字参与比较/运算）。
_LEADING_NUMBER = re.compile(r"^\s*(-?\d+(?:\.\d+)?)")

# unit-normalize-consistency: 折算规则以 scripts/unit_norm.py 为唯一事实源，
# 与建表(render_assets)共享，杜绝两侧口径漂移。


def _unit_normalize_enabled():
    """回滚开关：QA_UNIT_NORMALIZE_ON_LOAD != '0' 时启用入库折算（默认开）。"""
    import os as _os
    return _os.environ.get("QA_UNIT_NORMALIZE_ON_LOAD", "1") != "0"


def _maybe_unit_scale(v):
    """若 v 是 '数字+可折算单位(%/万/亿)' 且折算开关开启，返回折算后的 float，否则 None。"""
    if not _unit_normalize_enabled():
        return None
    from scripts.unit_norm import fold_value
    return fold_value(v)


def _foldable_columns(cols, rows):
    """整列扫描：返回「全部非空值都能被已知单位折算」的源列集合。

    入库前对内存中的 rows 过一遍（rows 已整体载入，非逐格黑盒），判定哪些列是
    「带单位但同量纲可统一」的列——例如面积列混有 平方米/公顷/万亩，只要每格都能
    折成基准平方米，就整列转数值。含任一不可折算值的列不入选，避免脏数据误折。
    仅统计字符串值；已是数值的列由原类型处理，无需在此判。
    """
    fc = set()
    for ci in range(len(cols)):
        vals = [r[ci] for r in rows if ci < len(r) and r[ci] is not None
                and str(r[ci]).strip() != ""]
        if not vals:
            continue
        # 只把「全是带单位字符串且全部可折」的列纳入；纯数值列交给原类型逻辑
        all_str = all(isinstance(v, str) for v in vals)
        if all_str and all(_maybe_unit_scale(v) is not None for v in vals):
            fc.add(cols[ci])
    return fc



def _adapt_value(v, field_name, field_type):
    """按库字段类型适配 Excel 单元格值。

    类型匹配用前缀（startswith）而非精确相等：draft 生成的字段类型带长度/精度
    （VARCHAR(20)、DECIMAL(18,2)），精确匹配会漏掉——数字序号原样 int 插
    varchar 列触发 PG 类型错误（psycopg v3 强类型参数）、文本不 strip 致
    =/LIKE 过滤失真、文本数值进 DECIMAL 列不转数值。裸类型（VARCHAR/DECIMAL）
    行为与原来完全一致。
    """
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return None
    if field_type.startswith("VARCHAR") and isinstance(v, str):
        # 文本值 strip 首尾空格（对齐已 strip 的枚举值，精确匹配不漏数据）
        return v.strip()
    if field_type.startswith("VARCHAR") and isinstance(v, (int, float)) and not isinstance(v, bool):
        # 数字年份等转字符串（如 2026 -> "2026"；数字序号 -> "1"）
        return str(int(v)) if float(v).is_integer() else str(v)
    if (field_type.startswith("DECIMAL") or field_type.startswith("NUMERIC")
            or field_type == "INT") and not isinstance(v, (int, float)):
        # 先尝试单位折算（%/万/亿 → 标准绝对口径），命中即返回数值。
        scaled = _maybe_unit_scale(v)
        if scaled is not None:
            return scaled
        try:
            if field_type == "INT":
                return int(float(v))
            return float(v)
        except (ValueError, TypeError):
            # 带单位字符串（'30度'/'35天'）：提取前导数字，
            # 与 gold 无类型 sqlite 的隐式转换一致；无前导数字仍 None。
            m = _LEADING_NUMBER.match(str(v))
            if m:
                num = float(m.group(1))
                if field_type == "INT":
                    return int(num)
                return num
            return None
    return v


class _XlsSheet:
    """xlrd 读取 .xls 的 sheet 视图，模拟 openpyxl Worksheet 的少量接口。"""

    def __init__(self, sheet):
        self._sheet = sheet
        self.max_row = sheet.nrows
        self.title = sheet.name

    def iter_rows(self, min_row=1, max_row=None, values_only=False):
        end = self.max_row
        if max_row is not None:
            end = min(max_row, end)
        for i in range(max(min_row, 1) - 1, end):
            yield tuple(self._sheet.row_values(i))


class _XlsWorkbook:
    """xlrd 读取 .xls 的 workbook 视图，模拟 openpyxl 的少量接口。"""

    def __init__(self, path):
        import xlrd
        self._book = xlrd.open_workbook(path)
        self._sheets = [_XlsSheet(self._book.sheet_by_index(i))
                        for i in range(self._book.nsheets)]
        self.sheetnames = [s.title for s in self._sheets]
        self.active = self._sheets[0]

    def __getitem__(self, name):
        for s in self._sheets:
            if s.title == name:
                return s
        raise KeyError(name)


def _load_workbook(excel_path):
    """.xlsx 用 openpyxl（含 read_only 降级）；.xls 旧格式用 xlrd 兼容视图。"""
    if excel_path.lower().endswith(".xls") and not excel_path.lower().endswith(".xlsx"):
        return _XlsWorkbook(excel_path)
    try:
        return openpyxl.load_workbook(excel_path, data_only=True)
    except Exception:
        return openpyxl.load_workbook(excel_path, data_only=True, read_only=True)


def _read_excel_rows(excel_path):
    """读 Excel 数据行（表头在第 4 行，数据从第 5 行起）。"""
    wb = _load_workbook(excel_path)
    ws = wb.active
    return [r for r in ws.iter_rows(min_row=DATA_START_ROW, values_only=True)
            if any(v is not None for v in r)]


def _find_header_row(ws, source_cols, max_scan=10):
    """扫描前 max_scan 行，找到包含最多 source_cols 名的行作为表头。

    返回 1-based 行号；至少匹配半数以上 source_cols 才视为找到。
    任何异常都返回 None（触发回退路径）。
    用 iter_rows 而非 ws[row_idx]，兼容 read_only 模式（ReadOnlyWorksheet
    不支持单元格随机访问）。"""
    try:
        source_set = set(str(c) for c in source_cols)
        best_row = None
        best_count = 0
        max_row = ws.max_row or 1
        scan_limit = min(max_row, max_scan)
        for row_idx, row in enumerate(
            ws.iter_rows(min_row=1, max_row=scan_limit, values_only=True), start=1
        ):
            row_vals = {str(v) for v in row if v is not None}
            matches = len(source_set & row_vals)
            if matches > best_count:
                best_count = matches
                best_row = row_idx
        if best_row is not None and best_count >= len(source_cols) / 2:
            return best_row
    except Exception:
        pass
    return None


def _read_table_rows(excel_path, sheet_name, source_cols):
    """从 Excel 读表数据（列按源列名映射），支持表名≠sheet 名。

    定位策略：
    1. 优先同名 Sheet（保证多 Sheet 场景每表读自己的数据）
    2. 遍历所有 Sheet 收集候选，按以下优先级选最优：
       a. 源列覆盖最全（匹配到的源列数最多，_find_header_row 已保证 ≥ 半数）
       b. 平手时行数少的优先（汇总/维度表通常行数少，避免英文表名被明细表抢走）
    3. 无任何匹配才报错

    返回行列表中每行的值顺序 = source_cols 顺序。

    汇总行剔除：单元格文本含「合计/总计/Grand Total」或为「—」的行视为展示性
    汇总行，跳过不入库（明细表不应混入汇总行，避免分省/分组查询被污染）。
    """
    wb = _load_workbook(excel_path)

    def _is_summary_row(row):
        # 只剔除「明确带合计语义」的行：单元格含 合计/总计/小计/Grand Total。
        # 不再因纯占位符 "-" / "—" 剔整行——这类符号在明细表里表达「该字段无值」
        # （如 BIRD superhero.full_name 有 125 个 '-'），与展示性汇总行性质不同。
        # 旧实现把 "-"/"—" 也列入剔除条件，导致任一列填占位符即整行静默丢失，
        # superhero 入库丢 17% 明细行，下游所有统计口径被污染且不报错。
        for v in row:
            if isinstance(v, str) and any(k in v for k in ("合计", "总计", "小计", "Grand Total")):
                return True
        return False

    def _read_by_header(ws):
        """返回 (rows, matched_col_count, data_row_count) 或 None。"""
        header_row_idx = _find_header_row(ws, source_cols)
        if header_row_idx is None:
            return None
        header_row = next(
            ws.iter_rows(min_row=header_row_idx, max_row=header_row_idx, values_only=True),
            (),
        )
        col_map = {}
        for col_idx, val in enumerate(header_row):
            if val in source_cols:
                col_map[str(val)] = col_idx
        data_start = header_row_idx + 1
        all_rows = []
        data_row_count = 0
        last_vals = {}  # 合并单元格向下填充：空值沿用上一行同源列的值
        for row in ws.iter_rows(min_row=data_start, values_only=True):
            # 原始行（填充前）有效值数 < 2 → 装饰/注释行（如"注：…"说明行），跳过
            # 真实数据行至少有"分组列+数值列"多个值；合并单元格行也有省份+数值
            raw_nonempty = sum(
                1 for key in (str(s) for s in source_cols)
                if key in col_map
                and row[col_map[key]] is not None
                and not (isinstance(row[col_map[key]], str) and not row[col_map[key]].strip())
            )
            if raw_nonempty < 2:
                continue
            data_row_count += 1
            if not _is_summary_row(row):
                adapted_row = []
                for src in source_cols:
                    key = str(src)
                    v = row[col_map[key]] if key in col_map else None
                    if v is None or (isinstance(v, str) and v.strip() == ""):
                        v = last_vals.get(key)  # 继承上方分组值（如合并单元格地区列）
                    else:
                        last_vals[key] = v
                    adapted_row.append(v)
                all_rows.append(adapted_row)
        return (all_rows, len(col_map), data_row_count)

    # 1. 优先同名 Sheet
    if sheet_name in wb.sheetnames:
        result = _read_by_header(wb[sheet_name])
        if result is not None:
            return result[0]

    # 2. 遍历所有 Sheet，收集候选
    candidates = []
    for name in wb.sheetnames:
        result = _read_by_header(wb[name])
        if result is not None:
            rows, matched, data_rows = result
            candidates.append((matched, -data_rows, rows))

    if not candidates:
        raise ValueError(
            f"无法在 Excel 任何 Sheet 的表头中找到表「{sheet_name}」的源列 {source_cols}，"
            "请检查源列名与 Excel 表头是否一致"
        )

    # 3. 最优：源列匹配最多 → 行数最少（负值所以 sort(reverse=True) 字典序正确）
    candidates.sort(reverse=True)
    return candidates[0][2]


def _read_hierarchy_table_rows(excel_path, sheet_name, hierarchy, table_kind, columns):
    """层级表/明细表专用读取：按 hierarchy.rows 行号分流。

    table_kind: "groups" | "detail"。
    返回 rows_by_field：{字段名: [值, ...]}（仅非派生列，按行序）。
    表头行 = data_start_row - 2（0-based；data_start_row = 结构描述 data_range.start_row，
    1-based 数据起始行，其上一行即表头）。旧 schema 无 data_start_row 时回退
    rows[0]["row"] - 2（假设首条存活行即数据起始行，I2 修复前行为）。
    列映射按表头单元格文本匹配源列名。

    与 _read_table_rows 不同：层级表的行号来自 hierarchy.rows（parse 时确定），
    不依赖 header 扫描；派生列（id/level/parent/path）完全由层级行信息填充，
    非派生列按字段名从 rows_by_field 取（按行序对齐，与列定义顺序无关）。
    """
    wb = _load_workbook(excel_path)
    if sheet_name not in wb.sheetnames:
        raise ValueError(
            f"层级表 sheet「{sheet_name}」在 Excel 中不存在（可用: {list(wb.sheetnames)}）"
        )
    ws = wb[sheet_name]
    matrix = [list(r) for r in ws.iter_rows(values_only=True)]
    drs = hierarchy.get("data_start_row")
    if drs:
        header_row_idx = drs - 2
    else:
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


def load(schema_path, excel_path, db_path):
    schema = common.load_json(schema_path)
    if len(schema["tables"]) != 1:
        raise ValueError(f"当前支持单表入库，发现 {len(schema['tables'])} 张表")
    table = schema["tables"][0]
    table_name = table["表名"]

    if os.path.exists(db_path):
        os.remove(db_path)
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # 1. 建表
    cur.execute(table["create_sql"])
    # 2. 建索引
    for stmt in schema.get("索引语句", []):
        cur.execute(stmt)

    # 3. 读 Excel 数据（按源列映射）
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    ws = wb.active
    rows = [r for r in ws.iter_rows(min_row=DATA_START_ROW, values_only=True)
            if any(v is not None for v in r)]

    field_map = {c["源列"]: (c["字段名"], c["字段类型"]) for c in table["columns"]}
    field_order = [c["字段名"] for c in table["columns"]]
    excel_cols = [c["源列"] for c in table["columns"]]  # Excel 列顺序即 schema 源列顺序

    # unit-normalize：整列扫描，把「全部非空值都可折算」的带单位列（如混单位的面积列）
    # 强制按数值口径入库——即使 draft 声明为 VARCHAR，也折成基准值存 DECIMAL。
    foldable = _foldable_columns(excel_cols, rows)

    inserted = 0
    for r in rows:
        adapted = []
        for src, field in zip(excel_cols, field_order):
            fname, ftype = field_map[src]
            if src in foldable:
                ftype = "DECIMAL"
            adapted.append(_adapt_value(r[excel_cols.index(src)], fname, ftype))
        placeholders = ",".join(["?"] * len(adapted))
        cur.execute(
            f"INSERT INTO {table_name} ({','.join(field_order)}) VALUES ({placeholders})",
            adapted,
        )
        inserted += 1
    conn.commit()

    # 4. 统计
    cur.execute(f"SELECT COUNT(*) FROM {table_name}")
    total = cur.fetchone()[0]
    cur.execute(f"SELECT SUM(import_volume) FROM {table_name}")
    total_vol = cur.fetchone()[0]
    conn.close()

    print(f"入库完成: {db_path}")
    print(f"  表: {table_name}")
    print(f"  写入 {inserted} 行 / 回读 {total} 行")
    print(f"  总进口量: {total_vol:.2f} 亿方")
    return db_path


def _auto_detect_unpivot(table_def, excel_path):
    """自动检测透视表：当多个 columns 指向同一源列 + Excel 表头含年份列时，
    自动生成 unpivot 指令（LLM 未生成时的兜底）。

    返回 unpivot dict 或 None。
    """
    # 1. 检查是否存在重复的源列映射（多个字段指向同一 Excel 列）
    source_cols = [c.get("源列", "") for c in table_def.get("columns", [])]
    dupes = {s for s, cnt in Counter(source_cols).items() if cnt >= 2 and s}
    if not dupes:
        return None

    # 2. 这个重复源列的值应该看起来像年份
    dup_src = list(dupes)[0]
    try:
        int(dup_src)
    except ValueError:
        return None  # 不是年份列头，不做自动展开

    # 3. 读 Excel 找年份列
    year_columns = _detect_year_columns(excel_path)
    if not year_columns or len(year_columns) < 2:
        return None

    # 4. 找出哪些 column 是 key（非年份/非数值字段）
    dup_fields = {c["字段名"] for c in table_def["columns"] if c.get("源列") == dup_src}
    key_cols = []
    for c in table_def["columns"]:
        if c["字段名"] not in dup_fields:
            key_cols.append({"源列": c["源列"], "字段名": c["字段名"]})

    if not key_cols:
        return None

    # year_field 和 value_field — 从重复字段中区分
    year_field = None
    value_field = None
    for fname in dup_fields:
        col_def = next((c for c in table_def["columns"] if c["字段名"] == fname), {})
        ftype = col_def.get("字段类型", "VARCHAR")
        if ftype == "INT":
            year_field = fname
        elif ftype in ("DECIMAL", "NUMERIC", "FLOAT", "DOUBLE"):
            value_field = fname

    if not year_field:
        year_field = next((f for f in dup_fields if "year" in f.lower()), None)
    if not value_field:
        value_field = next((f for f in dup_fields if f != year_field), None)

    if not year_field or not value_field:
        return None

    return {
        "year_columns": year_columns,
        "year_field": year_field,
        "value_field": value_field,
        "key_columns": key_cols,
    }


def _detect_year_columns(excel_path):
    """从 Excel 第一行检测年份列（1900-2100 的整数列头）。"""
    try:
        wb = openpyxl.load_workbook(excel_path, data_only=True, read_only=True)
    except Exception:
        try:
            wb = openpyxl.load_workbook(excel_path, data_only=True)
        except Exception:
            return []

    # 在所有 sheet 中搜索年份列头
    for name in wb.sheetnames:
        ws = wb[name]
        for row in ws.iter_rows(min_row=1, max_row=min(5, ws.max_row or 1), values_only=True):
            years = []
            for v in row:
                if v is not None:
                    try:
                        y = int(str(v))
                        if 1900 <= y <= 2100:
                            years.append(str(v))
                    except (ValueError, TypeError):
                        pass
            if len(years) >= 2:
                return years
    return []


def _unpivot_rows(excel_path, table_name, table_def):
    """透视表展开：将宽表（年份列头）展开为长表（一行一年）。

    table_def 中需包含 unpivot 指令：
    {
      "unpivot": {
        "year_columns": ["2023","2024",...],
        "year_field": "year",
        "value_field": "demand_value",
        "key_columns": [{"源列": "序号", "字段名": "region_id"}, ...]
      },
      "columns": [...]
    }

    返回 (rows, field_order, field_map)
    """
    unpivot = table_def["unpivot"]
    year_columns = [str(y) for y in unpivot["year_columns"]]
    year_field = unpivot["year_field"]
    value_field = unpivot["value_field"]
    key_cols = unpivot["key_columns"]  # [{"源列": "...", "字段名": "..."}, ...]

    # columns 中获取字段类型
    col_defs = {c["字段名"]: c for c in table_def.get("columns", [])}

    # 最终字段顺序：key 列 + year + value
    field_order = [k["字段名"] for k in key_cols] + [year_field, value_field]

    # 读 Excel
    try:
        wb = openpyxl.load_workbook(excel_path, data_only=True)
    except Exception:
        wb = openpyxl.load_workbook(excel_path, data_only=True, read_only=True)

    # 找到包含年份列头的 Sheet 和表头行
    year_set = set(year_columns)
    target_ws = None
    header_row_idx = None
    for name in wb.sheetnames:
        ws = wb[name]
        for row_idx, row in enumerate(
            ws.iter_rows(min_row=1, max_row=min(10, ws.max_row or 1), values_only=True), start=1
        ):
            row_vals = {str(v) for v in row if v is not None}
            if len(row_vals & year_set) >= 2:
                target_ws = ws
                header_row_idx = row_idx
                break
        if target_ws:
            break

    if target_ws is None:
        target_ws = wb.active
        all_key_src = [k["源列"] for k in key_cols]
        header_row_idx = _find_header_row(target_ws, all_key_src + year_columns) or 1

    # 构建 header → col_index 映射
    header_row = list(next(
        target_ws.iter_rows(min_row=header_row_idx, max_row=header_row_idx, values_only=True),
        (),
    ))
    col_index = {}
    for i, v in enumerate(header_row):
        if v is not None:
            col_index[str(v)] = i

    # 检查是否找到年份列
    found_years = [y for y in year_columns if y in col_index]
    if not found_years:
        raise ValueError(
            f"表「{table_name}」需要 unpivot 展开，但在 Excel 中未找到年份列 {year_columns[:5]}..."
        )

    # 逐行展开
    data_start = header_row_idx + 1
    rows = []
    for row in target_ws.iter_rows(min_row=data_start, values_only=True):
        if not any(v is not None for v in row):
            continue
        # 跳过汇总行
        if any(isinstance(v, str) and ("合计" in v or "总计" in v) for v in row):
            continue

        # 提取 key 列的值
        key_vals = []
        skip = False
        for k in key_cols:
            idx = col_index.get(k["源列"])
            if idx is None or idx >= len(row):
                skip = True
                break
            key_vals.append(row[idx])
        if skip:
            continue

        # 每个年份展开一行
        for year_col in found_years:
            yidx = col_index[year_col]
            if yidx >= len(row):
                continue
            val = row[yidx]
            if val is None:
                continue
            # 年份值
            try:
                year_val = int(year_col)
            except ValueError:
                year_val = year_col

            # 适配类型组装一行
            adapted = []
            for i, k in enumerate(key_cols):
                fname = k["字段名"]
                ftype = col_defs.get(fname, {}).get("字段类型", "VARCHAR")
                adapted.append(_adapt_value(key_vals[i], fname, ftype))
            adapted.append(_adapt_value(year_val, year_field, "INT"))
            adapted.append(_adapt_value(val, value_field,
                          col_defs.get(value_field, {}).get("字段类型", "DECIMAL")))
            rows.append(adapted)

    return rows, field_order, None


def _promote_column_type(create_sql, col_name, new_type="DECIMAL(24,4)"):
    """把 CREATE TABLE 中指定列的类型改写为 new_type（用于把可折单位 VARCHAR 列转数值）。

    仅替换该列定义里的类型 token，保留 NOT NULL/PRIMARY KEY 等其它约束。未匹配返回原串。
    """
    esc = re.escape(col_name)
    # 匹配 `"col" <TYPE...>`：捕获列名与其后的类型串（到逗号/约束关键字前）
    pattern = re.compile(
        r'("' + esc + r'")\s+[A-Za-z]+(?:\s*\([^)]*\))?',
        re.IGNORECASE,
    )
    return pattern.sub(lambda m: f'{m.group(1)} {new_type}', create_sql, count=1)


def _widen_varchar_columns(create_sql, field_order, batches):
    """按实际数据最大长度加宽过窄的 VARCHAR 列，防 'value too long' 整表入库中止。

    LLM 在分析2 里声明的 VARCHAR 长度可能小于真实值长（如 id 'item_software_4_43'
    长 18 却声明 VARCHAR(16)）。载入前扫描各列实际字符串最大长度，若超过声明则把该列
    改写为足够宽的长度。仅处理显式 VARCHAR(n) 且 n < 实际最大长度的列；非字符串值
    （None/int/float）不参与长度计算；未超者原样保留。
    """
    # 每列实际最大字符串长度
    max_len = {}
    for idx, fname in enumerate(field_order):
        m = 0
        for row in batches:
            if idx < len(row) and isinstance(row[idx], str):
                m = max(m, len(row[idx]))
        if m > 0:
            max_len[fname] = m
    if not max_len:
        return create_sql
    out = create_sql
    for fname, actual in max_len.items():
        esc = re.escape(fname)
        col_pat = re.compile(r'("' + esc + r'"\s+VARCHAR\s*\(\s*(\d+)\s*\))', re.IGNORECASE)
        mo = col_pat.search(out)
        if not mo:
            continue
        declared = int(mo.group(2))
        if actual > declared:
            out = col_pat.sub(f'"{fname}" VARCHAR({actual})', out, count=1)
    return out


def _strip_column_constraint(create_sql, col_name):
    """从 CREATE TABLE 语句中移除指定列的列级 PRIMARY KEY / UNIQUE 约束。

    列定义形如 `pipeline_name VARCHAR(100) PRIMARY KEY`、`name VARCHAR(50) UNIQUE`，
    替换为去掉尾部约束关键字的版本。未匹配到（约束已不存在）时原样返回。
    """
    esc = re.escape(col_name)
    pattern = re.compile(
        r'("?' + esc + r'"?\s+[^,]+?)\s+(PRIMARY KEY|UNIQUE)(?=\s*,|\s*\)|\s*$)',
        re.IGNORECASE,
    )
    return pattern.sub(r"\1", create_sql)


def _demote_nonunique_constraints(create_sql, table, field_order, batches):
    """主键/UNIQUE 列在数据中不唯一时，从建表 SQL 回退该约束。

    背景：LLM 生成 schema 常把名称类列标为主键（如「管线名称」），真实数据
    可能同一名称多段重复（如同一管道多段记录），INSERT 触发 duplicate key
    导致整批入库中止。回退后列定义保留，仅去掉 PRIMARY KEY/UNIQUE。

    判定规则：
    - 只检查 schema 中 主键=true 或 索引=unique 的列
    - 主键列（隐式 NOT NULL）：存在 NULL 值或重复值即回退
    - UNIQUE 列：仅重复值回退（PG 中 UNIQUE 允许多个 NULL）
    - 任一行触发即回退该列约束

    Args:
        create_sql: 原始 CREATE TABLE 语句（已 qualify）
        table: 表定义（含 columns）
        field_order: 字段顺序（与 batches 行对齐）
        batches: 待插入数据行

    Returns:
        str: 回退后的 create_sql（无约束冲突时原样返回）
    """
    constrained = [
        c["字段名"] for c in table.get("columns", [])
        if c.get("主键") or c.get("索引") == "unique"
    ]
    demoted = False
    for col in constrained:
        if col not in field_order:
            continue
        idx = field_order.index(col)
        is_pk = bool(next(
            (c.get("主键") for c in table.get("columns", [])
             if c.get("字段名") == col), False))
        seen = set()
        for row in batches:
            v = row[idx]
            if v is None:
                # 主键隐式 NOT NULL：NULL 值必致 INSERT 失败，直接回退
                if is_pk:
                    create_sql = _strip_column_constraint(create_sql, col)
                    demoted = True
                    break
                continue
            if v in seen:
                create_sql = _strip_column_constraint(create_sql, col)
                demoted = True
                break
            seen.add(v)
    if demoted:
        print("  警告: 约束列存在重复/NULL 数据，已回退建表约束（PRIMARY KEY/UNIQUE）")
    return create_sql


def load_postgres(schema_path, excel_path, dataset, params, dataset_name=None):
    """多表入库 PostgreSQL：DROP→CREATE→索引→INSERT→回读统计。返回统计 dict。

    支持 unpivot：当 table 定义中包含 unpivot 指令时，自动将宽表展开为长表。
    dataset: 数据集内部标识（uuid）——schema 名直接用它（不再 normalize，
    数字开头 uuid 若 normalize 会加 ds_ 前缀，与删除方不一致导致漏删）。
    dataset_name: 中文展示名，仅写入 load-stats.json 的「数据集」字段（缺省用 dataset）。
    """
    schema = common.load_json(schema_path)
    schema_name = dataset
    db_utils.ensure_database(params)

    stats = {"数据集": dataset_name or dataset, "tables": {}}

    with db_utils.connect(params) as conn, conn.cursor() as cur:
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
        for table in schema["tables"]:
            table_name = table["表名"]
            create_sql = db_utils.qualify_create_sql(table["create_sql"], schema_name)

            # ── 层级表分流路径（schema 含 hierarchy 段时，两表按 hierarchy.rows
            #    行号分流装载：层级表=非明细行，明细表=明细行）──
            # I3 多层级：hierarchy 为列表（每层级 sheet 一元素）；旧单对象 schema
            # 包装为单元素列表兼容。table_name 命中某元素的两表名即用该元素分流。
            hierarchies = schema.get("hierarchy")
            if isinstance(hierarchies, dict):
                hierarchies = [hierarchies]
            hier_el = None
            for h in hierarchies or []:
                if table_name in (h.get("groups_table"), h.get("detail_table")):
                    hier_el = h
                    break
            if hier_el is not None:
                kind = "groups" if table_name == hier_el["groups_table"] else "detail"
                rows_by_field = _read_hierarchy_table_rows(
                    excel_path, hier_el["sheet"], hier_el, kind, table["columns"])
                batches = []
                for r in hier_el["rows"]:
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
                            adapted.append(_adapt_value(
                                vals[len(batches)], col["字段名"], col["字段类型"]))
                        else:
                            raise ValueError(f"层级表未知列: {col['字段名']}")
                    batches.append(adapted)
                field_order = [c["字段名"] for c in table["columns"]]
            else:
                # ── 透视表展开路径（仅当 schema 显式指定 unpivot 时触发）──
                unpivot = table.get("unpivot")
                if unpivot:
                    print(f"  表: {table_name}  按 unpivot 指令展开中...")
                    table["unpivot"] = unpivot
                    rows, field_order, _ = _unpivot_rows(
                        excel_path, table_name, table
                    )
                    batches = rows
                else:
                    # ── 普通表路径（原有逻辑）──
                    source_cols = [c["源列"] for c in table["columns"]]
                    field_order = [c["字段名"] for c in table["columns"]]
                    field_map = {c["源列"]: (c["字段名"], c["字段类型"]) for c in table["columns"]}
                    rows = _read_table_rows(excel_path, table_name, source_cols)
                    # unit-normalize：整列扫描，把全部非空值都可折算的带单位列强制转数值口径。
                    foldable = _foldable_columns(source_cols, rows)
                    if foldable:
                        for src in foldable:
                            fname = field_map[src][0]
                            create_sql = _promote_column_type(create_sql, fname)
                    batches = []
                    for r in rows:
                        adapted = []
                        for src, field, val in zip(source_cols, field_order, r):
                            fname, ftype = field_map[src]
                            if src in foldable:
                                ftype = "DECIMAL"
                            adapted.append(_adapt_value(val, fname, ftype))
                        batches.append(adapted)

            # VARCHAR 加宽：实际值超过 LLM 声明长度时按真实长度放宽（防 value too long 中止）
            create_sql = _widen_varchar_columns(create_sql, field_order, batches)

            # 约束降级：主键/UNIQUE 列数据不唯一时回退（防 duplicate key 整批中止）
            create_sql = _demote_nonunique_constraints(
                create_sql, table, field_order, batches)

            cur.execute(f'DROP TABLE IF EXISTS "{schema_name}"."{table_name}"')
            cur.execute(create_sql)

            if batches:
                placeholders = ",".join(["%s"] * len(batches[0]))
                quoted_fields = ",".join(
                    f if f.startswith('"') else f'"{f}"' for f in field_order
                )
                cur.executemany(
                    f'INSERT INTO "{schema_name}"."{table_name}" ({quoted_fields}) VALUES ({placeholders})',
                    batches,
                )
            cur.execute(f'SELECT COUNT(*) FROM "{schema_name}"."{table_name}"')
            counted = cur.fetchone()[0]
            stats["tables"][table_name] = {"inserted": len(batches), "counted": counted}
            print(f"  表: {table_name}  写入 {len(batches)} 行 / 回读 {counted} 行")
        for stmt in schema.get("索引语句", []):
            cur.execute(db_utils.qualify_index_sql(stmt, schema_name))
        conn.commit()

    stats_path = os.path.join(os.path.dirname(schema_path), "load-stats.json")
    common.save_json(stats, stats_path)
    print(f"入库完成: {params['database']}.{schema_name}  {len(schema['tables'])} 张表")
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description="Excel 按 database_schema.json 入库 SQLite/PostgreSQL")
    ap.add_argument("--schema", required=True, help="database_schema.json 路径")
    ap.add_argument("--excel", required=True, help="Excel 文件路径")
    ap.add_argument("--db", help="SQLite 输出文件路径（--engine sqlite 时必填）")
    ap.add_argument("--engine", choices=["sqlite", "postgres"], default="sqlite")
    ap.add_argument("--dataset", help="数据集内部标识（uuid，--engine postgres 时必填）")
    ap.add_argument("--dataset-name", help="数据集展示名（中文名，仅写入 load-stats.json；缺省用 --dataset）")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--maintenance-db", help="PostgreSQL 维护库（默认 postgres）")
    ap.add_argument("--host", help="PostgreSQL host（默认 PGHOST 或 localhost）")
    ap.add_argument("--port", help="PostgreSQL port（默认 PGPORT 或 5432）")
    ap.add_argument("--user", help="PostgreSQL user（默认 PGUSER 或 postgres）")
    ap.add_argument("--password", help="PostgreSQL password（默认 PGPASSWORD）")
    args = ap.parse_args(argv)
    if args.engine == "postgres":
        if not args.dataset:
            ap.error("--engine postgres 需要 --dataset")
        params = db_utils.postgres_params(args)
        load_postgres(args.schema, args.excel, args.dataset, params,
                      dataset_name=args.dataset_name)
    else:
        if not args.db:
            ap.error("--engine sqlite 需要 --db")
        load(args.schema, args.excel, args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
