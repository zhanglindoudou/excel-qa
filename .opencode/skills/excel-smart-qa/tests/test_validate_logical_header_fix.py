# -*- coding: utf-8 -*-
"""表头修正（列名修正）与引用闭合校验的测试（修复：修正后列名应可用于引用）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import validate_logical


def _structure():
    """错位列名的结构描述（表头行残留，真实表头为列名修正的源头）。"""
    return {
        "file": {"path": "t.xlsx", "name": "t.xlsx"},
        "sheets": [{
            "name": "主表", "header_row": 2,
            "columns": [
                {"name": "年份", "col_idx": 0},
                {"name": "2026", "col_idx": 1},
                {"name": "未命名列3", "col_idx": 2},
                {"name": "LNG接收站名称", "col_idx": 3},
            ],
            "data_range": {"start_row": 3, "end_row": 51, "start_col": 1, "end_col": 4},
            "merged_cells": [],
            "fields": {
                "年份": {"type": "text", "samples": ["2026"], "null_rate": 0.0, "unique_count": 1, "min": None, "max": None},
                "2026": {"type": "text", "samples": ["站A"], "null_rate": 0.0, "unique_count": 49, "min": None, "max": None},
                "未命名列3": {"type": "text", "samples": ["河北省"], "null_rate": 0.0, "unique_count": 11, "min": None, "max": None},
                "LNG接收站名称": {"type": "number", "samples": [22.73], "null_rate": 0.0, "unique_count": 49, "min": 0.0, "max": 105.0},
            },
        }],
        "total_rows": 49,
    }


def _analysis_with_header_fix():
    """分析1：含表头确认（列名修正）且引用修正后的列名。"""
    return {
        "业务理解": "LNG 接收站进口量预测",
        "表头确认": {
            "表头行号": 4,
            "列名修正": [
                {"原列名": "2026", "修正为": "LNG接收站名称"},
                {"原列名": "未命名列3", "修正为": "省"},
                {"原列名": "LNG接收站名称", "修正为": "LNG进口量（亿方）"},
            ],
        },
        "字段语义": [
            {"列名": "年份", "业务含义": "预测年份", "字段类型建议": "text", "单位": None, "枚举取值": ["2026"]},
            {"列名": "LNG接收站名称", "业务含义": "接收站名称", "字段类型建议": "text", "单位": None, "枚举取值": []},
            {"列名": "省", "业务含义": "所在省", "字段类型建议": "text", "单位": None, "枚举取值": []},
            {"列名": "LNG进口量（亿方）", "业务含义": "进口量预测值", "字段类型建议": "number", "单位": "亿方", "枚举取值": []},
        ],
        "候选逻辑模型": [{
            "表名": "lng_import", "表说明": "进口量预测", "粒度": "站-年",
            "字段": [
                {"字段名": "year", "来源列": "年份", "字段类型": "VARCHAR", "字段说明": "年份", "单位": None, "主键": False},
                {"字段名": "station", "来源列": "LNG接收站名称", "字段类型": "VARCHAR", "字段说明": "站名", "单位": None, "主键": True},
                {"字段名": "province", "来源列": "省", "字段类型": "VARCHAR", "字段说明": "省", "单位": None, "主键": False},
                {"字段名": "volume", "来源列": "LNG进口量（亿方）", "字段类型": "DECIMAL", "字段说明": "进口量", "单位": "亿方", "主键": False},
            ],
            "表关系": [],
        }],
        "数据处理方案": [
            {"规则名称": "trim", "参数": {"字段": "省", "说明": "去空格"}, "目标字段": "province"},
            {"规则名称": "empty_policy", "参数": {"字段": "LNG进口量（亿方）", "说明": "空值保留"}, "目标字段": "volume"},
        ],
        "无依据推断说明": "",
    }


def test_header_fix_columns_are_valid():
    """表头确认的列名修正后，引用修正列名不应报 UNKNOWN_COLUMN。"""
    st = _structure()
    a = _analysis_with_header_fix()
    errors = validate_logical.validate(st, a)
    msgs = [e["message"] for e in errors]
    assert not any("省" in m and "源列" in m for m in msgs)
    assert not any("LNG进口量（亿方）" in m and "源列" in m for m in msgs)


def test_header_fix_unknown_original_column_still_flagged():
    """仍引用结构描述中不存在的列（修正后也不存在）应报错。"""
    st = _structure()
    a = _analysis_with_header_fix()
    a["候选逻辑模型"][0]["字段"].append(
        {"字段名": "ghost", "来源列": "幽灵列", "字段类型": "VARCHAR", "字段说明": "x", "单位": None, "主键": False}
    )
    errors = validate_logical.validate(st, a)
    msgs = [e["message"] for e in errors]
    assert any("幽灵列" in m for m in msgs)


def test_header_fix_primary_key_uses_corrected_column():
    """主键唯一性应按修正后的列（LNG接收站名称）统计，唯一值=站数应通过。"""
    st = _structure()
    a = _analysis_with_header_fix()
    errors = validate_logical.validate(st, a)
    msgs = [e["message"] for e in errors]
    assert not any("主键不唯一" in m for m in msgs)


def test_header_fix_cleaning_field_valid():
    """清洗规则作用列使用修正后列名应通过。"""
    st = _structure()
    a = _analysis_with_header_fix()
    errors = validate_logical.validate(st, a)
    msgs = [e["message"] for e in errors]
    assert not any("清洗" in m and "不存在" in m for m in msgs)
