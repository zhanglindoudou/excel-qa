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
        ("chunks", {"检索Chunk": [{"topic": "t", "标题": "h", "内容": "业务描述", "用途说明": "u",
                                   "可回答问题": ["哪个地区运量最大", "运量排名前10的地区"]}]}),
    ]:
        errs = validate_analysis2_parts.validate_part(name, data, st, a1)
        assert not any(e["severity"] == "error" for e in errs), f"{name}: {errs}"


# ---- chunks part：可回答问题必填（2026-08-14 向量化拼接前置）----

def test_chunks_part_requires_answerable_questions():
    """chunk 缺「可回答问题」（2-3 条用户原话问题）→ 校验报错。

    背景：向量化时拼接「可回答问题」提升检索命中，提示词已要求必填，
    但校验器未兜底——LLM 漏写时修正循环不会触发，拼接逻辑空转。
    """
    data = {"检索Chunk": [{
        "topic": "总览", "标题": "总览",
        "内容": "本数据集为天然气管线信息，覆盖各所属主体",
        "用途说明": "总览",
    }]}
    errs = validate_analysis2_parts.validate_part("chunks", data, _structure(), _analysis1())
    assert any("可回答问题" in e["message"] for e in errs)


def test_chunks_part_answerable_questions_empty_fails():
    """可回答问题为空数组 → 同样报错（必填而非可选）。"""
    data = {"检索Chunk": [{
        "topic": "总览", "标题": "总览",
        "内容": "天然气管线信息",
        "可回答问题": [],
    }]}
    errs = validate_analysis2_parts.validate_part("chunks", data, _structure(), _analysis1())
    assert any("可回答问题" in e["message"] for e in errs)


def test_chunks_part_answerable_questions_valid_passes():
    """可回答问题 2-3 条 → 校验通过。"""
    data = {"检索Chunk": [{
        "topic": "总览", "标题": "总览",
        "内容": "天然气管线信息",
        "可回答问题": ["2026年哪个地区运量最大", "运量排名前10的地区是哪些"],
    }]}
    errs = validate_analysis2_parts.validate_part("chunks", data, _structure(), _analysis1())
    assert not any("可回答问题" in e["message"] for e in errs)


def test_fields_part_uses_draft_names_for_hierarchy():
    """回归：层级表的 fields part 表名/字段名必须与草案一致（中文列名）——
    此前 LLM 用 analysis1 英文名（refinery_name/y2026），说明书与 schema 列名
    不一致导致问答 SQL 生成引用不存在的列（生产实测「column y2026 does not exist」）。"""
    from scripts.validate_analysis2_parts import validate_part
    structure = {"sheets": [{
        "name": "17_炼厂加工量预测",
        "hierarchy": {
            "seq_col": "序号",
            "draft": {
                "groups_table": "17_炼厂加工量预测_groups",
                "detail_table": "17_炼厂加工量预测",
                "groups_columns": [
                    {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
                    {"字段名": "序号", "字段类型": "VARCHAR", "源列": "序号", "派生": None},
                    {"字段名": "炼厂名称", "字段类型": "VARCHAR", "源列": "炼厂名称", "派生": None},
                    {"字段名": "2026年", "字段类型": "DECIMAL", "源列": "2026年", "派生": None}],
                "detail_columns": [
                    {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
                    {"字段名": "2026年", "字段类型": "DECIMAL", "源列": "2026年", "派生": None}],
            },
        }}]}
    analysis1 = {"候选逻辑模型": [{"表名": "refinery_processing_forecast", "字段": [
        {"字段名": "refinery_name"}, {"字段名": "y2026"}, {"字段名": "y2027"}]}]}

    # 草案名 → 通过
    ok_data = {"字段说明与用户说法映射": [
        {"表名": "17_炼厂加工量预测", "字段名": "炼厂名称", "用户说法": ["炼厂名称", "省份名称", "炼厂"]},
        {"表名": "17_炼厂加工量预测", "字段名": "2026年", "用户说法": ["2026年加工量", "2026预测值", "2026年产量"]},
    ], "指标计算规则": "", "时间字段": [], "业务词映射": "", "SQL生成规则": ""}
    errs = validate_part("fields", ok_data, structure, analysis1)
    assert not [e for e in errs if e["code"] in ("UNKNOWN_FIELD", "HIER_TABLE_NAME")], errs

    # 英文名/英文表名 → 报错
    bad_data = {"字段说明与用户说法映射": [
        {"表名": "refinery_processing_forecast", "字段名": "refinery_name",
         "用户说法": ["炼厂名称", "省份名称", "炼厂"]},
    ], "指标计算规则": "", "时间字段": [], "业务词映射": "", "SQL生成规则": ""}
    errs = validate_part("fields", bad_data, structure, analysis1)
    codes = {e["code"] for e in errs}
    assert "HIER_TABLE_NAME" in codes, errs


def test_fields_part_rejects_english_col_name_for_hierarchy():
    """回归：层级表字段名必须 ∈ 草案（即使该英文名存在于 analysis1）——
    此前校验只豁免草案名、英文名仍可走 analysis1 分支放行，说明书与 schema
    列名不一致导致问答 SQL 列不存在（生产实测 y2026）。"""
    from scripts.validate_analysis2_parts import validate_part
    structure = {"sheets": [{
        "name": "17_炼厂加工量预测",
        "hierarchy": {
            "seq_col": "序号",
            "draft": {
                "groups_table": "17_炼厂加工量预测_groups",
                "detail_table": "17_炼厂加工量预测",
                "groups_columns": [
                    {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
                    {"字段名": "序号", "字段类型": "VARCHAR", "源列": "序号", "派生": None},
                    {"字段名": "炼厂名称", "字段类型": "VARCHAR", "源列": "炼厂名称", "派生": None},
                    {"字段名": "2026年", "字段类型": "DECIMAL", "源列": "2026年", "派生": None}],
                "detail_columns": [
                    {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id"},
                    {"字段名": "2026年", "字段类型": "DECIMAL", "源列": "2026年", "派生": None}],
            },
        }}]}
    analysis1 = {"候选逻辑模型": [{"表名": "refinery_processing_forecast", "字段": [
        {"字段名": "refinery_name"}, {"字段名": "y2026"}]}]}

    # 表名对、字段名用 analysis1 英文名（refinery_name ∈ model_fields）→ 必须报错
    bad = {"字段说明与用户说法映射": [
        {"表名": "17_炼厂加工量预测", "字段名": "refinery_name",
         "用户说法": ["炼厂名称", "省份名称", "炼厂"]},
    ], "指标计算规则": "", "时间字段": [], "业务词映射": "", "SQL生成规则": ""}
    errs = validate_part("fields", bad, structure, analysis1)
    assert any(e["code"] == "HIER_COL_NAME" for e in errs), errs

    # 草案中文名 → 通过
    ok = {"字段说明与用户说法映射": [
        {"表名": "17_炼厂加工量预测", "字段名": "炼厂名称",
         "用户说法": ["炼厂名称", "省份名称", "炼厂"]},
    ], "指标计算规则": "", "时间字段": [], "业务词映射": "", "SQL生成规则": ""}
    errs = validate_part("fields", ok, structure, analysis1)
    assert not [e for e in errs if e["code"] in ("HIER_COL_NAME", "HIER_TABLE_NAME")], errs
