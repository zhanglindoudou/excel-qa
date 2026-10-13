# -*- coding: utf-8 -*-
import sys, os, re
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

def test_classify_three_levels():
    # 一 → （一） → 1 三级，重名二级组（支线管道出现两次）
    rows = [["一", "建设库"], ["（一）", "支线管道"], ["1", "中俄东线南段"],
            ["（二）", "互联互通"], ["1", "鄂安沧管道"], ["二", "前期库"],
            ["（一）", "支线管道"], ["1", "广东省管网"]]
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 2, 3, 2, 3, 1, 2, 3]
    assert out[0]["path"] == "建设库" and out[0]["parent_path"] is None
    assert out[1]["path"] == "建设库/支线管道"
    assert out[2]["path"] == "建设库/支线管道/中俄东线南段" and out[2]["is_detail"] is True
    assert out[4]["path"] == "建设库/互联互通/鄂安沧管道"  # 序号 1 重新计数，父级正确
    assert out[6]["path"] == "前期库/支线管道"     # 重名组由完整路径区分
    assert out[7]["path"] == "前期库/支线管道/广东省管网"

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


def test_classify_dot_mixed_depth():
    """最终审查 I1：DOT 混合深度——1.2 后出现更深段数 1.2.1 时按「最近满足前驱行
    级别+1」定级（旧实现复用首见级别 2，1.2.1 被判与 1.2 同级 → 数据归属错误）。"""
    rows = [["1", "A"], ["1.1", "A1"], ["1.2", "A2"], ["1.2.1", "A21"],
            ["2", "B"], ["2.1", "B1"]]
    out = classify_rows(rows, 0, 1)
    assert [r["level"] for r in out] == [1, 2, 2, 3, 1, 2]
    assert out[3]["name"] == "A21" and out[3]["level"] == 3
    assert out[3]["parent_path"] == "A/A2"     # 父级 = 1.2
    assert out[3]["is_detail"] is True
    assert out[3]["path"] == "A/A2/A21"        # 明细行 path 含自身名（完整路径）
    assert out[1]["parent_path"] == "A" and out[5]["parent_path"] == "B"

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

def test_find_seq_col_rejects_full_numeric_metric_no_empty():
    # 欧洲杯球队 bug: 「场均进球」列值 0.3/2/0.3/0.3/2，DOT+PLAIN两模式且无空单元格。
    # 满值数值指标列不是层级序号（无合并单元格的空序号叶子），必须拒绝。
    cols = [{"name": "名次"}, {"name": "场均进球"}]
    matrix = [
        [1, 0.3],
        [33, 2],
        [5, 0.3],
        [8, 0.3],
        [12, 2],
    ]
    assert find_seq_col(cols, matrix) is None

def test_detect_hierarchy_rejects_fully_populated_sheet():
    # 端到端：全填充、无空序号的 sheet 不得判为层级表
    from scripts.hierarchy import detect_hierarchy
    cols = [{"name": "名次", "col_idx": 0}, {"name": "球队id", "col_idx": 1},
            {"name": "场均积分", "col_idx": 2}, {"name": "场均进球", "col_idx": 3}]
    matrix = [
        ["名次", "球队id", "场均积分", "场均进球"],
        [1, "a", 0.5, 0.3],
        [33, "b", 1.5, 2],
        [5, "c", 0.8, 0.3],
        [8, "d", 1.2, 0.3],
        [12, "e", 2.0, 2],
    ]
    sheet = {"name": "球队欧冠赛事", "columns": cols, "fields": {},
             "data_range": {"start_row": 2}}
    assert detect_hierarchy(sheet, matrix) is None

