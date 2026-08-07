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

    rows = _read_excel_rows(excel_path)
    stats = {"数据集": dataset, "tables": {}}

    with db_utils.connect(params) as conn, conn.cursor() as cur:
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
        for table in schema["tables"]:
            table_name = table["表名"]
            create_sql = db_utils.qualify_create_sql(table["create_sql"], schema_name)
            cur.execute(f'DROP TABLE IF EXISTS "{schema_name}"."{table_name}"')
            cur.execute(create_sql)
            for stmt in schema.get("索引语句", []):
                cur.execute(db_utils.qualify_index_sql(stmt, schema_name))

            field_order = [c["字段名"] for c in table["columns"]]
            excel_cols = [c["源列"] for c in table["columns"]]
            field_map = {c["源列"]: (c["字段名"], c["字段类型"]) for c in table["columns"]}
            batches = []
            for r in rows:
                adapted = []
                for src, field in zip(excel_cols, field_order):
                    fname, ftype = field_map[src]
                    adapted.append(_adapt_value(r[excel_cols.index(src)], fname, ftype))
                batches.append(adapted)
            if batches:
                placeholders = ",".join(["%s"] * len(batches[0]))
                cur.executemany(
                    f'INSERT INTO "{schema_name}"."{table_name}" ({",".join(f if f.startswith('"') else f'"{f}"' for f in field_order)}) VALUES ({placeholders})',
                    batches,
                )
            cur.execute(f'SELECT COUNT(*) FROM "{schema_name}"."{table_name}"')
            counted = cur.fetchone()[0]
            stats["tables"][table_name] = {"inserted": len(batches), "counted": counted}
            print(f"  表: {table_name}  写入 {len(batches)} 行 / 回读 {counted} 行")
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
