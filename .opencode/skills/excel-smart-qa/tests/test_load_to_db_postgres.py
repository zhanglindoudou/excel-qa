# -*- coding: utf-8 -*-
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import db_utils, load_to_db

TWO_TABLE_SCHEMA = {
    "tables": [
        {
            "表名": "管道里程明细",
            "create_sql": "CREATE TABLE IF NOT EXISTS 管道里程明细 (省份 VARCHAR(50) PRIMARY KEY, 里程 INT);",
            "columns": [
                {"字段名": "省份", "字段类型": "VARCHAR", "源列": "省份"},
                {"字段名": "里程", "字段类型": "INT", "源列": "里程"},
            ],
        },
        {
            "表名": "区域汇总",
            "create_sql": "CREATE TABLE IF NOT EXISTS 区域汇总 (区域 VARCHAR(20) PRIMARY KEY, 合计 INT);",
            "columns": [
                {"字段名": "区域", "字段类型": "VARCHAR", "源列": "区域"},
                {"字段名": "合计", "字段类型": "INT", "源列": "合计"},
            ],
        },
    ],
    "索引语句": ["CREATE INDEX IF NOT EXISTS idx_里程 ON 管道里程明细 (里程);"],
}


class FakeCursor:
    def __init__(self):
        self.calls = []
        self.count_result = 4

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def executemany(self, sql, seq_of_params):
        self.calls.append(("executemany", sql, len(seq_of_params)))

    def fetchone(self):
        return (self.count_result,)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    def __init__(self):
        self.cursor_ = FakeCursor()
        self.committed = False

    def cursor(self):
        return self.cursor_

    def commit(self):
        self.committed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _write_real_xlsx(tmp_path, sheets):
    """写真实 xlsx：{sheet名: [表头行, 数据行...]}，返回文件路径。

    表头行为源列名（供 _find_header_row 定位），与真实入库数据一致。
    """
    import openpyxl

    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = name
        for r in rows:
            ws.append(r)
    path = tmp_path / "data.xlsx"
    wb.save(path)
    return str(path)


def test_load_postgres_multi_table(monkeypatch, tmp_path):
    schema_path = tmp_path / "database_schema.json"
    schema_path.write_text(json.dumps(TWO_TABLE_SCHEMA, ensure_ascii=False), encoding="utf-8")
    excel_path = _write_real_xlsx(tmp_path, {
        "管道里程明细": [
            ["省份", "里程"],
            ["北京", 10],
            ["上海", 20],
            ["北京", 5],
            ["华东", 30],
        ],
        "区域汇总": [
            ["区域", "合计"],
            ["北京", 10],
            ["上海", 20],
            ["北京", 5],
            ["华东", 30],
        ],
    })

    conn = FakeConn()

    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    stats = load_to_db.load_postgres(str(schema_path), excel_path, "pipeline_mileage",
                                     {"database": "excel_qa", "host": "h"})

    assert set(stats["tables"]) == {"管道里程明细", "区域汇总"}
    assert stats["tables"]["管道里程明细"]["inserted"] == stats["tables"]["管道里程明细"]["counted"] == 4
    assert stats["tables"]["区域汇总"]["inserted"] == 4

    # 建表语句必须 schema 限定
    create_sqls = [c[0] for c in conn.cursor_.calls if "CREATE TABLE" in c[0]]
    assert any('"pipeline_mileage"' in s for s in create_sqls)

    # 幂等：每个表 DROP 先于 CREATE（首个执行语句是 CREATE SCHEMA，不是 DROP）
    sqls = [c[0] for c in conn.cursor_.calls]
    drops = [i for i, s in enumerate(sqls) if s.strip().upper().startswith("DROP TABLE IF EXISTS")]
    creates = [i for i, s in enumerate(sqls) if "CREATE TABLE" in s]
    assert len(drops) == 2 and len(creates) == 2
    assert all(d < c for d, c in zip(drops, creates))

    # load-stats.json 落盘
    stats_path = tmp_path / "load-stats.json"
    assert stats_path.exists()


def test_load_postgres_sqlite_unchanged(monkeypatch, tmp_path):
    """sqlite 分支必须保持原有调用形状（load 函数存在、单表限制保留）。"""
    assert hasattr(load_to_db, "load")
    assert hasattr(load_to_db, "DATA_START_ROW") and load_to_db.DATA_START_ROW == 5