def test_find_seq_col_tie_first_wins():
    # 两列都通过验证且占比同为 1.0（项目列 3 级模式 / 数量列 PLAIN+空叶）→ 取先出现的列（F4）
    cols = [{"name": "项目"}, {"name": "数量"}]
    matrix = [["一", "1"], ["（一）", "2"], ["1", None], ["二", "3"]]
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
    assert "路径" in d_names and "长度_公里" in d_names
    assert "长度 （公里）" not in d_names   # I1：原始列名须确定性清洗为 SQL 合法标识符
    assert len(set(d_names)) == len(d_names)   # 无重复列（修复 F1：_src_cols 跳过 base 已含字段）
    # 派生列标记
    by_name = {c["字段名"]: c for c in draft["detail_columns"]}
    assert by_name["路径"]["派生"] == "path" and by_name["路径"]["源列"] is None
    assert by_name["长度_公里"]["派生"] is None and by_name["长度_公里"]["源列"] == "长度 （公里）"
    assert by_name["序号"]["字段类型"] == "VARCHAR" and by_name["序号"]["长度"] == 20   # base 固定类型不被 _src_cols 覆盖


def test_build_draft_sanitizes_field_names():
    """I1：源自原始列名的字段名确定性清洗——空格/全角括号→下划线、连续下划线折叠、
    碰撞追加 _2/_3、全非法字符回退「列{列位置+1}」；源列保持原始列名，base 固定名不变。"""
    sheet = {"name": "12_支线管道建设库", "columns": [
        {"name": "序号", "col_idx": 0}, {"name": "项目 名称", "col_idx": 1},
        {"name": "长度  （公里）", "col_idx": 2}, {"name": "长度（公里）", "col_idx": 3},
        {"name": "◇◇", "col_idx": 4}],
        "fields": {"序号": {"type": "mixed"}, "项目 名称": {"type": "text"},
                   "长度  （公里）": {"type": "number"}, "长度（公里）": {"type": "number"},
                   "◇◇": {"type": "number"}}}
    rows = [{"row": 2, "level": 1, "name": "建设库", "path": "建设库",
             "parent_path": None, "is_detail": False},
            {"row": 4, "level": 3, "name": "中俄东线南段", "path": "建设库/支线管道",
             "parent_path": "建设库/支线管道", "is_detail": True}]
    draft = build_draft(sheet, rows, 0)
    g = {c["字段名"]: c for c in draft["groups_columns"]}
    d = {c["字段名"]: c for c in draft["detail_columns"]}
    # 清洗：空格/全角括号 → 下划线；连续非法字符折叠为单个下划线（原列名含两个空格）
    assert "项目_名称" in d and "长度_公里" in d
    assert "长度  （公里）" not in d and "长度（公里）" not in d and "长度__公里" not in d
    # 碰撞去重：长度（公里）与 长度  （公里） 清洗后重名 → _2
    assert "长度_公里_2" in d
    # 全非法字符列 → 回退「列{列位置+1}」（列表位置 4 → 列5）
    assert "列5" in d
    # 源列保持原始列名（单元格映射依赖源列，不得清洗）
    assert d["长度_公里"]["源列"] == "长度  （公里）"
    assert d["长度_公里_2"]["源列"] == "长度（公里）"
    assert d["项目_名称"]["源列"] == "项目 名称"
    assert d["列5"]["源列"] == "◇◇"
    # base 固定名不变
    assert g["id"]["字段名"] == "id" and g["序号"]["字段名"] == "序号"
    assert g["层级级别"]["字段名"] == "层级级别"
    assert g["父级名称"]["字段名"] == "父级名称" and g["路径"]["字段名"] == "路径"
    assert d["父级名称"]["字段名"] == "父级名称" and d["路径"]["字段名"] == "路径"
    # 无重复字段名
    d_names = [c["字段名"] for c in draft["detail_columns"]]
    assert len(set(d_names)) == len(d_names)

