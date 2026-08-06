# -*- coding: utf-8 -*-
"""子步骤校验测试（analysis2-workflow Task 2）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import validate_analysis2_parts


def _structure():
    return {
        "file": {"name": "t.xlsx"},
        "sheets": [{"name": "主表", "columns": [{"name": "a", "col_idx": 0}],
                    "fields": {"a": {"type": "text", "samples": ["x"], "null_rate": 0.0,
                                     "unique_count": 1, "min": None, "max": None}}}],
        "total_rows": 1,
    }


def _analysis1():
    return {"候选逻辑模型": [{"表名": "t", "字段": [{"字段名": "a", "来源列": "a"}]}]}


def test_structure_part_missing_section():
    data = {"整体说明": "x", "表清单与粒度": [], "表关系": [], "字段分类": [], "统计口径": []}
    errs = validate_analysis2_parts.validate_part("structure", data, _structure(), _analysis1())
    assert any("特殊数据处理" in e["message"] for e in errs)


def test_fields_part_unknown_field():
    data = {"字段说明与用户说法映射": [{"表名": "t", "字段名": "ghost", "字段说明": "x",
                                      "用户说法": ["a", "b", "c"], "单位": None}],
            "指标计算规则": [], "时间字段": [], "业务词映射": [], "SQL生成规则": []}
    errs = validate_analysis2_parts.validate_part("fields", data, _structure(), _analysis1())
    assert any("ghost" in e["message"] for e in errs)


def test_fields_part_few_aliases():
    data = {"字段说明与用户说法映射": [{"表名": "t", "字段名": "a", "字段说明": "x",
                                      "用户说法": ["甲"], "单位": None}],
            "指标计算规则": [], "时间字段": [], "业务词映射": [], "SQL生成规则": []}
    errs = validate_analysis2_parts.validate_part("fields", data, _structure(), _analysis1())
    assert any("用户说法不足" in e["message"] for e in errs)


def test_valid_parts_pass():
    st = _structure()
    a1 = _analysis1()
    for name, data in [
        ("structure", {"整体说明": "x", "表清单与粒度": [{"表名": "t", "表说明": "x", "粒度": "行"}],
                       "表关系": [], "字段分类": [], "统计口径": [], "特殊数据处理": []}),
        ("fields", {"字段说明与用户说法映射": [{"表名": "t", "字段名": "a", "字段说明": "x",
                                            "用户说法": ["甲", "乙", "丙"], "单位": None}],
                    "指标计算规则": [], "时间字段": [], "业务词映射": [], "SQL生成规则": []}),
        ("schema", {"tables": [{"表名": "t", "表说明": "x",
                                "columns": [{"字段名": "a", "字段类型": "VARCHAR", "是否可空": True,
                                             "主键": False, "默认值": None, "说明": "x", "源列": "a"}],
                                "表关系": []}], "清洗规则": []}),
        ("chunks", {"检索Chunk": [{"topic": "t", "标题": "h", "内容": "业务描述", "用途说明": "u"}]}),
    ]:
        errs = validate_analysis2_parts.validate_part(name, data, st, a1)
        assert not any(e["severity"] == "error" for e in errs), f"{name}: {errs}"
