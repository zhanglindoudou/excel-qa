# -*- coding: utf-8 -*-
"""表头行号修正对校验的影响（修复：主键唯一性/统计应基于修正后表头）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import validate_logical


def _structure_with_residue():
    """表头误判为行2，残留行计入数据范围（total_rows 偏大、列统计含残留）。"""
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
            "data_range": {"start_row": 3, "end_row": 53, "start_col": 1, "end_col": 4},
            "merged_cells": [],
            "fields": {
                "年份": {"type": "text", "samples": ["年份", "2026"], "null_rate": 0.02, "unique_count": 2, "min": None, "max": None},
                "2026": {"type": "text", "samples": ["LNG接收站名称", "站A"], "null_rate": 0.02, "unique_count": 50, "min": None, "max": None},
                "未命名列3": {"type": "text", "samples": ["省", "河北省"], "null_rate": 0.02, "unique_count": 12, "min": None, "max": None},
                "LNG接收站名称": {"type": "mixed", "samples": ["LNG进口量（亿方）", 22.73], "null_rate": 0.02, "unique_count": 40, "min": 0.0, "max": 105.0},
            },
        }],
        "total_rows": 51,
    }


def _analysis():
    """分析1：表头行号修正为 4 + 列名修正。"""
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


def test_header_row_fix_skips_residue():
    """表头行号修正后，残留行不应计入主键唯一性判定。"""
    st = _structure_with_residue()
    a = _analysis()
    errors = validate_logical.validate(st, a)
    msgs = [e["message"] for e in errors]
    assert not any("主键不唯一" in m for m in msgs)


def test_header_row_fix_uses_corrected_total_rows():
    """表头行号修正应反映在有效行数（total_rows 修正值）。"""
    st = _structure_with_residue()
    a = _analysis()
    corrected = validate_logical.corrected_total_rows(st, a)
    assert corrected == 49


def test_inference_keyword_about_data_not_flagged():
    """业务含义使用「预测」但描述的是数据本身性质（文件名/列名即预测），非无依据推断，不应误报。"""
    st = _structure_with_residue()
    a = _analysis()
    # 数据性质说明：预测值是数据属性而非推断
    errors = validate_logical.validate(st, a)
    msgs = [e["message"] for e in errors]
    assert not any("无依据推断" in m for m in msgs)
