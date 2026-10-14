# -*- coding: utf-8 -*-
"""load_to_db 入库脚本测试（TDD：Excel → SQLite 按 schema 入库）。"""
import json
import os
import re
import shutil
import sqlite3
import sys

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import common, load_to_db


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


# ---- Task 4: 层级 schema 两表分流装载（PostgreSQL Fake 模式）----

class _HierFakeCursor:
    """捕获 executemany 完整参数；count_result 跟随插入行数（模拟真实回读计数）。"""

    def __init__(self):
        self.calls = []
        self.exec_params = []  # [(表名, [行...]), ...]（按 INSERT 顺序）
        self.count_result = 0

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def executemany(self, sql, seq_of_params):
        self.calls.append(("executemany", sql, len(seq_of_params)))
        self.count_result = len(seq_of_params)
        # INSERT INTO "schema"."表名" (...) → 提取表名（通用，不硬编码表名）
        m = re.search(r'INSERT INTO "([^"]+)"\."([^"]+)"', sql)
        if m:
            self.exec_params.append((m.group(2), list(seq_of_params)))

    def fetchone(self):
        return (self.count_result,)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _HierFakeConn:
    def __init__(self):
        self.cursor_ = _HierFakeCursor()
        self.committed = False

    def cursor(self):
        return self.cursor_

    def commit(self):
        self.committed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_load_hierarchy_two_tables(tmp_path, monkeypatch):
    """层级 schema 两表分流装载：层级表 3 行（建设库/支线管道/前期库）、
    明细表 1 行（中俄东线南段）；派生列（id 自增/路径/父级）按层级行信息填充。

    数据来自真实 fixture 12_支线管道建设库.xlsx（表头第 1 行）。
    """
    from scripts import db_utils, load_to_db

    src = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "hierarchy", "12_支线管道建设库.xlsx")
    xlsx = tmp_path / "12.xlsx"
    shutil.copy(src, xlsx)

    schema = {"database_name": "d", "tables": [
        {"表名": "12_支线管道建设库_groups", "表说明": "",
         "create_sql": ("CREATE TABLE IF NOT EXISTS 12_支线管道建设库_groups "
                        "(id INT, 序号 VARCHAR(20), 项目名称 VARCHAR(200), "
                        "层级级别 INT, 父级名称 VARCHAR(200), 路径 VARCHAR(500));"),
         "columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
            {"字段名": "序号", "字段类型": "VARCHAR(20)", "源列": "序号", "派生": None},
            {"字段名": "项目名称", "字段类型": "VARCHAR(200)", "源列": "项目名称", "派生": None},
            {"字段名": "层级级别", "字段类型": "INT", "源列": None, "派生": "level"},
            {"字段名": "父级名称", "字段类型": "VARCHAR(200)", "源列": None, "派生": "parent"},
            {"字段名": "路径", "字段类型": "VARCHAR(500)", "源列": None, "派生": "path"}],
          "表关系": []},
        {"表名": "12_支线管道建设库", "表说明": "",
         "create_sql": ("CREATE TABLE IF NOT EXISTS 12_支线管道建设库 "
                        "(id INT, 序号 VARCHAR(20), 项目名称 VARCHAR(200), "
                        "父级名称 VARCHAR(200), 路径 VARCHAR(500), "
                        "长度 （公里） DECIMAL(18,2));"),
         "columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
            {"字段名": "序号", "字段类型": "VARCHAR(20)", "源列": "序号", "派生": None},
            {"字段名": "项目名称", "字段类型": "VARCHAR(200)", "源列": "项目名称", "派生": None},
            {"字段名": "父级名称", "字段类型": "VARCHAR(200)", "源列": None, "派生": "parent"},
            {"字段名": "路径", "字段类型": "VARCHAR(500)", "源列": None, "派生": "path"},
            {"字段名": "长度 （公里）", "字段类型": "DECIMAL(18,2)", "源列": "长度 （公里）", "派生": None}],
          "表关系": []}],
        "清洗规则": [], "索引语句": [],
        "hierarchy": {"seq_col": "序号", "sheet": "12_支线管道建设库",
                      "groups_table": "12_支线管道建设库_groups",
                      "detail_table": "12_支线管道建设库",
                      "rows": [{"row": 2, "level": 1, "name": "建设库", "path": "建设库", "parent_path": None, "is_detail": False},
                               {"row": 3, "level": 2, "name": "支线管道", "path": "建设库/支线管道", "parent_path": "建设库", "is_detail": False},
                               {"row": 4, "level": 3, "name": "中俄东线南段", "path": "建设库/支线管道", "parent_path": "建设库/支线管道", "is_detail": True},
                               {"row": 9, "level": 1, "name": "前期库", "path": "前期库", "parent_path": None, "is_detail": False}],
                      "sum_check": {}}}
    schema_path = tmp_path / "database_schema.json"
    common.save_json(schema, str(schema_path))

    conn = _HierFakeConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    stats = load_to_db.load_postgres(str(schema_path), str(xlsx), "abc123",
                                     {"database": "test"}, dataset_name="d")

    # 两表分流：层级表 3 行（建设库/支线管道/前期库），明细表 1 行（中俄东线南段）
    assert stats["tables"]["12_支线管道建设库_groups"]["counted"] == 3
    assert stats["tables"]["12_支线管道建设库"]["counted"] == 1

    # 派生列断言：明细行「路径」= 建设库/支线管道、id 自增 1..n（executemany 参数捕获）
    details = [p for name, p in conn.cursor_.exec_params if name == "12_支线管道建设库"]
    assert len(details) == 1, f"expected 1 executemany for detail table, got {len(details)}"
    drow = details[0]
    assert len(drow) == 1
    # 列序: id, 序号, 项目名称, 父级名称, 路径, 长度 （公里）
    assert drow[0][0] == 1, f"detail id should be 1, got {drow[0][0]}"
    assert drow[0][4] == "建设库/支线管道", f"detail path wrong: {drow[0][4]}"
    assert drow[0][5] == 639.9, f"detail 长度 wrong: {drow[0][5]}"

    groups = [p for name, p in conn.cursor_.exec_params if name == "12_支线管道建设库_groups"]
    assert len(groups) == 1, f"expected 1 executemany for groups table, got {len(groups)}"
    grows = groups[0]
    assert len(grows) == 3
    assert [r[0] for r in grows] == [1, 2, 3], f"groups ids should be 1..3: {[r[0] for r in grows]}"
    # 根级父级名称为空串，第二级父级为「建设库」
    assert grows[0][4] == "", f"root parent should be '', got {grows[0][4]!r}"
    assert grows[1][4] == "建设库", f"level2 parent wrong: {grows[1][4]}"


