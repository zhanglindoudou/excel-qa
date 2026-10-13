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


# ---- 约束降级：主键/唯一列在数据中不唯一（天然气管线入库失败复现）----

def test_duplicate_primary_key_demoted(monkeypatch, tmp_path):
    """主键列数据不唯一（如管线名称多段）→ 建表时回退 PRIMARY KEY，入库成功。

    复现「全国已建及规划天然气管线信息表.xlsx」落地失败：
    schema 把「管线名称」标为主键，但同一条管道（如中俄东线）有 11 段记录，
    INSERT 触发 duplicate key → 整批入库中止。
    """
    schema = {
        "tables": [{
            "表名": "gas_pipeline_info",
            "create_sql": (
                'CREATE TABLE IF NOT EXISTS gas_pipeline_info '
                '(pipeline_name VARCHAR(100) PRIMARY KEY, length_km DECIMAL);'
            ),
            "columns": [
                {"字段名": "pipeline_name", "字段类型": "VARCHAR", "源列": "管线名称", "主键": True},
                {"字段名": "length_km", "字段类型": "DECIMAL", "源列": "管线长度（公里）"},
            ],
        }],
        "索引语句": [],
    }
    schema_path = tmp_path / "database_schema.json"
    schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
    excel_path = _write_real_xlsx(tmp_path, {
        "管线信息": [
            ["管线名称", "管线长度（公里）"],
            ["中俄东线天然气管道", 1110],
            ["中俄东线天然气管道", 1061.11],  # 重复主键
            ["丁山页岩气外输管道", 32.1],
        ],
    })

    conn = FakeConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    stats = load_to_db.load_postgres(str(schema_path), excel_path, "gas_ds",
                                     {"database": "excel_qa", "host": "h"})

    assert stats["tables"]["gas_pipeline_info"]["inserted"] == 3

    # 建表 SQL 必须回退 PRIMARY KEY（否则重复主键必然冲突）
    create_sqls = [c[0] for c in conn.cursor_.calls if "CREATE TABLE" in c[0]]
    assert create_sqls, "未执行建表"
    assert "PRIMARY KEY" not in create_sqls[0], f"主键应被回退: {create_sqls[0]}"


def test_unique_primary_key_kept(monkeypatch, tmp_path):
    """主键列数据唯一 → 保留 PRIMARY KEY 约束（不误伤正常数据）。"""
    schema = {
        "tables": [{
            "表名": "station",
            "create_sql": (
                'CREATE TABLE IF NOT EXISTS station '
                '(station_id VARCHAR(20) PRIMARY KEY, name VARCHAR(50));'
            ),
            "columns": [
                {"字段名": "station_id", "字段类型": "VARCHAR", "源列": "站点编号", "主键": True},
                {"字段名": "name", "字段类型": "VARCHAR", "源列": "站点名称"},
            ],
        }],
        "索引语句": [],
    }
    schema_path = tmp_path / "database_schema.json"
    schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
    excel_path = _write_real_xlsx(tmp_path, {
        "站点": [
            ["站点编号", "站点名称"],
            ["S001", "大鹏站"],
            ["S002", "如东站"],
        ],
    })

    conn = FakeConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    stats = load_to_db.load_postgres(str(schema_path), excel_path, "station_ds",
                                     {"database": "excel_qa", "host": "h"})
    assert stats["tables"]["station"]["inserted"] == 2
    create_sqls = [c[0] for c in conn.cursor_.calls if "CREATE TABLE" in c[0]]
    assert "PRIMARY KEY" in create_sqls[0]


def test_unique_index_demoted(monkeypatch, tmp_path):
    """索引=unique 列数据重复 → 建表时回退 UNIQUE 约束。"""
    schema = {
        "tables": [{
            "表名": "t",
            "create_sql": (
                'CREATE TABLE IF NOT EXISTS t (name VARCHAR(50) UNIQUE, v INT);'
            ),
            "columns": [
                {"字段名": "name", "字段类型": "VARCHAR", "源列": "名称", "索引": "unique"},
                {"字段名": "v", "字段类型": "INT", "源列": "值"},
            ],
        }],
        "索引语句": [],
    }
    schema_path = tmp_path / "database_schema.json"
    schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
    excel_path = _write_real_xlsx(tmp_path, {
        "t": [
            ["名称", "值"],
            ["A", 1],
            ["A", 2],
        ],
    })

    conn = FakeConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    stats = load_to_db.load_postgres(str(schema_path), excel_path, "t_ds",
                                     {"database": "excel_qa", "host": "h"})
    assert stats["tables"]["t"]["inserted"] == 2
    create_sqls = [c[0] for c in conn.cursor_.calls if "CREATE TABLE" in c[0]]
    assert "UNIQUE" not in create_sqls[0]


