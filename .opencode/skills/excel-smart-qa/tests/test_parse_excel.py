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


# ---- P0-3: 带单位数值列识别 ----

def test_unit_column_detected(tmp_path):
    """'30天'/'35天' 文本列 → 识别为带单位数值列（数值单位=天）。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "寒假天数", ["30天", "35天", "40天"])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["寒假天数"]
    assert f["数值单位"] == "天"


def test_percent_column_detected(tmp_path):
    """'18.21%'/'9.5%' → 识别单位 '%'。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "占比", ["18.21%", "9.5%", "3%"])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["占比"]
    assert f["数值单位"] == "%"


def test_plain_text_no_unit(tmp_path):
    """普通文本列 → 无 数值单位 键。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "地区", ["华东", "华北", "华南"])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["地区"]
    assert f.get("数值单位") is None


def test_sparse_unit_suffix_no_false_positive(tmp_path):
    """仅少数值带单位后缀的文本列 → 不识别为单位列（防误判自由文本）。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "备注", ["30天", "正常", "异常", "待定", "完成"])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["备注"]
    assert f.get("数值单位") is None


def test_code_like_text_no_unit(tmp_path):
    """编码类文本（L485M(X52M)）不以数字开头 → 不识别为单位列。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "牌号", ["L485M(X52M)", "L360M(X52M)", "L485(X70)"])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["牌号"]
    assert f.get("数值单位") is None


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
    """201+ 去重值(>100): 判定为 free_text, 枚举值取排序前 50 示例(不再截断 200)。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "站名", [f"站{i}" for i in range(210)])
    r = parse_excel.parse(str(p))
    enum = r["sheets"][0]["fields"]["站名"]["枚举值"]
    assert r["sheets"][0]["fields"]["站名"]["枚举判定"] == "free_text"
    assert len(enum) == 50


# ---- Task(2026-08-14): 说明行+空行+真表头结构（天然气管线入库失败复现）----

def test_header_after_partial_note_row_and_blank(tmp_path):
    """标题行 + 半行说明 + 空行 + 真表头 → 选中真表头行。

    复现「全国已建及规划天然气管线信息表.xlsx」入库失败：
    第2行是半行说明（所属主体枚举/是否删除），第3行全空，第4行才是真表头。
    旧逻辑按「下方数据完整性」评分，说明行因包含真表头行+全部数据而错胜，
    导致真实列名（管线长度（公里）等）丢失 → 分析1 UNKNOWN_COLUMN 连环失败。
    """
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["全国已建及规划天然气管线信息表"])              # 行1 大标题
    ws.append(["管线名称", None, None, "所属主体",
               "中石化,中石油,中海油", None, "是否删除", 0])   # 行2 半行说明
    ws.append([None, None, None, None, None, None, None, None])  # 行3 空行
    ws.append(["管线名称", "所属主体", "管线长度（公里）",
               "设计输量（亿方/年）", "管径（毫米）", "管材",
               "壁厚（毫米）", "等级"])                        # 行4 真表头
    ws.append(["丁山页岩气外输管道", "中石化", 32.1, 19.2, None,
               None, 6.4, "主干层"])                           # 行5 数据
    ws.append(["七台河-桂木斯-鹤岗支线", "国家管网集团", 182, 10.78,
               None, None, 6.4, "主干层"])                     # 行6 数据
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    sheet = r["sheets"][0]
    assert sheet["header_row"] == 4  # 1-based：真表头行
    cols = [c["name"] for c in sheet["columns"]]
    assert "管线长度（公里）" in cols
    assert "所属主体" in cols


# ---- Task 2(2026-08-14): 字段枚举统计与判定 ----

def test_enum_judgement_small_value_set(tmp_path):
    """文本字段 3 个不同值 → 枚举判定 enum，枚举值含全部 3 个值。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "等级", ["A级", "B级", "C级"])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["等级"]
    assert f["枚举判定"] == "enum"
    assert set(f["枚举值"]) == {"A级", "B级", "C级"}


def test_enum_judgement_large_value_set(tmp_path):
    """文本字段 150 个不同值（>100）→ 枚举判定 free_text，枚举值取前 50 示例。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "站名", [f"站{i:03d}" for i in range(150)])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["站名"]
    assert f["枚举判定"] == "free_text"
    assert len(f["枚举值"]) == 50


def test_enum_judgement_numeric_skipped(tmp_path):
    """数字字段 → 枚举判定 skip，枚举值清空为 []。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "运量", [120, 130, 140])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["运量"]
    assert f["枚举判定"] == "skip"
    assert f["枚举值"] == []


def test_enum_judgement_date_skipped(tmp_path):
    """日期字段 → 枚举判定 skip。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "日期", ["2026-08-14", "2026-08-15"])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["日期"]
    assert f["type"] == "date"
    assert f["枚举判定"] == "skip"


