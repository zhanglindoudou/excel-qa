# -*- coding: utf-8 -*-
"""阶段一 Excel 客观结构解析的测试（TDD Task 2）。"""
import os
import sys

import openpyxl
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import parse_excel


def _make_basic_xlsx(path):
    """基础样例：中文表头、数值/日期/文本列、空值与混合类型。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "主表"
    ws.append(["地区", "运量", "日期"])
    ws.append(["华东", 120, "2025-01-01"])
    ws.append(["华北", None, "2025-01-02"])
    ws.append(["", "文本40", "2025-01-03"])
    wb.save(str(path))


# ---- 2.1 文件受理与校验 ----

def test_accepts_xlsx(tmp_path):
    p = tmp_path / "t.xlsx"
    _make_basic_xlsx(p)
    r = parse_excel.parse(str(p))
    assert r["file"]["name"] == "t.xlsx"
    assert isinstance(r["sheets"], list)
    assert r["total_rows"] >= 3


def test_rejects_unsupported(tmp_path):
    p = tmp_path / "t.txt"
    p.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="不支持的格式"):
        parse_excel.parse(str(p))


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        parse_excel.parse(str(tmp_path / "nope.xlsx"))


def test_empty_sheet_skipped(tmp_path):
    p = tmp_path / "t.xlsx"
    _make_basic_xlsx(p)
    wb = openpyxl.load_workbook(str(p))
    wb.create_sheet("空表")
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    assert all(s["name"] != "空表" for s in r["sheets"])


# ---- 2.2 表头启发式与合并单元格 ----

def test_header_not_first_row(tmp_path):
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["2025 年度运量统计"])          # 第1行标题
    ws.append(["数据来源：内部系统"])          # 第2行说明
    ws.append(["地区", "运量"])               # 第3行表头
    ws.append(["华东", 120])
    ws.append(["华北", 90])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    assert r["sheets"][0]["header_row"] == 3  # 1-based


def test_merged_cells_recorded(tmp_path):
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.merge_cells("A1:C1")
    ws["A1"] = "合并表头"
    ws.append(["地区", "运量", "日期"])
    ws.append(["华东", 120, "2025-01-01"])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    assert [1, 1, 1, 3] in r["sheets"][0]["merged_cells"]


# ---- 2.3 字段类型推断 ----

def _single_col_xlsx(path, header, values):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([header])
    for v in values:
        ws.append([v])
    wb.save(str(path))


def test_type_number(tmp_path):
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "数值", [1, 2.5, 3])
    r = parse_excel.parse(str(p))
    assert r["sheets"][0]["fields"]["数值"]["type"] == "number"


def test_type_date(tmp_path):
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "日期", ["2025-01-01", "2025-01-02"])
    r = parse_excel.parse(str(p))
    assert r["sheets"][0]["fields"]["日期"]["type"] == "date"


def test_type_mixed(tmp_path):
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "混合", [1, "文本40"])
    r = parse_excel.parse(str(p))
    assert r["sheets"][0]["fields"]["混合"]["type"] == "mixed"


def test_type_empty(tmp_path):
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "空列", [None, ""])
    r = parse_excel.parse(str(p))
    assert r["sheets"][0]["fields"]["空列"]["type"] == "empty"


# ---- 2.4 统计画像 ----

def test_null_rate(tmp_path):
    p = tmp_path / "t.xlsx"
    _make_basic_xlsx(p)
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["运量"]  # [120, None, "文本40"]
    assert f["null_rate"] == pytest.approx(1 / 3, abs=0.01)


def test_unique_count(tmp_path):
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "地区", ["华东", "华北", "华东"])
    r = parse_excel.parse(str(p))
    assert r["sheets"][0]["fields"]["地区"]["unique_count"] == 2


def test_numeric_range(tmp_path):
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "数值", [10, 20, 5])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["数值"]
    assert f["min"] == 5
    assert f["max"] == 20


def test_multi_sheet_isolated(tmp_path):
    p = tmp_path / "t.xlsx"
    _make_basic_xlsx(p)
    wb = openpyxl.load_workbook(str(p))
    ws = wb.create_sheet("明细")
    ws.append(["id", "值"])
    ws.append([1, 2])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    assert {s["name"] for s in r["sheets"]} == {"主表", "明细"}


# ---- 2.5 .xls 双格式（pandas 读取路径）----

def test_xls_dispatch_uses_pandas(tmp_path, monkeypatch):
    """.xls 无法用 openpyxl 构造真实文件（需 xlwt），故以 monkeypatch pandas.read_excel
    验证 .xls 走 pandas 读取路径（真实 .xls 在 Task 7 端到端验证）。"""
    p = tmp_path / "t.xls"
    p.write_bytes(b"fake-xls")
    captured = {}

    def fake_read_excel(path, sheet_name=None, header=None, engine=None):
        captured["path"] = path
        captured["engine"] = engine
        df = pd.DataFrame([["地区", "运量"], ["华东", 120]])
        return {"Sheet1": df}

    monkeypatch.setattr(parse_excel.pd, "read_excel", fake_read_excel)
    r = parse_excel.parse(str(p))
    assert captured["path"] == str(p)
    assert captured["engine"] == "xlrd"
    assert r["sheets"][0]["name"] == "Sheet1"
    assert r["sheets"][0]["fields"]["运量"]["type"] == "number"


# ---- CLI ----

def test_cli_writes_structure_json(tmp_path, capsys):
    p = tmp_path / "t.xlsx"
    _make_basic_xlsx(p)
    outdir = tmp_path / "work"
    name = "数据集A"
    rc = parse_excel.main(["--input", str(p), "--outdir", str(outdir), "--name", name])
    assert rc == 0
    out = outdir / name / "结构描述.json"
    assert out.exists()


# ---- Task 4: 表头启发式程序化兜底 ----

def test_header_candidates_recorded(tmp_path):
    """结构描述应包含 header_candidates（候选表头行，1-based）。"""
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["标题行"])                     # 非候选（1 个非空）
    ws.append(["年份", "运量"])                # 候选
    ws.append(["华东", 120])
    ws.append(["华北", 90])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    sheet = r["sheets"][0]
    assert "header_candidates" in sheet
    assert sheet["header_row"] in sheet["header_candidates"]
    assert 2 in sheet["header_candidates"]   # 候选表头行（1-based）


def test_header_candidates_multi_row_data_integrity(tmp_path):
    """多候选表头行时，数据完整的真实表头应被选中（而非残留分组表头）。"""
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    # 行1: 残留分组表头（后续只有真实表头一行，然后数据）
    ws.append(["年份", "2026", "LNG接收站名称", "省"])
    # 行2: 真实表头（后续连续数据完整）
    ws.append(["年份", "LNG接收站名称", "省", "LNG进口量（亿方）"])
    ws.append(["2026", "站A", "河北省", 22.73])
    ws.append(["2026", "站B", "广东省", 56.98])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    sheet = r["sheets"][0]
    # 数据完整优先：真实表头（行2）被选中，而非残留分组表头（行1）
    assert sheet["header_row"] == 2
    assert len(sheet["header_candidates"]) >= 2


# ---- Task 1(2026-08-13): 枚举值上限 50→200 ----

def test_enum_values_above_50_injected(tmp_path):
    """51-200 个去重值: 枚举值完整注入(旧上限 50 会返回 None)。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "站名", [f"站{i}" for i in range(55)])
    r = parse_excel.parse(str(p))
    enum = r["sheets"][0]["fields"]["站名"]["枚举值"]
    assert enum is not None
    assert len(enum) == 55


def test_enum_values_capped_at_200(tmp_path):
    """201+ 去重值: 截断为 200。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "站名", [f"站{i}" for i in range(210)])
    r = parse_excel.parse(str(p))
    enum = r["sheets"][0]["fields"]["站名"]["枚举值"]
    assert len(enum) == 200
