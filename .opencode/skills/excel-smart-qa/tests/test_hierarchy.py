# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.hierarchy import pattern_of

def test_pattern_chinese():
    assert pattern_of("一") == ("CHINESE", 0)
    assert pattern_of("十") == ("CHINESE", 0)

def test_pattern_paren():
    assert pattern_of("（一）") == ("PAREN", 0)
    assert pattern_of("(二)") == ("PAREN", 0)

def test_pattern_plain():
    assert pattern_of("1") == ("PLAIN", 0)
    assert pattern_of("26") == ("PLAIN", 0)

def test_pattern_dot():
    assert pattern_of("1.1") == ("DOT", 2)
    assert pattern_of("1.1.1") == ("DOT", 3)

def test_pattern_empty_other():
    assert pattern_of(None) == ("EMPTY", 0)
    assert pattern_of("") == ("EMPTY", 0)
    assert pattern_of("合计") == ("OTHER", 0)
    assert pattern_of("A") == ("LETTER", 0)
    assert pattern_of("①") == ("CIRCLED", 0)

from scripts.hierarchy import classify_rows

def _sheet(name_col_idx=1, seq_col_idx=0):
    return {"name": "S", "header_row": 1, "columns": [
        {"name": "序号", "col_idx": 0}, {"name": name_col_idx and "项目名称", "col_idx": 1}]}

def test_classify_three_levels():
    # 一 → （一） → 1 三级，重名二级组（支线管道出现两次）
    rows = [["一", "建设库"], ["（一）", "支线管道"], ["1", "中俄东线南段"],
            ["（二）", "互联互通"], ["1", "鄂安沧管道"], ["二", "前期库"],
            ["（一）", "支线管道"], ["1", "广东省管网"]]
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 2, 3, 2, 3, 1, 2, 3]
    assert out[0]["path"] == "建设库" and out[0]["parent_path"] is None
    assert out[1]["path"] == "建设库/支线管道"
    assert out[2]["path"] == "建设库/支线管道" and out[2]["is_detail"] is True
    assert out[4]["path"] == "建设库/互联互通"     # 序号 1 重新计数，父级正确
    assert out[6]["path"] == "前期库/支线管道"     # 重名组由完整路径区分
    assert out[7]["path"] == "前期库/支线管道"

def test_classify_empty_seq_leaf():
    # 参考文件 2 形态：序号在上级行，叶子行序号为空
    rows = [["1", "北京"], [None, "燕山石化"], ["2", "天津"],
            [None, "天津石化*"], [None, "大港石化*"], ["22", "重庆"]]
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 2, 1, 2, 2, 1]
    assert out[1]["parent_path"] == "北京" and out[1]["is_detail"] is True
    assert out[4]["parent_path"] == "天津"
    assert out[5]["is_detail"] is False and out[5]["path"] == "重庆"  # 无子行的上级行

def test_classify_level_jump():
    rows = [["一", "A"], ["1", "A1"], ["1.1", "A1.1"]]   # 一 → 1 → 1.1 三级
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 2, 3]

def test_classify_dot_only():
    rows = [["1.1", "A"], ["1.2", "B"], ["2.1", "C"]]    # 只有点分式：平级
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 1, 1]

def test_classify_blank_and_summary_rows():
    rows = [["一", "建设库"], [None, None], ["合计", "总计"],
            ["1", "中俄东线南段"]]
    out = classify_rows(rows, 0, 1)
    # 空白行与合计行不进入层级树（剔除），明细行正常
    assert len(out) == 2 and out[0]["name"] == "建设库" and out[1]["name"] == "中俄东线南段"

from scripts.hierarchy import find_seq_col

def test_find_seq_col_by_name():
    cols = [{"name": "项目名称"}, {"name": "序号"}, {"name": "长度 （公里）"}]
    # 验证闸门需要真实父子关系证据（spec §5.1.1）：序号列含多级别模式
    matrix = [["建设库", "一", None], ["支线管道", "（一）", None], ["中俄东线南段", "1", "600"]]
    assert find_seq_col(cols, matrix) == 1

def test_find_seq_col_fallback_score():
    # 无候选列名 → 按模式占比评分取列（序号在 idx0）
    cols = [{"name": "项目名称"}, {"name": "组"}]
    matrix = [["一", "x"], ["1", "y"], ["（一）", "z"]]
    assert find_seq_col(cols, matrix) == 0