def test_primary_key_with_null_demoted():
    """主键列含 NULL → 回退 PRIMARY KEY（主键隐式 NOT NULL 必致 INSERT 失败）。"""
    table = {
        "columns": [
            {"字段名": "name", "字段类型": "VARCHAR", "源列": "名称", "主键": True},
            {"字段名": "v", "字段类型": "INT", "源列": "值"},
        ],
    }
    sql = 'CREATE TABLE IF NOT EXISTS t (name VARCHAR(50) PRIMARY KEY, v INT);'
    result = load_to_db._demote_nonunique_constraints(
        sql, table, ["name", "v"], [["A", 1], [None, 2], [None, 3]])
    assert "PRIMARY KEY" not in result
    assert "name VARCHAR(50)" in result


def test_unique_index_null_kept():
    """UNIQUE 列含 NULL → 不降级（PG 允许多个 NULL），仅重复值回退。"""
    table = {
        "columns": [
            {"字段名": "name", "字段类型": "VARCHAR", "源列": "名称", "索引": "unique"},
            {"字段名": "v", "字段类型": "INT", "源列": "值"},
        ],
    }
    sql = 'CREATE TABLE IF NOT EXISTS t (name VARCHAR(50) UNIQUE, v INT);'
    result = load_to_db._demote_nonunique_constraints(
        sql, table, ["name", "v"], [["A", 1], [None, 2], [None, 3]])
    assert "UNIQUE" in result  # NULL 不触发
    result2 = load_to_db._demote_nonunique_constraints(
        sql, table, ["name", "v"], [["A", 1], ["A", 2], [None, 3]])
    assert "UNIQUE" not in result2  # 重复触发


# ---- 入库文本 strip：VARCHAR 文本去首尾空格（对齐已 strip 的枚举值，精确匹配不漏数据）----

def test_varchar_values_stripped_on_insert(monkeypatch, tmp_path):
    """VARCHAR 文本值带前后空格 → 入库前 strip。

    单测 _adapt_value + 走 load_postgres 全链路（_ParamsCursor 捕获
    executemany 参数断言插入值无空格）。
    """
    # 单测 _adapt_value
    assert load_to_db._adapt_value(" 带空格 ", "pipe_material", "VARCHAR") == "带空格"
    assert load_to_db._adapt_value("L360M(X52M) ", "pipe_material", "VARCHAR") == "L360M(X52M)"
    assert load_to_db._adapt_value("\t中俄东线\t", "pipeline_name", "VARCHAR") == "中俄东线"

    # 全链路：Excel 值带尾随空格，executemany 参数应为 strip 后的值
    schema = {
        "tables": [{
            "表名": "管道里程明细",
            "create_sql": (
                'CREATE TABLE IF NOT EXISTS 管道里程明细 '
                '(管线名称 VARCHAR(100), 管材 VARCHAR(50), 管线长度（公里） DECIMAL);'
            ),
            "columns": [
                {"字段名": "管线名称", "字段类型": "VARCHAR", "源列": "管线名称"},
                {"字段名": "管材", "字段类型": "VARCHAR", "源列": "管材"},
                {"字段名": "管线长度（公里）", "字段类型": "DECIMAL", "源列": "管线长度（公里）"},
            ],
        }],
        "索引语句": [],
    }
    schema_path = tmp_path / "database_schema.json"
    schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
    excel_path = _write_real_xlsx(tmp_path, {
        "管线信息": [
            ["管线名称", "管材", "管线长度（公里）"],
            [" 中俄东线 ", " L360M(X52M) ", 1061.11],
        ],
    })

    cursor = _ParamsCursor()
    conn = FakeConn()
    conn.cursor_ = cursor
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    load_to_db.load_postgres(str(schema_path), excel_path, "pipeline_ds",
                             {"database": "excel_qa", "host": "h"})

    rows = [p for name, p in cursor.exec_params if name == "管道里程明细"][0]
    assert rows == [["中俄东线", "L360M(X52M)", 1061.11]], f"插入值应已 strip: {rows}"