def test_load_hierarchy_numeric_seq_adapted_to_string(tmp_path, monkeypatch):
    """序号列为数字单元格（int）时，入库参数必须转为字符串（VARCHAR 带长度类型）。

    真实管线序号列固定 VARCHAR(20)（draft 强制）：数字序号原样 int 插入 varchar
    列会触发 PG 类型错误（psycopg v3 强类型参数）；文本数值单元格进 DECIMAL(18,2)
    列须转数值。
    """
    from scripts import db_utils, load_to_db

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "层级表"
    ws.append(["序号", "项目名称", "长度 （公里）"])
    ws.append([1, "建设库", None])            # 数字序号（int 单元格）
    ws.append([1, "中俄东线南段", "639.9"])   # 数字序号 + 文本数值
    xlsx = tmp_path / "h.xlsx"
    wb.save(str(xlsx))

    schema = {"database_name": "d", "tables": [
        {"表名": "层级表_groups", "表说明": "",
         "create_sql": ("CREATE TABLE IF NOT EXISTS 层级表_groups "
                        "(id INT, 序号 VARCHAR(20), 项目名称 VARCHAR(200), "
                        "层级级别 INT, 父级名称 VARCHAR(200), 路径 VARCHAR(500));"),
         "columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
            {"字段名": "序号", "字段类型": "VARCHAR(20)", "源列": "序号", "派生": None},
            {"字段名": "项目名称", "字段类型": "VARCHAR(200)", "源列": "项目名称", "派生": None},
            {"字段名": "层级级别", "字段类型": "INT", "源列": None, "派生": "level"},
            {"字段名": "父级名称", "字段类型": "VARCHAR(200)", "源列": None, "派生": "parent"},
            {"字段名": "路径", "字段类型": "VARCHAR(500)", "源列": None, "派生": "path"}],
          "表关系": []},
        {"表名": "层级表", "表说明": "",
         "create_sql": ("CREATE TABLE IF NOT EXISTS 层级表 "
                        "(id INT, 序号 VARCHAR(20), 项目名称 VARCHAR(200), "
                        "父级名称 VARCHAR(200), 路径 VARCHAR(500), 长度 （公里） DECIMAL(18,2));"),
         "columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
            {"字段名": "序号", "字段类型": "VARCHAR(20)", "源列": "序号", "派生": None},
            {"字段名": "项目名称", "字段类型": "VARCHAR(200)", "源列": "项目名称", "派生": None},
            {"字段名": "父级名称", "字段类型": "VARCHAR(200)", "源列": None, "派生": "parent"},
            {"字段名": "路径", "字段类型": "VARCHAR(500)", "源列": None, "派生": "path"},
            {"字段名": "长度 （公里）", "字段类型": "DECIMAL(18,2)", "源列": "长度 （公里）", "派生": None}],
          "表关系": []}],
        "清洗规则": [], "索引语句": [],
        "hierarchy": {"seq_col": "序号", "sheet": "层级表",
                      "groups_table": "层级表_groups",
                      "detail_table": "层级表",
                      "rows": [{"row": 2, "level": 1, "name": "建设库", "path": "建设库",
                                "parent_path": None, "is_detail": False},
                               {"row": 3, "level": 2, "name": "中俄东线南段", "path": "建设库",
                                "parent_path": "建设库", "is_detail": True}],
                      "sum_check": {}}}
    schema_path = tmp_path / "database_schema.json"
    common.save_json(schema, str(schema_path))

    conn = _HierFakeConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    load_to_db.load_postgres(str(schema_path), str(xlsx), "abc123",
                             {"database": "test"}, dataset_name="d")

    # 明细行：序号转字符串 "1"（非 int）、文本 "639.9" 进 DECIMAL 列转数值
    details = [p for name, p in conn.cursor_.exec_params if name == "层级表"]
    assert len(details) == 1
    drow = details[0][0]
    assert drow[1] == "1", f"数字序号应转为字符串入库: {drow[1]!r}"
    assert isinstance(drow[1], str), f"序号应为 str，实际 {type(drow[1])}"
    assert drow[5] == 639.9, f"文本数值应转 float 进 DECIMAL(18,2): {drow[5]!r}"
    # 层级行：序号同样转字符串
    groups = [p for name, p in conn.cursor_.exec_params if name == "层级表_groups"]
    assert len(groups) == 1
    grows = groups[0]
    assert len(grows) == 1
    assert grows[0][1] == "1", f"层级行数字序号应转字符串: {grows[0][1]!r}"