def test_build_draft_name_col_collides_with_derived():
    """M4：名称列字面为派生固定名「路径」→ 派生固定名先占用 used 再清洗来源列名
    （名称列 → 路径_2），draft 无重复字段名，派生列标记不丢。"""
    sheet = {"name": "S", "columns": [
        {"name": "序号", "col_idx": 0}, {"name": "路径", "col_idx": 1}],
        "fields": {"序号": {"type": "mixed"}, "路径": {"type": "text"}}}
    rows = [{"row": 1, "level": 1, "name": "A", "path": "A",
             "parent_path": None, "is_detail": False}]
    draft = build_draft(sheet, rows, 0)
    g = [c["字段名"] for c in draft["groups_columns"]]
    d = [c["字段名"] for c in draft["detail_columns"]]
    assert len(g) == len(set(g)), f"层级表重复字段名: {g}"
    assert len(d) == len(set(d)), f"明细表重复字段名: {d}"
    # 派生「路径」保留固定名；名称列 → 路径_2（源列保持原始列名）
    assert "路径" in g and "路径_2" in g
    assert "路径" in d and "路径_2" in d
    by_name = {c["字段名"]: c for c in draft["detail_columns"]}
    assert by_name["路径"]["派生"] == "path" and by_name["路径"]["源列"] is None
    assert by_name["路径_2"]["派生"] is None and by_name["路径_2"]["源列"] == "路径"

def test_build_draft_sanitizes_table_names():
    """M5：表名清洗——sheet 名含空格/全角括号（如「投资 明细（2026）」）时
    表名经 _clean_field_name 清洗为 SQL 合法标识符，层级表/明细表名与 draft 一致。"""
    sheet = {"name": "投资 明细（2026）", "columns": [
        {"name": "序号", "col_idx": 0}, {"name": "项目名称", "col_idx": 1}],
        "fields": {"序号": {"type": "mixed"}, "项目名称": {"type": "text"}}}
    rows = [{"row": 1, "level": 1, "name": "A", "path": "A",
             "parent_path": None, "is_detail": False}]
    draft = build_draft(sheet, rows, 0)
    assert draft["detail_table"] == "投资_明细_2026"
    assert draft["groups_table"] == "投资_明细_2026_groups"
    identifier = re.compile(r"^[一-鿿A-Za-z0-9_]+$")
    assert identifier.match(draft["detail_table"]) and identifier.match(draft["groups_table"])
    # 表名清洗后 render 的 _safe_identifier 不再抛 ValueError（e2e 全链路兜底）
    from scripts.render_assets import _safe_identifier
    _safe_identifier(draft["detail_table"], "表名")
    _safe_identifier(draft["groups_table"], "表名")

def test_sum_check_total_vs_attribute():
    # 建设库行长度=1000 = 全部叶子后代之和（600+400）→ total；
    # 支线管道（中间级组行）1000 = 其直接叶子之和 → total（前缀匹配天然覆盖）；
    # 前期库行 1000 ≠ 叶子之和 500 → attribute；华东库行无值 → 不参与
    # matrix 为含表头的 values_only 原始矩阵（Excel 行 N = matrix[N-1]）
    matrix = [["序号", "项目名称", "长度 （公里）"], [None, "建设库", "1000"],
              [None, "支线管道", "1000"], [None, "中俄东线南段", "600"],
              [None, "鄂安沧管道", "400"], [None, "前期库", "1000"],
              [None, "深圳LNG外输管道", "500"], [None, "华东库", None],
              [None, "华东管道一", "300"]]
    rows = [{"row": 2, "level": 1, "is_detail": False, "path": "建设库", "parent_path": None},
            {"row": 3, "level": 2, "is_detail": False, "path": "建设库/支线管道", "parent_path": "建设库"},
            {"row": 4, "level": 3, "is_detail": True, "path": "建设库/支线管道/中俄东线南段", "parent_path": "建设库/支线管道"},
            {"row": 5, "level": 3, "is_detail": True, "path": "建设库/支线管道/鄂安沧管道", "parent_path": "建设库/支线管道"},
            {"row": 6, "level": 1, "is_detail": False, "path": "前期库", "parent_path": None},
            {"row": 7, "level": 3, "is_detail": True, "path": "前期库/干线管道/深圳LNG外输管道", "parent_path": "前期库/干线管道"},
            {"row": 8, "level": 1, "is_detail": False, "path": "华东库", "parent_path": None},
            {"row": 9, "level": 2, "is_detail": True, "path": "华东库/华东管道一", "parent_path": "华东库/华东管道一"}]
    columns = [{"name": "序号", "col_idx": 0}, {"name": "项目名称", "col_idx": 1},
               {"name": "长度 （公里）", "col_idx": 2}]
    sc = sum_check(matrix, rows, [2], columns)
    assert sc["2"]["长度 （公里）"] == "total"
    assert sc["3"]["长度 （公里）"] == "total"   # 中间级组行（F2）
    assert sc["6"]["长度 （公里）"] == "attribute"
    assert "8" not in sc   # 无值的层级行不参与