def test_blank_string_still_none():
    """空白串仍转 None（原有行为不破坏，strip 后不会出现空串入库）。"""
    assert load_to_db._adapt_value("   ", "x", "VARCHAR") is None
    assert load_to_db._adapt_value(" \t ", "x", "VARCHAR") is None


def test_numeric_value_unaffected():
    """数字值不受 strip 影响：DECIMAL 原样返回，VARCHAR 数字转字符串。"""
    assert load_to_db._adapt_value(32.1, "len", "DECIMAL") == 32.1
    assert load_to_db._adapt_value(2026, "year", "VARCHAR") == "2026"


def test_adapt_value_length_suffixed_types():
    """带长度/精度类型（VARCHAR(20)/DECIMAL(18,2)）与裸类型同族适配（Task 4 审查 I1）。

    真实层级表序号列固定 VARCHAR(20)（draft 强制逐字一致）：数字序号必须转字符串
    （否则 int 插 varchar 列触发 PG 类型错误）；文本必须 strip；
    文本数值进 DECIMAL(18,2) 列必须转数值。
    """
    assert load_to_db._adapt_value(" 带空格 ", "seq", "VARCHAR(20)") == "带空格"
    assert load_to_db._adapt_value(1, "seq", "VARCHAR(20)") == "1"
    assert load_to_db._adapt_value(2026, "year", "VARCHAR(4)") == "2026"
    assert load_to_db._adapt_value("639.9", "len", "DECIMAL(18,2)") == 639.9
    assert load_to_db._adapt_value("   ", "x", "VARCHAR(20)") is None


def test_adapt_value_unit_suffixed_numeric():
    """数值型列（NUMERIC/DECIMAL/INT）遇到 '数字+单位' 串时提取前导数字，不再丢 None。

    v13 回归根因：出行/假期表的 '30度'/'10万'/'35天'/'500米' 等值被
    float() ValueError 打成 None，PG 聚合列全空，#10/#11-#20 系统性丢分。
    gold sqlite 无类型（'35天'→35 直接参与比较/运算），提取前导数字与
    gold 语义一致；无前导数字的串（'L360M'）仍应 None。
    """
    # NUMERIC / DECIMAL 列：非折算单位（度/级/倍/天/分）取前导数字不缩放
    assert load_to_db._adapt_value("30度", "t", "NUMERIC") == 30.0
    assert load_to_db._adapt_value("30度", "t", "NUMERIC(5,2)") == 30.0
    assert load_to_db._adapt_value("7级", "w", "NUMERIC") == 7.0
    # 度量衡长度单位现折算到「米」基准（unit-normalize-consistency）：
    # '500米'=500、'3千米'=3000，使混单位列跨行可比。
    assert load_to_db._adapt_value("500米", "d", "NUMERIC") == 500.0
    assert load_to_db._adapt_value("3千米", "d", "NUMERIC") == 3000.0

    # INT 列：前导数字转 int
    assert load_to_db._adapt_value("35天", "days", "INT") == 35
    assert load_to_db._adapt_value("3分", "min", "INT") == 3
    # 小数前导数字（'2.5倍' 这类仍应取 2.5）
    assert load_to_db._adapt_value("2.5倍", "r", "NUMERIC") == 2.5
    assert load_to_db._adapt_value("-10", "t", "NUMERIC") == -10.0
    # 无前导数字 → 保持 None（VARCHAR 不受影响的测试在既有用例覆盖）
    assert load_to_db._adapt_value("L360M", "g", "NUMERIC") is None
    assert load_to_db._adapt_value("N/A", "g", "DECIMAL(18,2)") is None
    # 原有行为不破坏：纯数字串/数值走 fast path
    assert load_to_db._adapt_value("639.9", "len", "NUMERIC") == 639.9
    assert load_to_db._adapt_value(42, "n", "INT") == 42


def test_widen_varchar_when_data_exceeds_declared_length():
    """打车软件 bug: LLM 声明 VARCHAR(16) 但 id 值 'item_software_4_43' 长 18 →
    PG 报 'value too long for type character varying(16)' 整表入库失败。
    载入前按实际最大长度把过窄的 VARCHAR 列加宽，防溢出中止。"""
    create_sql = ('CREATE TABLE t (\n'
                 '  "词条id" VARCHAR(16),\n'
                 '  "名称" VARCHAR(50)\n);')
    field_order = ["词条id", "名称"]
    batches = [
        ["item_software_4_43", "短"],   # 18 chars > 16
        ["item_software_4_36", "也短"],
    ]
    out = load_to_db._widen_varchar_columns(create_sql, field_order, batches)
    # 词条id 应被加宽到 >=18（不再 VARCHAR(16)）
    assert "VARCHAR(16)" not in out
    import re
    m = re.search(r'"词条id"\s+VARCHAR\((\d+)\)', out)
    assert m and int(m.group(1)) >= 18
    # 名称列未超其声明长度(50)，保持原样
    m2 = re.search(r'"名称"\s+VARCHAR\((\d+)\)', out)
    assert m2 and m2.group(1) == "50"


