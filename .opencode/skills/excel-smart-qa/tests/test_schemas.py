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