def test_find_seq_col_rejects_flat_serial():
    # 平级流水号 1..100：单一模式、无嵌套 → 验证失败返回 None（防误判闸门）
    cols = [{"name": "序号"}]
    matrix = [[str(i), f"n{i}"] for i in range(1, 101)]
    assert find_seq_col(cols, matrix) is None

def test_find_seq_col_accepts_empty_seq_leaf():
    # 参考文件 2：序号 1..31 + 空序号叶子行 → 验证通过
    cols = [{"name": "序号"}]
    matrix = [[str(i), f"g{i}"] for i in range(1, 11)]
    matrix.extend([[None, f"leaf{i}"] for i in range(20)])
    assert find_seq_col(cols, matrix) == 0

from scripts.hierarchy import build_draft, sum_check

def test_build_draft_two_tables():
    sheet = {"name": "12_支线管道建设库", "columns": [
        {"name": "序号", "col_idx": 0}, {"name": "项目名称", "col_idx": 1},
        {"name": "长度 （公里）", "col_idx": 2}],
        "fields": {"序号": {"type": "mixed"}, "项目名称": {"type": "text"},
                   "长度 （公里）": {"type": "number"}}}
    rows = [{"row": 2, "level": 1, "name": "建设库", "path": "建设库",
             "parent_path": None, "is_detail": False},
            {"row": 4, "level": 3, "name": "中俄东线南段", "path": "建设库/支线管道",
             "parent_path": "建设库/支线管道", "is_detail": True}]
    draft = build_draft(sheet, rows, 0)
    assert draft["groups_table"] == "12_支线管道建设库_groups"
    assert draft["detail_table"] == "12_支线管道建设库"
    g_names = [c["字段名"] for c in draft["groups_columns"]]
    assert "id" in g_names and "路径" in g_names and "层级级别" in g_names
    d_names = [c["字段名"] for c in draft["detail_columns"]]
    assert "路径" in d_names and "长度 （公里）" in d_names
    # 派生列标记
    by_name = {c["字段名"]: c for c in draft["detail_columns"]}
    assert by_name["路径"]["派生"] == "path" and by_name["路径"]["源列"] is None
    assert by_name["长度 （公里）"]["派生"] is None and by_name["长度 （公里）"]["源列"] == "长度 （公里）"

def test_sum_check_total_vs_attribute():
    # 建设库行长度=1000 = 全部叶子后代之和（600+400）→ total；
    # 前期库行 1000 ≠ 叶子之和 500 → attribute；支线管道行无值 → 不参与
    # matrix 为含表头的 values_only 原始矩阵（Excel 行 N = matrix[N-1]）
    matrix = [["序号", "项目名称", "长度 （公里）"], [None, "建设库", "1000"],
              [None, "支线管道", None], [None, "中俄东线南段", "600"],
              [None, "鄂安沧管道", "400"], [None, "前期库", "1000"],
              [None, "深圳LNG外输管道", "500"]]
    rows = [{"row": 2, "level": 1, "is_detail": False, "path": "建设库", "parent_path": None},
            {"row": 3, "level": 2, "is_detail": False, "path": "建设库/支线管道", "parent_path": "建设库"},
            {"row": 4, "level": 3, "is_detail": True, "path": "建设库/支线管道", "parent_path": "建设库/支线管道"},
            {"row": 5, "level": 3, "is_detail": True, "path": "建设库/支线管道", "parent_path": "建设库/支线管道"},
            {"row": 6, "level": 1, "is_detail": False, "path": "前期库", "parent_path": None},
            {"row": 7, "level": 3, "is_detail": True, "path": "前期库/干线管道", "parent_path": "前期库/干线管道"}]
    columns = [{"name": "序号", "col_idx": 0}, {"name": "项目名称", "col_idx": 1},
               {"name": "长度 （公里）", "col_idx": 2}]
    sc = sum_check(matrix, rows, [2], columns)
    assert sc["2"]["长度 （公里）"] == "total"
    assert sc["6"]["长度 （公里）"] == "attribute"
    assert "3" not in sc   # 无值的层级行不参与