def test_enum_judgement_contains_null(tmp_path):
    """文本字段含空行（None）→ 含空值 true；无空值 → 含空值 false。"""
    p1 = tmp_path / "with_null.xlsx"
    _single_col_xlsx(p1, "等级", ["A级", None, "B级"])
    r1 = parse_excel.parse(str(p1))
    assert r1["sheets"][0]["fields"]["等级"]["含空值"] is True
    p2 = tmp_path / "no_null.xlsx"
    _single_col_xlsx(p2, "等级", ["A级", "B级", "C级"])
    r2 = parse_excel.parse(str(p2))
    assert r2["sheets"][0]["fields"]["等级"]["含空值"] is False


def test_enum_judgement_null_heavy_still_enum(tmp_path):
    """文本字段 95% 空值 + 3 个不同值 → 枚举判定仍为 enum，且含空值 true。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "等级", [None] * 57 + ["A级", "B级", "C级"])
    r = parse_excel.parse(str(p))
    f = r["sheets"][0]["fields"]["等级"]
    assert f["含空值"] is True
    assert f["枚举判定"] == "enum"


# ---- 枚举值 strip 统一（入库 strip 后两端一致，2026-08-14）----

def test_enum_values_stripped_whitespace(tmp_path):
    """枚举值去重前 strip：带尾随空格的值与无空格值合并为一个枚举值。

    背景：入库已 strip（'L360M(X52M) ' → 'L360M(X52M)'），但枚举值未 strip
    导致 19 个枚举值 vs 库内 18 个，= 匹配带空格值查不到数据。
    """
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["管材", "长度"])
    ws.append(["L360M(X52M)", 1])
    ws.append(["L360M(X52M) ", 2])   # 带尾随空格
    ws.append(["L485M(X70M)", 3])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    fields = r["sheets"][0]["fields"]["管材"]
    assert fields["unique_count"] == 2          # 合并后 2 个
    assert fields["枚举值"] == ["L360M(X52M)", "L485M(X70M)"]  # 无空格


# ---- 无效值识别（状态类枚举，2026-08-14）----

def test_invalid_values_identified(tmp_path):
    """枚举字段识别无效值：已取消/退货 → 「无效值」列表。"""
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["订单状态", "金额"])
    ws.append(["已完成", 100])
    ws.append(["处理中", 80])
    ws.append(["已取消", 50])
    ws.append(["退货", 30])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    fields = r["sheets"][0]["fields"]["订单状态"]
    assert fields["无效值"] == ["已取消", "退货"]
    assert fields["枚举判定"] == "enum"


def test_invalid_values_prefix_exception(tmp_path):
    """前缀例外：未/待/在 开头的值不算无效（未取消=有效、待审核=处理中）。"""
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["状态", "值"])
    ws.append(["未取消", 1])
    ws.append(["待审核", 2])
    ws.append(["在售", 3])
    ws.append(["已取消", 4])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    fields = r["sheets"][0]["fields"]["状态"]
    assert fields["无效值"] == ["已取消"]


def test_invalid_values_empty_when_none(tmp_path):
    """无无效语义值 → 「无效值」为空列表。"""
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["等级", "值"])
    ws.append(["主干层", 1])
    ws.append(["干线层", 2])
    ws.append(["支线层", 3])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    fields = r["sheets"][0]["fields"]["等级"]
    assert fields["无效值"] == []


def test_invalid_values_english(tmp_path):
    """英文无效词识别（Canceled/Deleted）。"""
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["status", "v"])
    ws.append(["Completed", 1])
    ws.append(["Canceled", 2])
    ws.append(["Pending", 3])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    fields = r["sheets"][0]["fields"]["status"]
    assert fields["无效值"] == ["Canceled"]


def test_invalid_values_only_for_status_columns(tmp_path):
    """无效值识别仅限状态类列名（状态/status/阶段/审核等）。

    背景：remark 备注列的枚举值「质量问题退货」命中关键词「退货」被误判为
    无效值，说明书标注「统计默认排除」→ LLM 据此过滤，确认收入从 125.63 万
    虚减到 82.86 万。备注/类别等非状态列不得做无效值识别。
    """
    p = tmp_path / "t.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["备注", "产品类别", "订单状态", "金额"])
    ws.append(["质量问题退货", "网络设备", "已完成", 100])
    ws.append(["重复下单", "网络设备", "退货", 80])
    ws.append(["客户需求变更", "软件产品", "已取消", 50])
    wb.save(str(p))
    r = parse_excel.parse(str(p))
    fields = r["sheets"][0]["fields"]
    # 备注列：值含「退货」但不做无效值识别（非状态列）
    assert fields["备注"]["无效值"] == []
    # 类别列：同样不识别
    assert fields["产品类别"]["无效值"] == []
    # 状态列：正常识别
    assert fields["订单状态"]["无效值"] == ["已取消", "退货"]


# ---- 层级结构识别接线（spec 2026-08-15-hierarchy-excel-ingest-design.md §5.1）----

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "hierarchy")


def test_hierarchy_pipeline_file1(tmp_path):
    """参考文件 1：一/（一）/1 三级，上级行无数据。"""
    src = os.path.join(FIXTURES, "12_支线管道建设库.xlsx")
    out = os.path.join(tmp_path, "out.xlsx")
    with open(src, "rb") as f:
        data = f.read()
    with open(out, "wb") as f:
        f.write(data)
    r = parse_excel.parse(out, "12_支线管道建设库.xlsx")
    s = r["sheets"][0]
    h = s["hierarchy"]
    assert h["seq_col"] == "序号"
    levels = [x["level"] for x in h["rows"]]
    assert levels == [1, 2, 3, 3, 3, 2, 3, 1, 2, 3, 3, 2, 3, 3, 2, 3]
    assert h["rows"][0]["path"] == "建设库"
    assert h["rows"][1]["path"] == "建设库/支线管道"
    assert h["rows"][2]["is_detail"] is True
    assert h["draft"]["groups_table"] == "12_支线管道建设库_groups"
    assert h["rows"][0]["row"] == 2  # Excel 绝对行号（数据区偏移正确）
    # 层级行序号是 一/（一），明细行是 1/2/3


def test_hierarchy_pipeline_file2(tmp_path):
    """参考文件 2：上级行带合计数据 + 空序号叶子行 + 无子行上级行。"""
    src = os.path.join(FIXTURES, "17_炼厂加工量预测.xlsx")
    out = os.path.join(tmp_path, "out.xlsx")
    with open(src, "rb") as f:
        data = f.read()
    with open(out, "wb") as f:
        f.write(data)
    r = parse_excel.parse(out, "17_炼厂加工量预测.xlsx")
    s = r["sheets"][0]
    h = s["hierarchy"]
    assert h["seq_col"] == "序号"
    detail = [x for x in h["rows"] if x["is_detail"]]
    nodes = [x for x in h["rows"] if not x["is_detail"]]
    assert len(detail) > 0 and len(nodes) > 0
    assert nodes[0]["level"] == 1
    assert detail[0]["level"] == 2 and detail[0]["parent_path"] == nodes[0]["path"]
    assert h["rows"][0]["row"] == 2  # Excel 绝对行号（数据区偏移正确）
    # 合计校验：天津行 = 子行之和 → total（sum_check 值 dict 中某数值列标 total）
    assert any(row_sc.get("2026年") == "total" for row_sc in h["sum_check"].values())
    # M2: 序号列是层级标识非数值指标，不参与合计校验（无「序号: attribute」噪音）
    assert all("序号" not in row_sc for row_sc in h["sum_check"].values())


def test_hierarchy_absent_for_flat(tmp_path):
    """平级流水号表不输出 hierarchy 键（向后兼容）。"""
    out = tmp_path / "flat.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["序号", "名称", "数值"])
    for i in range(1, 40):
        ws.append([i, f"行{i}", i * 1.5])
    wb.save(out)
    r = parse_excel.parse(str(out))
    assert "hierarchy" not in r["sheets"][0]


# ---- 性能：表头启发式的 O(n²) 回归（BIRD california_schools 入库超时）----

def _make_wide_xlsx(path, n_rows=8000, n_cols=25):
    """宽表：表头唯一，数据值高基数（每格几乎唯一），模拟 BIRD 级真实表。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([f"列{i}" for i in range(n_cols)])
    for r in range(n_rows):
        ws.append([f"v_{r}_{c}" if c % 3 else r * 7 + c for c in range(n_cols)])
    wb.save(str(path))


