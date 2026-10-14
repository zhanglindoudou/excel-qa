# -*- coding: utf-8 -*-
"""阶段三 程序校验的测试（TDD Task 4）。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import validate_logical


def _structure():
    """最小结构描述：两列，地区（2 唯一值/2 行）+ 运量（数值）。"""
    return {
        "file": {"path": "t.xlsx", "name": "t.xlsx"},
        "sheets": [{
            "name": "主表",
            "header_row": 1,
            "columns": [{"name": "地区", "col_idx": 0}, {"name": "运量", "col_idx": 1}],
            "data_range": {"start_row": 2, "end_row": 3, "start_col": 1, "end_col": 2},
            "merged_cells": [],
            "fields": {
                "地区": {"type": "text", "samples": ["华东", "华北"], "null_rate": 0.0,
                         "unique_count": 2, "min": None, "max": None},
                "运量": {"type": "number", "samples": [120, 90], "null_rate": 0.0,
                         "unique_count": 2, "min": 90, "max": 120},
            },
        }],
        "total_rows": 2,
    }


def _analysis(**overrides):
    """最小合法 analysis1。"""
    a = {
        "业务理解": "各地区运量",
        "字段语义": [
            {"列名": "地区", "业务含义": "地区", "字段类型建议": "text", "单位": None, "枚举取值": ["华东", "华北"]},
            {"列名": "运量", "业务含义": "运量", "字段类型建议": "number", "单位": "万吨", "枚举取值": []},
        ],
        "候选逻辑模型": [{
            "表名": "运量表", "表说明": "各地区运量", "粒度": "地区",
            "字段": [
                {"字段名": "地区", "来源列": "地区", "字段类型": "VARCHAR", "字段说明": "地区", "单位": None, "主键": True},
                {"字段名": "运量", "来源列": "运量", "字段类型": "DECIMAL", "字段说明": "运量", "单位": "万吨", "主键": False},
            ],
            "表关系": [],
        }],
        "数据处理方案": [],
        "无依据推断说明": "",
    }
    a.update(overrides)
    return a


def _errors(structure=None, analysis=None):
    return validate_logical.validate(structure or _structure(), analysis or _analysis())


def _msgs(errors):
    return [e["message"] for e in errors]


# ---- 4.1 字段/引用/类型校验 ----

def test_unknown_source_column():
    a = _analysis()
    a["字段语义"][0]["列名"] = "不存在的列"
    errors = _errors(analysis=a)
    assert any("不存在的列" in m and "源列" in m for m in _msgs(errors))
    assert any(e["severity"] == "error" for e in errors)


def test_unknown_sheet_ok_if_no_sheet_ref():
    """analysis 不引用 Sheet 时无 Sheet 相关错误（引用闭合只查存在的引用）。"""
    errors = _errors()
    assert not any("Sheet" in m for m in _msgs(errors))


def test_type_mismatch():
    a = _analysis()
    a["字段语义"][1]["字段类型建议"] = "text"  # 结构描述推断 number
    errors = _errors(analysis=a)
    assert any("类型不一致" in m for m in _msgs(errors))


def test_cleaning_rule_references_unknown_column():
    a = _analysis()
    a["数据处理方案"] = [{"规则名称": "trim", "参数": {"字段": "幽灵列", "说明": "x"}, "目标字段": "运量"}]
    errors = _errors(analysis=a)
    assert any("幽灵列" in m for m in _msgs(errors))


# ---- 4.2 主键/表关系/白名单 ----

def test_primary_key_not_unique():
    st = _structure()
    st["sheets"][0]["fields"]["地区"]["unique_count"] = 1  # 2 行仅 1 唯一值
    a = _analysis()  # 主键 = 地区
    errors = _errors(structure=st, analysis=a)
    assert any("主键不唯一" in m for m in _msgs(errors))


def test_table_relation_closure():
    a = _analysis()
    a["候选逻辑模型"][0]["表关系"] = [{"关联表": "不存在的表", "关联方式": "1:N", "说明": "x"}]
    errors = _errors(analysis=a)
    assert any("不存在的表" in m and "表" in m for m in _msgs(errors))


def test_relation_join_key_local_field_unknown():
    """表关系关联键本表侧字段不存在 → 报错（P0-1）。"""
    a = _analysis()
    a["候选逻辑模型"] = [
        {
            "表名": "比赛记录", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "球员id", "来源列": "球员id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": False}],
            "表关系": [{"关联表": "篮球运动员", "关联方式": "多对一", "说明": "x", "关联字段": "幽灵键 = 词条id"}],
        },
        {
            "表名": "篮球运动员", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "词条id", "来源列": "词条id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": True}],
            "表关系": [],
        },
    ]
    errors = _errors(analysis=a)
    assert any("幽灵键" in m and "关联键" in m for m in _msgs(errors))


def test_relation_join_key_rel_field_unknown():
    """表关系关联键关联表侧字段不存在 → 报错（P0-1）。"""
    a = _analysis()
    a["候选逻辑模型"] = [
        {
            "表名": "比赛记录", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "球员id", "来源列": "球员id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": False}],
            "表关系": [{"关联表": "篮球运动员", "关联方式": "多对一", "说明": "x", "关联字段": "球员id = 幽灵键"}],
        },
        {
            "表名": "篮球运动员", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "词条id", "来源列": "词条id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": True}],
            "表关系": [],
        },
    ]
    errors = _errors(analysis=a)
    assert any("幽灵键" in m and "关联键" in m for m in _msgs(errors))


def test_relation_join_key_valid_ok():
    """关联键两侧字段都存在 → 不报错（P0-1）。"""
    a = _analysis()
    a["候选逻辑模型"] = [
        {
            "表名": "比赛记录", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "球员id", "来源列": "球员id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": False}],
            "表关系": [{"关联表": "篮球运动员", "关联方式": "多对一", "说明": "x", "关联字段": "球员id = 词条id"}],
        },
        {
            "表名": "篮球运动员", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "词条id", "来源列": "词条id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": True}],
            "表关系": [],
        },
    ]
    errors = _errors(analysis=a)
    assert not any("关联键" in m for m in _msgs(errors))


def test_cleaning_rule_not_in_whitelist():
    a = _analysis()
    a["数据处理方案"] = [{"规则名称": "drop_duplicate", "参数": {"字段": "地区", "说明": "x"}, "目标字段": "地区"}]
    errors = _errors(analysis=a)
    assert any("白名单" in m for m in _msgs(errors))


# ---- 4.3 无依据推断检测 ----

def test_no_basis_inference_flagged():
    a = _analysis()
    a["字段语义"][0]["业务含义"] = "根据历史趋势推算的未来预测值"  # 结构描述无依据
    a["无依据推断说明"] = ""
    errors = _errors(analysis=a)
    assert any("无依据推断" in m for m in _msgs(errors))


def test_documented_inference_ok():
    a = _analysis()
    a["字段语义"][0]["业务含义"] = "根据历史趋势推算的未来预测值"
    a["无依据推断说明"] = "「未来预测值」为推断，无结构依据"
    errors = _errors(analysis=a)
    assert not any("无依据推断" in m for m in _msgs(errors))


# ---- 4.4 校验报告 ----

def test_report_text_includes_round_and_errors(tmp_path):
    st = _structure()
    a = _analysis()
    a["字段语义"][0]["列名"] = "幽灵列"
    errors = _errors(structure=st, analysis=a)
    report = validate_logical.render_report(st, a, errors, round_no=2)
    assert "第 2 轮" in report
    assert "幽灵列" in report


def test_validate_returns_clean_for_valid():
    errors = _errors()
    assert errors == []


# ---- 4.5 修正循环（SKILL 编排辅助函数）----

def test_max_correction_rounds_constant():
    assert validate_logical.MAX_CORRECTION_ROUNDS == 3


# ---- analysis1-schema change: 类型家族映射与来源Sheet ----

def test_number_family_compatible():
    """结构推断 number ↔ 建议 decimal 应兼容。"""
    st = _structure()  # 运量 type=number
    a = _analysis()
    a["字段语义"][1]["字段类型建议"] = "decimal"
    errors = _errors(structure=st, analysis=a)
    assert not any("类型不一致" in e["message"] for e in errors)


def test_text_number_still_mismatch():
    """text ↔ number 仍应报类型不一致。"""
    st = _structure()
    a = _analysis()
    a["字段语义"][1]["字段类型建议"] = "text"  # 结构推断 number
    errors = _errors(structure=st, analysis=a)
    assert any("类型不一致" in e["message"] for e in errors)


def test_unknown_source_sheet_warning():
    """字段语义含不存在的来源Sheet 应报 warning（UNKNOWN_SHEET）。"""
    st = _structure()
    a = _analysis()
    a["字段语义"][0]["来源Sheet"] = "幽灵Sheet"
    errors = _errors(structure=st, analysis=a)
    assert any(e["severity"] == "warning" and "幽灵Sheet" in e["message"] for e in errors)


def test_existing_source_sheet_ok():
    """来源Sheet 存在于结构描述时不报错。"""
    st = _structure()
    a = _analysis()
    a["字段语义"][0]["来源Sheet"] = "主表"
    errors = _errors(structure=st, analysis=a)
    assert not any("来源Sheet" in e["message"] for e in errors)


def test_pk_not_unique_exempt_for_hierarchy_seq_col():
    """回归：层级表序号列不唯一（每级重新计数+叶子空值），不得报 PK_NOT_UNIQUE——
    此前 LLM 把序号设为主键时 3 轮修正都修不掉（生产实测 17_ 文件分析1 全败）。"""
    from scripts import validate_logical
    structure = {
        "sheets": [{
            "name": "S", "header_row": 1,
            "columns": [{"name": "序号", "col_idx": 0}, {"name": "炼厂名称", "col_idx": 1},
                        {"name": "2026年", "col_idx": 2}],
            "data_range": {"start_row": 2, "end_row": 95, "start_col": 1, "end_col": 7},
            "hierarchy": {"seq_col": "序号"},
            "fields": {"序号": {"type": "mixed", "unique_count": 31, "枚举判定": "skip"},
                       "炼厂名称": {"type": "text", "unique_count": 90, "枚举判定": "free_text"},
                       "2026年": {"type": "number", "unique_count": 30, "枚举判定": "skip"}},
        }],
        "total_rows": 94,
    }
    analysis = {"候选逻辑模型": [{
        "表名": "refinery", "表说明": "炼厂",
        "字段": [
            {"字段名": "id", "来源列": "序号", "类型": "string", "主键": True},
            {"字段名": "name", "来源列": "炼厂名称", "类型": "string", "主键": False},
        ],
        "数据处理方案": [],
    }]}
    errors = validate_logical.validate(structure, analysis)
    assert not [e for e in errors if e["code"] == "PK_NOT_UNIQUE"], errors


def test_type_mismatch_exempt_for_hierarchy_seq_col():
    """回归：层级表序号列豁免 TYPE_MISMATCH——序号值含 一/（一）/1/1.1 或空值
    （叶子行），结构推断 number 而 LLM 建议 text 不构成错误（生产实测 3 轮全败）。"""
    from scripts import validate_logical
    structure = {
        "sheets": [{
            "name": "S", "header_row": 1,
            "columns": [{"name": "序号", "col_idx": 0}, {"name": "炼厂名称", "col_idx": 1}],
            "data_range": {"start_row": 2, "end_row": 95, "start_col": 1, "end_col": 7},
            "hierarchy": {"seq_col": "序号"},
            "fields": {"序号": {"type": "number", "unique_count": 31, "samples": ["1", "2"]},
                       "炼厂名称": {"type": "text", "unique_count": 90, "samples": ["北京"]}},
        }],
        "total_rows": 94,
    }
    analysis = {"字段语义": [{"列名": "序号", "字段类型建议": "text", "来源Sheet": "S"}],
                "候选逻辑模型": []}
    errors = validate_logical.validate(structure, analysis)
    assert not [e for e in errors if e["code"] == "TYPE_MISMATCH"], errors


def test_relation_join_key_with_table_prefix_ok():
    """关联键一侧带表名前缀（球员id = 篮球运动员.词条id）→ 前缀剥离后字段存在，不报错（P1-7）。"""
    a = _analysis()
    a["候选逻辑模型"] = [
        {
            "表名": "比赛记录", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "球员id", "来源列": "球员id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": False}],
            "表关系": [{"关联表": "篮球运动员", "关联方式": "多对一", "说明": "x", "关联字段": "球员id = 篮球运动员.词条id"}],
        },
        {
            "表名": "篮球运动员", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "词条id", "来源列": "词条id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": True}],
            "表关系": [],
        },
    ]
    errors = _errors(analysis=a)
    assert not any("关联键" in m for m in _msgs(errors))


def test_relation_join_key_prefix_on_both_sides_ok():
    """关联键两侧都带表名前缀（比赛记录.球员id = 篮球运动员.词条id）→ 均可剥离，不报错（P1-7）。"""
    a = _analysis()
    a["候选逻辑模型"] = [
        {
            "表名": "比赛记录", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "球员id", "来源列": "球员id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": False}],
            "表关系": [{"关联表": "篮球运动员", "关联方式": "多对一", "说明": "x", "关联字段": "比赛记录.球员id = 篮球运动员.词条id"}],
        },
        {
            "表名": "篮球运动员", "表说明": "x", "粒度": "x",
            "字段": [{"字段名": "词条id", "来源列": "词条id", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": True}],
            "表关系": [],
        },
    ]
    errors = _errors(analysis=a)
    assert not any("关联键" in m for m in _msgs(errors))


# ---- 缺陷④：编码列 number→text 应豁免 TYPE_MISMATCH ----

def _structure_with_code_cols():
    """含编码列的结构描述：CDSCode（前导零长数字串）、county_code、普通数值列。"""
    return {
        "file": {"path": "t.xlsx", "name": "t.xlsx"},
        "sheets": [{
            "name": "主表",
            "header_row": 1,
            "columns": [
                {"name": "CDSCode", "col_idx": 0},
                {"name": "county_code", "col_idx": 1},
                {"name": "运量", "col_idx": 2},
            ],
            "data_range": {"start_row": 2, "end_row": 3, "start_col": 1, "end_col": 3},
            "merged_cells": [],
            "fields": {
                "CDSCode": {"type": "number", "samples": ["01100170109835"],
                            "null_rate": 0.0, "unique_count": 2, "min": None, "max": None},
                "county_code": {"type": "number", "samples": ["01", "02"],
                              "null_rate": 0.0, "unique_count": 2, "min": None, "max": None},
                "运量": {"type": "number", "samples": [120, 90],
                         "null_rate": 0.0, "unique_count": 2, "min": 90, "max": 120},
            },
        }],
        "total_rows": 2,
    }


def test_code_column_number_to_text_exempt():
    """列名含 code/CDSCode 且结构推断 number，LLM 建议 text 时不应报 TYPE_MISMATCH。

    复现 BIRD california_schools：CDSCode/County Code 等编码列以数字存储，
    结构层推断 number，LLM 按业务语义正确判为 text，旧校验逼其改回 number
    导致修正死循环（3 轮耗尽）。编码列（列名含 code/编号/代码/号码/id）允许 text。
    """
    st = _structure_with_code_cols()
    a = _analysis(字段语义=[
        {"列名": "CDSCode", "业务含义": "学校代码", "字段类型建议": "text", "单位": None, "枚举取值": []},
        {"列名": "county_code", "业务含义": "县码", "字段类型建议": "text", "单位": None, "枚举取值": []},
        {"列名": "运量", "业务含义": "运量", "字段类型建议": "number", "单位": "万吨", "枚举取值": []},
    ])
    errors = validate_logical.validate(st, a)
    assert not any("类型不一致" in e["message"] for e in errors), \
        f"编码列不应报类型不一致: {[e['message'] for e in errors if '类型不一致' in e['message']]}"


def test_non_code_numeric_still_mismatch_with_text():
    """非编码的普通数值列（运量）建议 text 仍须报 TYPE_MISMATCH（防过度放宽）。"""
    st = _structure_with_code_cols()
    a = _analysis(字段语义=[
        {"列名": "CDSCode", "业务含义": "学校代码", "字段类型建议": "text", "单位": None, "枚举取值": []},
        {"列名": "county_code", "业务含义": "县码", "字段类型建议": "text", "单位": None, "枚举取值": []},
        {"列名": "运量", "业务含义": "运量", "字段类型建议": "text", "单位": None, "枚举取值": []},
    ])
    errors = validate_logical.validate(st, a)
    mismatch = [e["message"] for e in errors if "类型不一致" in e["message"]]
    assert any("运量" in m for m in mismatch), f"普通数值列应仍报错: {mismatch}"


# ---- T2：validate 消费 parse 阶段 code_like 标记（缺陷④的形态侧补强）----

def _structure_code_like(cols):
    """按 {列名: code_like 或 None} 构造结构描述；None 表示字段统计里【没有】code_like 键。"""
    fields = {}
    columns = []
    for i, (name, flag) in enumerate(cols.items()):
        columns.append({"name": name, "col_idx": i})
        stats = {"type": "number", "samples": ["01", "02"], "null_rate": 0.0,
                "unique_count": 2, "min": None, "max": None}
        if flag is not None:
            stats["code_like"] = flag
        fields[name] = stats
    return {
        "file": {"path": "t.xlsx", "name": "t.xlsx"},
        "sheets": [{
            "name": "主表",
            "header_row": 1,
            "columns": columns,
            "data_range": {"start_row": 2, "end_row": 3, "start_col": 1,
                           "end_col": len(columns)},
            "merged_cells": [],
            "fields": fields,
        }],
        "total_rows": 2,
    }


def _sem(col, suggested="text"):
    return [{"列名": col, "业务含义": col, "字段类型建议": suggested, "单位": None,
             "枚举取值": []}]


def _mismatches(errors):
    return [e["message"] for e in errors if e["code"] == "TYPE_MISMATCH"]


def test_code_like_exempts_lexically_unmatched_column():
    """缩写编码列 NCESDist（词法不含 code/id）靠 code_like=True 豁免 number→text。"""
    st = _structure_code_like({"NCESDist": True})
    a = _analysis(字段语义=_sem("NCESDist"), 候选逻辑模型=[{
        "表名": "学区表", "表说明": "学区", "粒度": "学区",
        "字段": [{"字段名": "NCESDist", "来源列": "NCESDist", "字段类型": "VARCHAR",
                 "字段说明": "学区码", "单位": None, "主键": False}],
        "表关系": [],
    }])
    errors = validate_logical.validate(st, a)
    assert _mismatches(errors) == [], \
        f"code_like=True 的缩写编码列不应报 TYPE_MISMATCH: {_mismatches(errors)}"


def test_not_code_like_numeric_column_still_mismatch():
    """普通数值列 code_like=False 时 number→text 仍须报 TYPE_MISMATCH（防过度放宽）。"""
    st = _structure_code_like({"运量": False})
    a = _analysis(字段语义=_sem("运量"))
    errors = validate_logical.validate(st, a)
    assert any("运量" in m for m in _mismatches(errors)), \
        f"code_like=False 的普通数值列应仍报错: {_mismatches(errors)}"


def test_missing_code_like_key_is_backward_compatible():
    """旧 structure 无 code_like 键：不抛异常，退化为纯词法判定（非命中列 → 报错）。"""
    st = _structure_code_like({"NCESDist": None})
    assert "code_like" not in st["sheets"][0]["fields"]["NCESDist"]
    a = _analysis(字段语义=_sem("NCESDist"))
    errors = validate_logical.validate(st, a)  # 不得抛 KeyError/TypeError
    assert any("NCESDist" in m for m in _mismatches(errors)), \
        f"无 code_like 键时应退化为词法判定并报错: {_mismatches(errors)}"


def test_lexical_hit_still_exempt_without_code_like():
    """回归：列名 'County Code' 词法命中，code_like 缺省时仍豁免。"""
    st = _structure_code_like({"County Code": None})
    a = _analysis(字段语义=_sem("County Code"))
    errors = validate_logical.validate(st, a)
    assert _mismatches(errors) == [], \
        f"词法命中的编码列不应报 TYPE_MISMATCH: {_mismatches(errors)}"
