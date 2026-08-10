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
import sqlite3
import sys
from datetime import datetime

import openpyxl

from scripts import common
from scripts import db_utils

# Excel 真实数据起始行（表头在第 4 行，数据从第 5 行起）
DATA_START_ROW = 5


def _adapt_value(v, field_name, field_type):
    """按库字段类型适配 Excel 单元格值。"""
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return None
    if field_type == "VARCHAR" and isinstance(v, (int, float)) and not isinstance(v, bool):
        # 数字年份等转字符串（如 2026 -> "2026"）
        return str(int(v)) if float(v).is_integer() else str(v)
    if field_type in ("DECIMAL", "INT") and not isinstance(v, (int, float)):
        try:
            return float(v) if field_type == "DECIMAL" else int(float(v))
        except ValueError:
            return None
    return v


def _read_excel_rows(excel_path):
    """读 Excel 数据行（表头在第 4 行，数据从第 5 行起）。"""
    wb = openpyxl.load_workbook(excel_path, data_only=True)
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
    try:
        wb = openpyxl.load_workbook(excel_path, data_only=True)
    except Exception:
        # 降级：read_only 跳过图表/扩展对象解析（部分含图表的 xlsx 默认模式会崩）
        wb = openpyxl.load_workbook(excel_path, data_only=True, read_only=True)

    def _is_summary_row(row):
        for v in row:
            if isinstance(v, str):
                s = v.strip()
                if s in ("—", "-") or "合计" in s or "总计" in s or "Grand Total" in s:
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
        for row in ws.iter_rows(min_row=data_start, values_only=True):
            if any(v is not None for v in row):
                data_row_count += 1
                if not _is_summary_row(row):
                    adapted_row = [
                        row[col_map[str(src)]] if str(src) in col_map else None
                        for src in source_cols
                    ]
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

    inserted = 0
    for r in rows:
        adapted = []
        for src, field in zip(excel_cols, field_order):
            fname, ftype = field_map[src]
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


def load_postgres(schema_path, excel_path, dataset, params):
    """多表入库 PostgreSQL：DROP→CREATE→索引→INSERT→回读统计。返回统计 dict。"""
    schema = common.load_json(schema_path)
    schema_name = db_utils.normalize_dataset_id(dataset)
    db_utils.ensure_database(params)

    stats = {"数据集": dataset, "tables": {}}

    with db_utils.connect(params) as conn, conn.cursor() as cur:
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
        for table in schema["tables"]:
            table_name = table["表名"]
            create_sql = db_utils.qualify_create_sql(table["create_sql"], schema_name)
            cur.execute(f'DROP TABLE IF EXISTS "{schema_name}"."{table_name}"')
            cur.execute(create_sql)

            source_cols = [c["源列"] for c in table["columns"]]
            field_order = [c["字段名"] for c in table["columns"]]
            field_map = {c["源列"]: (c["字段名"], c["字段类型"]) for c in table["columns"]}
            rows = _read_table_rows(excel_path, table_name, source_cols)
            batches = []
            for r in rows:
                adapted = []
                for src, field, val in zip(source_cols, field_order, r):
                    fname, ftype = field_map[src]
                    adapted.append(_adapt_value(val, fname, ftype))
                batches.append(adapted)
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
    ap.add_argument("--dataset", help="数据集名（--engine postgres 时必填）")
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
        load_postgres(args.schema, args.excel, args.dataset, params)
    else:
        if not args.db:
            ap.error("--engine sqlite 需要 --db")
        load(args.schema, args.excel, args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