DIGIT_LEADING_SCHEMA = {
    "tables": [
        {
            "表名": "管道里程明细",
            "create_sql": "CREATE TABLE IF NOT EXISTS 管道里程明细 (省份 VARCHAR(50) PRIMARY KEY, \"2023年新增里程\" INT, \"长度(km)\" FLOAT);",
            "columns": [
                {"字段名": "省份", "字段类型": "VARCHAR", "源列": "省份"},
                {"字段名": "2023年新增里程", "字段类型": "INT", "源列": "新增里程"},
                {"字段名": "长度(km)", "字段类型": "FLOAT", "源列": "长度"},
            ],
        },
    ],
}


def test_load_postgres_quoted_identifiers(monkeypatch, tmp_path):
    """INSERT 语句的列名必须用双引号括起（digit-leading/特殊字符标识符）。"""
    schema_path = tmp_path / "database_schema.json"
    schema_path.write_text(json.dumps(DIGIT_LEADING_SCHEMA, ensure_ascii=False), encoding="utf-8")
    excel_path = _write_real_xlsx(tmp_path, {
        "管道里程明细": [
            ["省份", "新增里程", "长度"],
            ["北京", 50, 120.5],
        ],
    })

    conn = FakeConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    load_to_db.load_postgres(str(schema_path), excel_path, "pipeline_mileage",
                             {"database": "excel_qa", "host": "h"})

    # 找到 INSERT executemany 调用
    insert_calls = [c for c in conn.cursor_.calls
                    if c[0] == "executemany" and "INSERT" in c[1]]
    assert len(insert_calls) == 1, f"expected 1 INSERT executemany, got {len(insert_calls)}"
    sql = insert_calls[0][1]

    # 提取列名部分：INSERT INTO ... (列名列表) VALUES ...
    values_pos = sql.index("VALUES")
    col_list_start = sql.index("(")
    col_list_end = sql.rindex(")", 0, values_pos)
    col_part = sql[col_list_start + 1:col_list_end]
    cols = [c.strip() for c in col_part.split(",")]

    # digit-leading 标识符必须被双引号括起
    assert '"2023年新增里程"' in cols, f"digit-leading column not quoted in: {cols}"
    # 含括号的标识符必须被双引号括起
    assert '"长度(km)"' in cols, f"special-char column not quoted in: {cols}"
    # 普通标识符也应该被双引号括起
    assert '"省份"' in cols, f"plain Chinese column not quoted in: {cols}"

    # VALUES 占位符不应包含列名
    values_part = sql[sql.index("VALUES"):]
    assert "%s" in values_part
    assert "新增里程" not in values_part


class _ParamsCursor(FakeCursor):
    """捕获 executemany 完整参数（用于多 Sheet 回归测试）。"""

    def __init__(self):
        super().__init__()
        self.exec_params: list[tuple[str, list]] = []  # [(table_name, list_of_rows), ...]

    def executemany(self, sql, seq_of_params):
        super().executemany(sql, seq_of_params)
        for tname in ["管道里程明细", "区域汇总"]:
            if f'"{tname}"' in sql:
                self.exec_params.append((tname, list(seq_of_params)))
                break


MULTI_SHEET_SCHEMA = {
    "tables": [
        {
            "表名": "管道里程明细",
            "create_sql": "CREATE TABLE IF NOT EXISTS 管道里程明细 (省份 VARCHAR(50) PRIMARY KEY, 区域 VARCHAR(20), 里程 INT);",
            "columns": [
                {"字段名": "省份", "字段类型": "VARCHAR", "源列": "省份"},
                {"字段名": "区域", "字段类型": "VARCHAR", "源列": "区域"},
                {"字段名": "里程", "字段类型": "INT", "源列": "里程"},
            ],
        },
        {
            "表名": "区域汇总",
            "create_sql": "CREATE TABLE IF NOT EXISTS 区域汇总 (区域 VARCHAR(20) PRIMARY KEY, 省份数 INT);",
            "columns": [
                {"字段名": "区域", "字段类型": "VARCHAR", "源列": "区域"},
                {"字段名": "省份数", "字段类型": "INT", "源列": "省份数"},
            ],
        },
    ],
    "索引语句": [],
}


