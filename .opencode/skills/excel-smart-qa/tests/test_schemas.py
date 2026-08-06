# -*- coding: utf-8 -*-
"""templates/ 下 JSON Schema 的测试（TDD Task 3）。"""
import json
import os
import sys

import jsonschema
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")


def _load_schema(name):
    with open(os.path.join(TEMPLATES, name), "r", encoding="utf-8") as f:
        return json.load(f)


# ---- 3.1 schema_analysis1 基础 ----

def test_schema_analysis1_valid_json():
    schema = _load_schema("schema_analysis1.json")
    assert isinstance(schema, dict)
    assert schema.get("$schema", "").startswith("https://json-schema.org/draft/2020-12")


def test_schema_analysis1_jsonschema_valid():
    schema = _load_schema("schema_analysis1.json")
    jsonschema.Draft202012Validator.check_schema(schema)


def test_analysis1_required_fields():
    schema = _load_schema("schema_analysis1.json")
    required = set(schema.get("required", []))
    assert {"业务理解", "字段语义", "候选逻辑模型", "数据处理方案"} <= required


# ---- 3.2 清洗规则白名单与禁止代码 ----

def test_analysis1_cleaning_rule_whitelist_enum():
    """数据处理方案的 规则名称 必须限定在白名单内（enum）。"""
    schema = _load_schema("schema_analysis1.json")
    rules_schema = schema["properties"]["数据处理方案"]["items"]
    assert "enum" in rules_schema["properties"]["规则名称"]
    whitelist = set(rules_schema["properties"]["规则名称"]["enum"])
    expected = {"trim", "date_format", "currency_unify", "percent_convert",
                "empty_policy", "unit_unify", "enum_map"}
    assert whitelist == expected


def test_analysis1_cleaning_rule_rejects_unknown():
    """使用白名单之外的规则名应校验失败。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    bad = {
        "业务理解": "测试",
        "字段语义": [{"列名": "运量", "业务含义": "运量", "字段类型建议": "number"}],
        "候选逻辑模型": [{"表名": "t", "表说明": "t", "粒度": "行",
                          "字段": [{"字段名": "vol", "来源列": "运量", "字段类型": "number",
                                    "字段说明": "运量", "主键": False}], "表关系": []}],
        "数据处理方案": [{"规则名称": "hack", "参数": {"字段": "运量", "说明": "x"}, "目标字段": "运量"}],
        "无依据推断说明": "",
    }
    errors = list(v.iter_errors(bad))
    assert any("hack" in e.message or e.path for e in errors)


def test_analysis1_rejects_code():
    """数据处理方案出现代码字段（非规则名/参数/目标字段）应校验失败。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    bad = {
        "业务理解": "测试",
        "字段语义": [{"列名": "运量", "业务含义": "运量", "字段类型建议": "number"}],
        "候选逻辑模型": [{"表名": "t", "表说明": "t", "粒度": "行",
                          "字段": [{"字段名": "vol", "来源列": "运量", "字段类型": "number",
                                    "字段说明": "运量", "主键": False}], "表关系": []}],
        "数据处理方案": [{"规则名称": "trim", "参数": {"字段": "运量", "说明": "x"},
                          "目标字段": "运量", "代码": "def f(): pass"}],
        "无依据推断说明": "",
    }
    errors = list(v.iter_errors(bad))
    assert any("代码" in e.message or "additionalProperties" in e.message for e in errors)