def test_header_heuristic_is_linear_time(tmp_path):
    """_header_heuristic 在大表上必须线性开销，不得随行数平方增长。

    复现 BIRD california_schools.schools（17686 行 × 49 列）入库超时：
    旧实现对每个候选行都重建「下方全部值集合」→ O(rows²)，单 sheet 即 >200s，
    叠加后超过 ingest 的 600s 硬超时。
    断言用比值而非绝对阈值：行数 ×4 时耗时增幅应远小于平方（< 8 倍）。
    """
    import time

    def t_ms(rows):
        p = tmp_path / f"w_{rows}.xlsx"
        _make_wide_xlsx(p, n_rows=rows, n_cols=12)
        from scripts.parse_excel import _parse_xlsx
        st = time.time()
        _parse_xlsx(str(p))
        return time.time() - st

    t_small = t_ms(1000)
    t_big = t_ms(4000)
    # 线性期望 ≈4x；留余量到 8x（平方则 ≈16x）
    assert t_big < max(t_small * 8.0, 20.0), (
        f"疑似 O(n²)：1000 行 {t_small:.2f}s → 4000 行 {t_big:.2f}s "
        f"(比值 {t_big / max(t_small, 1e-6):.1f})")


def test_header_heuristic_optimization_equivalence(tmp_path):
    """优化后的 likeness/完整性计算须与朴素 O(n²) 参考实现逐候选一致。

    防止「为提速改变语义」：在随机小表上把新实现的两个评分函数与
    朴素全量重算对照，必须完全相等。
    """
    import random

    random.seed(7)
    rows = []
    rows.append(["标题", None])                 # 非候选（仅 1 非空）
    for _ in range(30):
        row = [random.choice(["a", "b", "c", "", None, str(random.randint(0, 9))])
               for _ in range(4)]
        rows.append(row)
    rows.append(["年份", "运量", "地区", "备注"])   # 真表头
    rows.append(["2026", 1, "华东", "x"])
    rows.append(["2027", 2, "华北", "y"])

    def naive_likeness(idx):
        nonempty = [c for c in rows[idx] if not parse_excel._is_empty(c)]
        if not nonempty:
            return 0.0
        below = {parse_excel._serialize(c)
                 for r in rows[idx + 1:] for c in r
                 if not parse_excel._is_empty(c)}
        return sum(1 for c in nonempty
                   if parse_excel._serialize(c) not in below) / len(nonempty)

    def naive_completeness(idx):
        total = 0
        for r in rows[idx + 1:]:
            if not any(not parse_excel._is_empty(c) for c in r):
                continue
            total += sum(1 for c in r if not parse_excel._is_empty(c))
        return total

    got_sel, got_cands = parse_excel._header_heuristic([list(r) for r in rows])
    cands = [i for i, r in enumerate(rows)
             if sum(1 for c in r if not parse_excel._is_empty(c)) >= 2
             and any(not parse_excel._is_empty(c) for rr in rows[i + 1:] for c in rr)
             and naive_likeness(i) > 0.5]
    assert got_cands == cands, (got_cands, cands)
    exp_sel = max(cands, key=lambda i: (naive_likeness(i), naive_completeness(i)))
    assert got_sel == exp_sel, (got_sel, exp_sel)


