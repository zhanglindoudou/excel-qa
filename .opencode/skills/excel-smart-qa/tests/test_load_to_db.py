# -*- coding: utf-8 -*-
"""load_to_db 入库脚本测试（TDD：Excel → SQLite 按 schema 入库）。"""
import json
import os
import sqlite3
import sys

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import load_to_db


def _make_xlsx(path):
    """构造测试 Excel：表头第 4 行，2 行数据。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["LNG 进口量预测"])
    ws.append(["单位：亿方"])
    ws.append([])
    ws.append(["年份", "LNG接收站名称", "省", "LNG进口量（亿方）"])
    ws.append(["2026", "新天唐山LNG接收站", "河北省", 22.73])
    ws.append(["2026", "中石油曹妃甸LNG接收站", "河北省", "56.98"])  # 字符串数值
    wb.save(str(path))


def _make_schema(path):
    schema = {
        "database_name": "测试",
        "tables": [{
            "表名": "lng_import_forecast", "表说明": "测试表",
            "create_sql": "CREATE TABLE IF NOT EXISTS lng_import_forecast (\n"
                          "  year VARCHAR(4) NOT NULL,\n"
                          "  station_name VARCHAR(100) NOT NULL PRIMARY KEY,\n"
                          "  province VARCHAR(50),\n"
                          "  import_volume DECIMAL(10,2)\n);",
            "columns": [
                {"字段名": "year", "字段类型": "VARCHAR", "是否可空": False, "主键": False, "默认值": None, "说明": "年份", "源列": "年份"},
                {"字段名": "station_name", "字段类型": "VARCHAR", "是否可空": False, "主键": True, "默认值": None, "说明": "站名", "源列": "LNG接收站名称"},
                {"字段名": "province", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "默认值": None, "说明": "省", "源列": "省"},
                {"字段名": "import_volume", "字段类型": "DECIMAL", "是否可空": True, "主键": False, "默认值": None, "说明": "进口量", "源列": "LNG进口量（亿方）"},
            ],
            "表关系": [],
        }],
        "清洗规则": [],
        "导入说明": "测试",
        "索引语句": ["CREATE INDEX IF NOT EXISTS idx_lng_import_forecast_province ON lng_import_forecast (province);"],
        "schema约束回退警告": [],
    }
    with open(str(path), "w", encoding="utf-8") as f:
        json.dump(schema, f, ensure_ascii=False, indent=2)


def test_module_imports_without_syntax_error():
    """load_to_db 模块应在 Python 3.10+ 下正确解析（无 SyntaxError）。

    Python 3.10 不支持 f-string 内嵌同引号 f-string（PEP 701 在 3.12 才落地），
    确保模块不依赖 3.12 特性。
    """
    import ast
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "scripts", "load_to_db.py")
    with open(path, "r", encoding="utf-8") as f:
        source = f.read()
    # 若 SyntaxError 则 ast.parse 直接抛异常
    ast.parse(source)
    # 确认模块可以 import（可能因缺少 psycopg 等可选依赖而 ImportError，
    # 但不应是 SyntaxError）
    try:
        from scripts import load_to_db  # noqa: F811
    except ImportError:
        pass  # 缺少可选依赖（如 psycopg），不是语法错误


def test_load_creates_table_and_inserts(tmp_path):
    xlsx = tmp_path / "t.xlsx"
    schema = tmp_path / "schema.json"
    db = tmp_path / "t.db"
    _make_xlsx(xlsx)
    _make_schema(schema)
    load_to_db.load(str(schema), str(xlsx), str(db))
    assert db.exists()
    conn = sqlite3.connect(str(db))
    cur = conn.cursor()
    assert cur.execute("SELECT COUNT(*) FROM lng_import_forecast").fetchone()[0] == 2
    conn.close()


def test_load_adapts_values(tmp_path):
    xlsx = tmp_path / "t.xlsx"
    schema = tmp_path / "schema.json"
    db = tmp_path / "t.db"
    _make_xlsx(xlsx)
    _make_schema(schema)
    load_to_db.load(str(schema), str(xlsx), str(db))
    conn = sqlite3.connect(str(db))
    cur = conn.cursor()
    # year 数字转字符串 "2026"
    assert cur.execute("SELECT year FROM lng_import_forecast LIMIT 1").fetchone()[0] == "2026"
    # import_volume 字符串 "56.98" 转数值
    assert cur.execute("SELECT import_volume FROM lng_import_forecast WHERE station_name='中石油曹妃甸LNG接收站'").fetchone()[0] == 56.98
    conn.close()


def test_load_creates_index(tmp_path):
    xlsx = tmp_path / "t.xlsx"
    schema = tmp_path / "schema.json"
    db = tmp_path / "t.db"
    _make_xlsx(xlsx)
    _make_schema(schema)
    load_to_db.load(str(schema), str(xlsx), str(db))
    conn = sqlite3.connect(str(db))
    cur = conn.cursor()
    idx = cur.execute("SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'").fetchall()
    assert any("province" in i[0] for i in idx)
    conn.close()