def test_analysis1_valid_sample_passes():
    """合法的 analysis1 样例应通过校验。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    good = {
        "业务理解": "记录各地区月度运量。",
        "表头确认": {"表头行号": 1, "列名修正": []},
        "字段语义": [
            {"列名": "地区", "业务含义": "货物流向地区", "字段类型建议": "text", "单位": None, "枚举取值": ["华东", "华北"]},
            {"列名": "运量", "业务含义": "当月货物运量", "字段类型建议": "number", "单位": "万吨", "枚举取值": []},
            {"列名": "日期", "业务含义": "统计月份", "字段类型建议": "date", "单位": None, "枚举取值": []},
        ],
        "候选逻辑模型": [{
            "表名": "月度运量", "表说明": "各地区月度运量明细", "粒度": "地区-月份",
            "字段": [
                {"字段名": "地区", "来源列": "地区", "字段类型": "VARCHAR", "字段说明": "货物流向地区", "单位": None, "主键": True},
                {"字段名": "运量", "来源列": "运量", "字段类型": "DECIMAL", "字段说明": "当月货物运量", "单位": "万吨", "主键": False},
                {"字段名": "月份", "来源列": "日期", "字段类型": "DATE", "字段说明": "统计月份", "单位": None, "主键": False},
            ],
            "表关系": [],
        }],
        "数据处理方案": [
            {"规则名称": "trim", "参数": {"字段": "地区", "说明": "去除首尾空格"}, "目标字段": "地区"},
            {"规则名称": "date_format", "参数": {"字段": "日期", "说明": "统一为 YYYY-MM-DD"}, "目标字段": "月份"},
        ],
        "无依据推断说明": "",
    }
    assert v.is_valid(good)


# ---- 5.1 schema_analysis2 基础 ----

def test_schema_analysis2_valid_json():
    schema = _load_schema("schema_analysis2.json")
    assert isinstance(schema, dict)
    assert schema.get("$schema", "").startswith("https://json-schema.org/draft/2020-12")


def test_schema_analysis2_jsonschema_valid():
    schema = _load_schema("schema_analysis2.json")
    jsonschema.Draft202012Validator.check_schema(schema)


def test_analysis2_required_fields():
    schema = _load_schema("schema_analysis2.json")
    required = set(schema.get("required", []))
    assert {"数据库说明书", "检索Chunk", "数据库schema与入库材料", "处理说明"} <= required


def test_analysis2_sql_type_enum():
    """schema 字段类型限定 SQL 类型 enum。"""
    schema = _load_schema("schema_analysis2.json")
    cols = schema["properties"]["数据库schema与入库材料"]["properties"]["tables"]["items"]["properties"]["columns"]["items"]
    assert "enum" in cols["properties"]["字段类型"]
    sql_types = set(cols["properties"]["字段类型"]["enum"])
    assert {"VARCHAR", "INT", "DECIMAL", "DATE", "DATETIME", "BOOLEAN", "TEXT"} <= sql_types


def test_analysis2_valid_sample_passes():
    """合法的 analysis2 样例应通过校验。"""
    schema = _load_schema("schema_analysis2.json")
    v = jsonschema.Draft202012Validator(schema)
    good = {
        "数据库说明书": {
            "整体说明": "记录各地区月度运量。",
            "表清单与粒度": [{"表名": "月度运量", "表说明": "各地区月度运量明细", "粒度": "地区-月份"}],
            "字段说明与用户说法映射": [
                {"表名": "月度运量", "字段名": "地区", "字段说明": "货物流向地区", "用户说法": ["地区", "区域"], "单位": None},
                {"表名": "月度运量", "字段名": "运量", "字段说明": "当月货物运量", "用户说法": ["运量"], "单位": "万吨"},
            ],
            "表关系": [],
            "指标计算规则": [{"指标名": "总运量", "计算规则": "SUM(运量)", "涉及字段": ["运量"]}],
            "字段分类": [{"字段名": "地区", "分类": "维度"}, {"字段名": "运量", "分类": "度量"}],
            "统计口径": [{"口径名": "月度", "说明": "按月汇总"}],
            "特殊数据处理": [{"说明": "无"}],
            "时间字段": [{"字段名": "月份", "类型": "date", "格式": "YYYY-MM-DD"}],
            "业务词映射": [{"业务词": "区域", "标准说法": "地区"}],
            "SQL生成规则": [{"场景": "按月查询运量", "规则": "GROUP BY 月份"}],
        },
        "检索Chunk": [{
            "topic": "运量概览",
            "标题": "各地区月度运量数据",
            "内容": "本数据集记录了各地区各月份的货物运量，可用于分析货物流向与运量趋势。",
            "用途说明": "回答运量相关问题",
        }],
        "数据库schema与入库材料": {
            "tables": [{
                "表名": "月度运量", "表说明": "各地区月度运量明细",
                "columns": [
                    {"字段名": "地区", "字段类型": "VARCHAR", "是否可空": False, "主键": True, "默认值": None, "说明": "货物流向地区", "源列": "地区"},
                    {"字段名": "运量", "字段类型": "DECIMAL", "是否可空": True, "主键": False, "默认值": None, "说明": "当月货物运量", "源列": "运量"},
                    {"字段名": "月份", "字段类型": "DATE", "是否可空": True, "主键": False, "默认值": None, "说明": "统计月份", "源列": "日期"},
                ],
                "表关系": [],
            }],
            "清洗规则": [{"表名": "月度运量", "字段名": "地区", "规则": "trim", "说明": "去除首尾空格"}],
        },
        "处理说明": "样例",
    }
    assert v.is_valid(good)


def test_analysis2_rejects_non_sql_type():
    """schema 字段类型不在 SQL enum 内应校验失败。"""
    schema = _load_schema("schema_analysis2.json")
    v = jsonschema.Draft202012Validator(schema)
    bad = {
        "数据库说明书": {
            "整体说明": "x", "表清单与粒度": [], "字段说明与用户说法映射": [],
            "表关系": [], "指标计算规则": [], "字段分类": [], "统计口径": [],
            "特殊数据处理": [], "时间字段": [], "业务词映射": [], "SQL生成规则": [],
        },
        "检索Chunk": [],
        "数据库schema与入库材料": {
            "tables": [{
                "表名": "t", "表说明": "x",
                "columns": [{"字段名": "c", "字段类型": "STRING", "是否可空": True,
                             "主键": False, "默认值": None, "说明": "x", "源列": "运量"}],
                "表关系": [],
            }],
            "清洗规则": [],
        },
        "处理说明": "x",
    }
    errors = list(v.iter_errors(bad))
    assert any("STRING" in e.message or "STRING" in str(e.path) for e in errors)


# ---- Task 2: 可选约束字段 ----

def test_analysis2_optional_constraints_pass():
    """带长度/精度/标度/索引约束的合法输出应通过校验。"""
    schema = _load_schema("schema_analysis2.json")
    v = jsonschema.Draft202012Validator(schema)
    good = {
        "数据库说明书": {
            "整体说明": "x", "表清单与粒度": [], "字段说明与用户说法映射": [],
            "表关系": [], "指标计算规则": [], "字段分类": [], "统计口径": [],
            "特殊数据处理": [], "时间字段": [], "业务词映射": [], "SQL生成规则": [],
        },
        "检索Chunk": [],
        "数据库schema与入库材料": {
            "tables": [{
                "表名": "t", "表说明": "x",
                "columns": [
                    {"字段名": "name", "字段类型": "VARCHAR", "是否可空": True, "主键": False,
                     "默认值": None, "说明": "x", "源列": "运量", "长度": 50},
                    {"字段名": "amt", "字段类型": "DECIMAL", "是否可空": True, "主键": False,
                     "默认值": None, "说明": "x", "源列": "运量", "精度": 12, "标度": 2},
                    {"字段名": "code", "字段类型": "VARCHAR", "是否可空": True, "主键": False,
                     "默认值": None, "说明": "x", "源列": "运量", "长度": 10, "索引": "unique"},
                ],
                "表关系": [],
            }],
            "清洗规则": [],
        },
        "处理说明": "x",
    }
    assert v.is_valid(good)


def test_analysis2_constraint_types_enforced():
    """约束字段类型非法（长度非整数）应校验失败。"""
    schema = _load_schema("schema_analysis2.json")
    v = jsonschema.Draft202012Validator(schema)
    bad = {
        "数据库说明书": {
            "整体说明": "x", "表清单与粒度": [], "字段说明与用户说法映射": [],
            "表关系": [], "指标计算规则": [], "字段分类": [], "统计口径": [],
            "特殊数据处理": [], "时间字段": [], "业务词映射": [], "SQL生成规则": [],
        },
        "检索Chunk": [],
        "数据库schema与入库材料": {
            "tables": [{
                "表名": "t", "表说明": "x",
                "columns": [{"字段名": "c", "字段类型": "VARCHAR", "是否可空": True,
                             "主键": False, "默认值": None, "说明": "x", "源列": "运量",
                             "长度": "abc"}],
                "表关系": [],
            }],
            "清洗规则": [],
        },
        "处理说明": "x",
    }
    errors = list(v.iter_errors(bad))
    assert any("abc" in e.message or "长度" in str(e.path) for e in errors)


# ---- analysis1-schema change: 扩写 prompt schema 对齐 ----

def test_analysis1_new_fields_pass():
    """来源Sheet/业务角色/细化类型为合法输出，应通过校验。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    good = {
        "业务理解": "测试",
        "字段语义": [
            {"列名": "运量", "业务含义": "运量", "字段类型建议": "decimal",
             "来源Sheet": "主表", "业务角色": "measure"}
        ],
        "候选逻辑模型": [{
            "表名": "t", "表说明": "t", "粒度": "行",
            "字段": [{"字段名": "vol", "来源列": "运量", "来源Sheet": "主表", "业务角色": "measure",
                      "字段类型": "DECIMAL", "字段说明": "运量", "主键": False}],
            "表关系": [],
        }],
        "数据处理方案": [],
        "无依据推断说明": "",
    }
    assert v.is_valid(good)


