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


def _fake_openpyxl_rows(monkeypatch):
    rows = [
        ["北京", "10"],
        ["上海", "20"],
        ["北京", "5"],
        ["华东", "30"],
    ]
    import openpyxl
    wb = mock.Mock()
    ws = mock.Mock()
    ws.iter_rows.return_value = rows
    wb.active = ws
    monkeypatch.setattr(openpyxl, "load_workbook", mock.Mock(return_value=wb))
    return ws


def test_load_postgres_multi_table(monkeypatch, tmp_path):
    schema_path = tmp_path / "database_schema.json"
    schema_path.write_text(json.dumps(TWO_TABLE_SCHEMA, ensure_ascii=False), encoding="utf-8")
    excel_path = tmp_path / "data.xlsx"
    excel_path.write_bytes(b"fake")

    _fake_openpyxl_rows(monkeypatch)
    conn = FakeConn()

    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    stats = load_to_db.load_postgres(str(schema_path), str(excel_path), "pipeline_mileage",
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
    excel_path = tmp_path / "data.xlsx"
    excel_path.write_bytes(b"fake")

    rows = [
        ["北京", "50", "120.5"],
    ]
    import openpyxl
    wb = mock.Mock()
    ws = mock.Mock()
    ws.iter_rows.return_value = rows
    wb.active = ws
    monkeypatch.setattr(openpyxl, "load_workbook", mock.Mock(return_value=wb))

    conn = FakeConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    load_to_db.load_postgres(str(schema_path), str(excel_path), "pipeline_mileage",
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