def test_sum_check_col_name_by_col_idx():
    """M6：start_col>0 时 sum_check 键按 col_idx 查列名——而非 columns 列表位置
    （旧实现把「数值」错写成数字串「3」，LLM 口径标注失真）。"""
    matrix = [
        [None, "序号", "项目名称", "数值"],
        [None, "一", "建设库", 1000],
        [None, "1", "中俄东线南段", 600],
        [None, "2", "陕京四线增输工程", 400],
    ]
    rows = [{"row": 2, "level": 1, "is_detail": False, "path": "建设库", "parent_path": None},
            {"row": 3, "level": 2, "is_detail": True, "path": "建设库/中俄东线南段",
             "parent_path": "建设库/中俄东线南段"},
            {"row": 4, "level": 2, "is_detail": True, "path": "建设库/陕京四线增输工程",
             "parent_path": "建设库/陕京四线增输工程"}]
    columns = [{"name": "序号", "col_idx": 1}, {"name": "项目名称", "col_idx": 2},
               {"name": "数值", "col_idx": 3}]
    sc = sum_check(matrix, rows, [3], columns)
    assert sc["2"] == {"数值": "total"}, f"sum_check 键应为列名「数值」: {sc}"

from scripts.hierarchy import draft_errors

_DRAFT_COLS = [
    {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
    {"字段名": "路径", "字段类型": "VARCHAR", "长度": 500, "源列": None, "派生": "path"},
]

def _struct_with_hierarchy(groups_cols=None, detail_cols=None):
    draft = {"groups_table": "S_groups", "detail_table": "S",
             "groups_columns": groups_cols if groups_cols is not None else _DRAFT_COLS,
             "detail_columns": detail_cols if detail_cols is not None else []}
    return {"sheets": [{"name": "S", "hierarchy": {"draft": draft}}]}

def test_draft_errors_ok():
    # 与程序草案完全一致的 tables（含 build_draft 去重后的列清单）→ 无错误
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
    tables = [{"表名": draft["groups_table"], "columns": draft["groups_columns"]},
              {"表名": draft["detail_table"], "columns": draft["detail_columns"]}]
    struct = {"sheets": [{"name": sheet["name"], "hierarchy": {"draft": draft}}]}
    assert draft_errors(struct, tables) == []

def test_draft_errors_table_missing():
    # groups 表缺失 → HIER_TABLE_MISSING
    struct = _struct_with_hierarchy()
    errs = draft_errors(struct, [{"表名": "S", "columns": []}])
    assert any(e["code"] == "HIER_TABLE_MISSING" and "S_groups" in e["message"] for e in errs)

def test_draft_errors_col_missing():
    # 缺字段 → HIER_COL_MISSING
    struct = _struct_with_hierarchy()
    tables = [{"表名": "S_groups", "columns": [{"字段名": "id", "字段类型": "INT", "源列": None}]},
              {"表名": "S", "columns": []}]
    errs = draft_errors(struct, tables)
    assert any(e["code"] == "HIER_COL_MISSING" and "路径" in e["message"] for e in errs)

def test_draft_errors_col_mismatch():
    # 字段类型与草案不一致 → HIER_COL_MISMATCH
    struct = _struct_with_hierarchy()
    tables = [{"表名": "S_groups", "columns": [{"字段名": "id", "字段类型": "BIGINT", "源列": None},
                                                {"字段名": "路径", "字段类型": "VARCHAR", "长度": 500, "源列": None}]},
              {"表名": "S", "columns": []}]
    errs = draft_errors(struct, tables)
    assert any(e["code"] == "HIER_COL_MISMATCH" and "id" in e["message"] for e in errs)

def test_draft_errors_col_extra():
    # 草案外多字段 → HIER_COL_EXTRA
    struct = _struct_with_hierarchy()
    tables = [{"表名": "S_groups", "columns": [{"字段名": "id", "字段类型": "INT", "源列": None},
                                                {"字段名": "路径", "字段类型": "VARCHAR", "长度": 500, "源列": None},
                                                {"字段名": "额外列", "字段类型": "TEXT", "源列": None}]},
              {"表名": "S", "columns": []}]
    errs = draft_errors(struct, tables)
    assert any(e["code"] == "HIER_COL_EXTRA" and "额外列" in e["message"] for e in errs)

from scripts.hierarchy import detect_hierarchy


def test_detect_hierarchy_start_col_offset():
    """I1 修复：start_col>0（首列空白，数据从 B 列起）时序号/名称列索引正确。

    find_seq_col 返回 columns 列表位置，须经 sheet["columns"][idx]["col_idx"]
    转为矩阵列索引后再用于 classify_rows/_group_cols/patterns——直接混用会
    把空首列当序号列，层级识别静默丢失（hierarchy 键缺失）。
    """
    matrix = [
        [None, "序号", "项目名称", "数值"],
        [None, "一", "建设库", None],
        [None, "（一）", "支线管道", None],
        [None, "1", "中俄东线南段", 639.9],
        [None, "2", "陕京四线增输工程", 66.2],
    ]
    sheet = {
        "name": "t",
        "columns": [{"name": "序号", "col_idx": 1},
                    {"name": "项目名称", "col_idx": 2},
                    {"name": "数值", "col_idx": 3}],
        "fields": {"序号": {"type": "text"}, "项目名称": {"type": "text"},
                   "数值": {"type": "number"}},
        "data_range": {"start_row": 2, "end_row": 5, "start_col": 2, "end_col": 4},
    }
    h = detect_hierarchy(sheet, matrix)
    assert h is not None
    assert h["seq_col"] == "序号"
    assert [x["level"] for x in h["rows"]] == [1, 2, 3, 3]
    assert h["rows"][0]["path"] == "建设库"
    assert h["rows"][2]["is_detail"] is True
    assert h["sum_check"] == {}


def test_draft_errors_accepts_llm_template_format():
    """回归：LLM 按分析2 模板规范输出（裸类型 VARCHAR + 独立长度/精度/标度键）
    应通过 draft_errors——此前 draft 用内联类型（VARCHAR(20)）导致真实 LLM 产物
    永远 MISMATCH，修正循环死循环（生产实测：17_ 文件 3 轮全败）。"""
    structure = {"sheets": [{"name": "S", "hierarchy": {"draft": {
        "groups_table": "S_groups", "detail_table": "S",
        "groups_columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id", "说明": ""},
            {"字段名": "序号", "字段类型": "VARCHAR", "长度": 20, "源列": "序号", "派生": None, "说明": ""},
            {"字段名": "炼厂名称", "字段类型": "VARCHAR", "长度": 200, "源列": "炼厂名称", "派生": None, "说明": ""},
            {"字段名": "2026年", "字段类型": "DECIMAL", "精度": 18, "标度": 2, "源列": "2026年", "派生": None, "说明": ""},
        ],
        "detail_columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id", "说明": ""},
        ]}}}]}
    tables = [{"表名": "S_groups", "表说明": "", "columns": [
        {"字段名": "id", "字段类型": "INT", "源列": None},
        {"字段名": "序号", "字段类型": "VARCHAR", "长度": 20, "源列": "序号"},
        {"字段名": "炼厂名称", "字段类型": "VARCHAR", "长度": 200, "源列": "炼厂名称"},
        {"字段名": "2026年", "字段类型": "DECIMAL", "精度": 18, "标度": 2, "源列": "2026年"}],
        "表关系": []},
        {"表名": "S", "表说明": "", "columns": [{"字段名": "id", "字段类型": "INT", "源列": None}],
         "表关系": []}]
    assert draft_errors(structure, tables) == []