def test_analysis1_integer_decimal_accepted():
    """字段类型建议 integer/decimal/datetime 应被 enum 接受。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    for t in ["integer", "decimal", "datetime"]:
        good = {
            "业务理解": "测试",
            "字段语义": [{"列名": "c", "业务含义": "x", "字段类型建议": t}],
            "候选逻辑模型": [{"表名": "t", "表说明": "t", "粒度": "行",
                              "字段": [{"字段名": "f", "来源列": "c", "字段类型": "INT",
                                        "字段说明": "x", "主键": False}], "表关系": []}],
            "数据处理方案": [], "无依据推断说明": "",
        }
        assert v.is_valid(good), f"类型 {t} 应被接受"


def test_analysis1_invalid_business_role():
    """业务角色不在 enum 内应校验失败。"""
    schema = _load_schema("schema_analysis1.json")
    v = jsonschema.Draft202012Validator(schema)
    bad = {
        "业务理解": "测试",
        "字段语义": [{"列名": "c", "业务含义": "x", "字段类型建议": "text", "业务角色": "weird"}],
        "候选逻辑模型": [{"表名": "t", "表说明": "t", "粒度": "行",
                          "字段": [{"字段名": "f", "来源列": "c", "字段类型": "VARCHAR",
                                    "字段说明": "x", "主键": False}], "表关系": []}],
        "数据处理方案": [], "无依据推断说明": "",
    }
    errors = list(v.iter_errors(bad))
    assert any("weird" in e.message for e in errors)