def test_load_postgres_multi_sheet_each_table_own_data(monkeypatch, tmp_path):
    """真实多 Sheet Excel：每表从同名 Sheet 读取自己的数据（不共享 wb.active）。

    构造结构：
      Sheet「管道里程明细」: r1-r2 标题, r3 表头 [省份, 区域, 里程], r4-r6 数据(3 行)
      Sheet「区域汇总」:      r1-r2 标题, r3 表头 [区域, 省份数],     r4-r5 数据(2 行)
    """
    import openpyxl

    # ---- 构造多 Sheet xlsx ----
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "管道里程明细"
    ws1.append(["管道里程明细表"])            # r1 标题
    ws1.append(["单位：公里"])                # r2 说明
    ws1.append(["省份", "区域", "里程"])       # r3 表头
    ws1.append(["北京", "华北", 100])          # r4 数据
    ws1.append(["上海", "华东", 200])          # r5
    ws1.append(["广州", "华南", 300])          # r6

    ws2 = wb.create_sheet("区域汇总")
    ws2.append(["区域汇总表"])                 # r1
    ws2.append(["统计"])                       # r2
    ws2.append(["区域", "省份数"])             # r3 表头
    ws2.append(["华北", 5])                    # r4 数据
    ws2.append(["华东", 3])                    # r5

    xlsx_path = tmp_path / "multi.xlsx"
    wb.save(str(xlsx_path))

    # ---- schema ----
    schema_path = tmp_path / "schema.json"
    schema_path.write_text(json.dumps(MULTI_SHEET_SCHEMA, ensure_ascii=False), encoding="utf-8")

    # ---- mock DB ----
    cursor = _ParamsCursor()
    conn = FakeConn()
    conn.cursor_ = cursor
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    # ---- run ----
    stats = load_to_db.load_postgres(
        str(schema_path), str(xlsx_path), "test_ds",
        {"database": "excel_qa", "host": "h"},
    )

    # ---- 断言：管道里程明细 3 行，来自 Sheet1 ----
    details = [p for name, p in cursor.exec_params if name == "管道里程明细"]
    assert len(details) == 1, f"expected 1 executemany for 管道里程明细, got {len(details)}"
    rows1 = details[0]
    assert len(rows1) == 3, f"管道里程明细 expected 3 rows, got {len(rows1)}"
    assert rows1[0] == ["北京", "华北", 100], f"r1: {rows1[0]}"

    # ---- 断言：区域汇总 2 行，来自 Sheet2（区域='华北', 省份数=int 5） ----
    summary = [p for name, p in cursor.exec_params if name == "区域汇总"]
    assert len(summary) == 1, f"expected 1 executemany for 区域汇总, got {len(summary)}"
    rows2 = summary[0]
    assert len(rows2) == 2, f"区域汇总 expected 2 rows, got {len(rows2)}"
    assert rows2[0] == ["华北", 5], f"r1 should be [华北, int 5], got {rows2[0]}"
    assert rows2[1] == ["华东", 3], f"r2 should be [华东, int 3], got {rows2[1]}"

    # ---- stats 验证 ----
    assert stats["tables"]["管道里程明细"]["inserted"] == 3
    assert stats["tables"]["区域汇总"]["inserted"] == 2


def test_load_postgres_skips_summary_rows(monkeypatch, tmp_path):
    """汇总行（合计/总计/—）不入库：明细表只保留省级数据行。"""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "管道里程明细"
    ws.append(["省份", "区域", "里程"])
    ws.append(["北京", "华北", 100])
    ws.append(["上海", "华东", 200])
    ws.append(["全国合计", "—", 300])   # 汇总行：含「合计」且区域为「—」
    ws.append(["总计", "—", 300])        # 汇总行：含「总计」
    ws.append(["广州", "华南", 300])

    xlsx_path = tmp_path / "summary.xlsx"
    wb.save(str(xlsx_path))

    schema_path = tmp_path / "schema.json"
    schema_path.write_text(json.dumps(TWO_TABLE_SCHEMA, ensure_ascii=False), encoding="utf-8")

    cursor = _ParamsCursor()
    conn = FakeConn()
    conn.cursor_ = cursor
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    stats = load_to_db.load_postgres(
        str(schema_path), str(xlsx_path), "test_ds",
        {"database": "excel_qa", "host": "h"},
    )

    details = [p for name, p in cursor.exec_params if name == "管道里程明细"]
    assert len(details) == 1
    rows = details[0]
    # 5 行输入中 2 行汇总行被剔除 → 3 行入库
    assert len(rows) == 3, f"expected 3 rows after summary-row skip, got {len(rows)}"
    provinces = [r[0] for r in rows]
    assert provinces == ["北京", "上海", "广州"], f"provinces: {provinces}"
    assert stats["tables"]["管道里程明细"]["inserted"] == 3