# ---- 缺陷③：占位符 "-" 被当汇总行整行剔除 ----

def _make_xlsx_placeholder(path):
    """构造含「占位符 -」的明细表：某些行的 full_name 列为 '-'（表示无全名）。

    复现 BIRD superhero：full_name 有 125 个 '-'，被 _is_summary_row 误判为
    展示性汇总行整行剔除，导致入库丢 17% 明细行。
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "hero"
    ws.append(["id", "hero_name", "full_name", "height_cm"])
    ws.append([1, "3-D Man", "Charles Chandler", 188])
    ws.append([2, "A-Bomb", "Richard Milhouse", 203])
    ws.append([3, "Abin Sur", "-", 190])       # full_name 是占位符 '-'
    ws.append([4, "Angela", "-", 175])          # 同上
    ws.append([5, "Apollo", "Timothy Hunter", 185])
    wb.save(str(path))


def test_read_table_rows_keeps_detail_with_dash_placeholder(tmp_path):
    """明细行某列为占位符 '-' 时不应整行剔除。

    '-'/'—' 作单元格占位符表达「该字段无值」，与「合计/总计」这类真正的
    展示性汇总行性质完全不同。旧实现只要任一单元格是 '-'/'—' 就剔整行，
    造成大面积静默丢数据。
    """
    xlsx = tmp_path / "hero.xlsx"
    _make_xlsx_placeholder(xlsx)
    rows = load_to_db._read_table_rows(
        str(xlsx), "hero", ["id", "hero_name", "full_name", "height_cm"])
    ids = [r[0] for r in rows]
    assert 3 in ids and 4 in ids, f"含 '-' 占位符的明细行被误删: {ids}"
    assert len(rows) == 5, f"应保留全部 5 行, 实得 {len(rows)}"


def test_read_table_rows_still_drops_real_summary_row(tmp_path):
    """收紧后仍须剔除真正的汇总行（合计/总计/小计/Grand Total）。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "sales"
    ws.append(["region", "product", "amount"])
    ws.append(["华东", "A", 100])
    ws.append(["华南", "B", 200])
    ws.append(["合计", "", 300])          # 真汇总行
    ws.append(["总计", "全部", 300])      # 真汇总行
    ws.append(["华北", "C", 50])
    wb.save(str(tmp_path / "sales.xlsx"))
    rows = load_to_db._read_table_rows(
        str(tmp_path / "sales.xlsx"), "sales", ["region", "product", "amount"])
    regions = [r[0] for r in rows]
    assert "合计" not in regions and "总计" not in regions
    assert len(rows) == 3, f"应剔除 2 个汇总行保留 3 行, 实得 {len(rows)}"