def test_widen_varchar_no_change_when_within_limit():
    """所有值都在声明长度内时不改 DDL。"""
    create_sql = 'CREATE TABLE t ("a" VARCHAR(32));'
    out = load_to_db._widen_varchar_columns(create_sql, ["a"], [["short"], ["ok"]])
    assert out == create_sql


def test_widen_varchar_nonstring_values_ignored():
    """非字符串值（None/int）不参与长度计算，不会误加宽。"""
    create_sql = 'CREATE TABLE t ("a" VARCHAR(8));'
    out = load_to_db._widen_varchar_columns(create_sql, ["a"], [[None], [123]])
    assert out == create_sql


def test_adapt_value_unit_normalize_percent_wan_yi():
    """T1: %/万/亿 带单位值在写入数值列时折算为标准绝对口径。

    真实语义准确性：比例存 0~1 小数、金额存绝对元，使存储/spec/查询三处统一，
    下游对裸数值直接比较即正确（不再依赖剥皮后的原量级或 gold 的 sqlite 文本怪癖）。
    仅作用于 NUMERIC/DECIMAL 目标列；天/米/度等非折算单位仍走前导数字不缩放。
    """
    # 百分比 ÷100
    assert load_to_db._adapt_value("10%", "ratio", "NUMERIC") == 0.1
    assert load_to_db._adapt_value("80%", "ratio", "NUMERIC(18,4)") == 0.8
    assert load_to_db._adapt_value("30%", "ratio", "DECIMAL") == 0.3
    assert load_to_db._adapt_value("100%", "ratio", "NUMERIC") == 1.0
    # 万元 ×1e4
    assert load_to_db._adapt_value("5000万", "cap", "NUMERIC") == 50000000.0
    assert load_to_db._adapt_value("100万", "amt", "DECIMAL(18,2)") == 1000000.0
    # 亿元 ×1e8
    assert load_to_db._adapt_value("1亿", "cap", "NUMERIC") == 100000000.0
    assert load_to_db._adapt_value("288亿", "rev", "NUMERIC") == 28800000000.0
    # 小数带单位同样折算
    assert load_to_db._adapt_value("1.5亿", "rev", "NUMERIC") == 150000000.0
    # 折算后仍是数值类型（供 PG 直接数值比较）
    assert isinstance(load_to_db._adapt_value("10%", "r", "NUMERIC"), float)


def test_adapt_value_unit_normalize_rollback_switch(monkeypatch):
    """T2: QA_UNIT_NORMALIZE_ON_LOAD=0 时恢复旧『提前导数字不折算』行为。"""
    monkeypatch.setenv("QA_UNIT_NORMALIZE_ON_LOAD", "0")
    assert load_to_db._adapt_value("10%", "r", "NUMERIC") == 10.0
    assert load_to_db._adapt_value("5000万", "c", "NUMERIC") == 5000.0
    # 开关开启（默认）则折算
    monkeypatch.setenv("QA_UNIT_NORMALIZE_ON_LOAD", "1")
    assert load_to_db._adapt_value("10%", "r", "NUMERIC") == 0.1



def test_column_all_foldable_detection():
    """入库前整列扫描：仅当某列全部非空值都可折算，才判定该列为可折列。"""
    from scripts.load_to_db import _foldable_columns
    # 面积混单位列：全部可折
    cols = ["area", "name"]
    rows = [
        ("10800平方米", "A"),
        ("188.95平方千米", "B"),
        ("400平方米", "C"),
        (None, "D"),   # 空值不影响判定
    ]
    fc = _foldable_columns(cols, rows)
    assert "area" in fc
    assert "name" not in fc


def test_column_not_fully_foldable_skipped():
    """含不可折算值的列整体不转（避免脏数据误折）。"""
    from scripts.load_to_db import _foldable_columns
    cols = ["area"]
    rows = [("1000亩",), ("待定",), ("600余亩",)]
    fc = _foldable_columns(cols, rows)
    assert "area" not in fc
