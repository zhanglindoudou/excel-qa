# -*- coding: utf-8 -*-
"""merge_analysis2 合并测试（analysis2-workflow Task 2）。"""
import json
import os
import sys

import jsonschema
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import merge_analysis2

TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")


def _parts():
    return {
        "structure": {
            "整体说明": "测试", "表清单与粒度": [{"表名": "t", "表说明": "x", "粒度": "行"}],
            "表关系": [], "字段分类": [], "统计口径": [], "特殊数据处理": [],
        },
        "fields": {
            "字段说明与用户说法映射": [{"表名": "t", "字段名": "a", "字段说明": "x", "用户说法": ["甲", "乙", "丙"], "单位": None}],
            "指标计算规则": [], "时间字段": [], "业务词映射": [], "SQL生成规则": [],
        },
        "schema": {
            "tables": [{"表名": "t", "表说明": "x",
                        "columns": [{"字段名": "a", "字段类型": "VARCHAR", "是否可空": True, "主键": False,
                                     "默认值": None, "说明": "x", "源列": "a", "长度": 50}], "表关系": []}],
            "清洗规则": [],
        },
        "chunks": {"检索Chunk": [{"topic": "t1", "标题": "h", "内容": "业务描述", "用途说明": "u"}]},
    }


def test_merge_structure_complete():
    p = _parts()
    out = merge_analysis2.merge(p["structure"], p["fields"], p["schema"], p["chunks"], "数据集")
    spec = out["数据库说明书"]
    for k in ["整体说明", "表清单与粒度", "表关系", "字段分类", "统计口径", "特殊数据处理",
              "字段说明与用户说法映射", "指标计算规则", "时间字段", "业务词映射", "SQL生成规则"]:
        assert k in spec, f"说明书缺章节: {k}"
    assert out["检索Chunk"] == p["chunks"]["检索Chunk"]
    assert out["数据库schema与入库材料"] == p["schema"]
    assert isinstance(out["处理说明"], str) and len(out["处理说明"]) > 0


def test_merge_passes_jsonschema():
    p = _parts()
    out = merge_analysis2.merge(p["structure"], p["fields"], p["schema"], p["chunks"], "数据集")
    schema = json.load(open(os.path.join(TEMPLATES, "schema_analysis2.json"), encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(out)


def test_merge_missing_part_raises():
    p = _parts()
    with pytest.raises(ValueError, match="结构骨架"):
        merge_analysis2.merge({}, p["fields"], p["schema"], p["chunks"], "数据集")
