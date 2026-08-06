# -*- coding: utf-8 -*-
"""Excel → SQLite 入库脚本（按 database_schema.json 执行）。

读取 database_schema.json 的 create_sql/索引语句建表建索引，然后按
columns[].源列 从 Excel 读取数据并 INSERT。全部确定性处理，无 LLM。

用法：
  python -m scripts.load_to_db --schema data/knowledge-assets/<数据集名>/database_schema.json --excel <xlsx> --db <output.db>
"""

import argparse
import os
import sqlite3
import sys
from datetime import datetime

import openpyxl

from scripts import common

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


def main(argv=None):
    ap = argparse.ArgumentParser(description="Excel 按 database_schema.json 入库 SQLite")
    ap.add_argument("--schema", required=True, help="database_schema.json 路径")
    ap.add_argument("--excel", required=True, help="Excel 文件路径")
    ap.add_argument("--db", required=True, help="SQLite 输出文件路径")
    args = ap.parse_args(argv)
    load(args.schema, args.excel, args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