# ---- code-column-detection T1: _is_code_like 编码列形态判定 ----

def test_is_code_like_leading_zero_fixed_length():
    """NCESDist 型：全前导零定长编码 → True。"""
    assert parse_excel._is_code_like(['0691051', '0691052']) is True


def test_is_code_like_partial_leading_zero_short():
    """DOC 型：部分值有前导零（≥1 个即算）→ True。"""
    assert parse_excel._is_code_like(['00', '01', '02', '78']) is True


def test_is_code_like_plain_numbers_no_leading_zero():
    """Enrollment 型：纯数字无前导零 → False。"""
    assert parse_excel._is_code_like(['1200', '350', '99']) is False


def test_is_code_like_avg_score_values():
    """AvgScrRead 型：真实数值不会以 0 打头 → False。"""
    assert parse_excel._is_code_like(['450', '500']) is False


def test_is_code_like_with_letters():
    """含字母非纯数字串 → False。"""
    assert parse_excel._is_code_like(['A1', 'B2']) is False


def test_is_code_like_decimals_excluded():
    """小数被 isdigit 排除 → False。"""
    assert parse_excel._is_code_like(['3.5', '2.0']) is False


def test_is_code_like_empty_and_single_value():
    """空集合/少于 2 值 → False。"""
    assert parse_excel._is_code_like([]) is False
    assert parse_excel._is_code_like(['5']) is False


def test_code_like_on_real_bird_california_schools():
    """集成验收：真实 BIRD california_schools 各编码列 code_like=True，普通数值列 False。"""
    import os
    p = "/data/excel-smart-qa/scripts/eval/data/bird/excel/california_schools.xlsx"
    if not os.path.exists(p):
        pytest.skip("BIRD 数据未下载")
    st = parse_excel._parse_xlsx(p)
    by = {}
    for sh in st["sheets"]:
        for c, f in sh["fields"].items():
            by.setdefault(c, f.get("code_like"))
    # 编码列应 True
    for c in ["CDSCode", "County Code", "School Code", "NCESDist", "NCESSchool", "DOC", "SOC"]:
        assert by.get(c) is True, f"{c} 应为编码列 code_like=True, 实得 {by.get(c)}"
    # 普通数值列应 False
    for c in ["Enrollment (K-12)", "AvgScrRead"]:
        assert by.get(c) is False, f"{c} 不应为编码列, 实得 {by.get(c)}"
