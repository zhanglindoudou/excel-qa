# -*- coding: utf-8 -*-
"""阶段五 知识资产一致性校验的测试（TDD Task 6）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import validate_assets


def _structure():
    return {
        "file": {"path": "t.xlsx", "name": "t.xlsx"},
        "sheets": [{
            "name": "主表", "header_row": 1,
            "columns": [{"name": "地区", "col_idx": 0}, {"name": "运量", "col_idx": 1}],
            "data_range": {"start_row": 2, "end_row": 3, "start_col": 1, "end_col": 2},
            "merged_cells": [],
            "fields": {
                "地区": {"type": "text", "samples": ["华东", "华北"], "null_rate": 0.0, "unique_count": 2, "min": None, "max": None},
                "运量": {"type": "number", "samples": [120, 90], "null_rate": 0.0, "unique_count": 2, "min": 90, "max": 120},
            },
        }],
        "total_rows": 2,
    }


def _analysis1():
    return {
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


def _analysis2():
    return {
        "数据库说明书": {
            "整体说明": "记录各地区月度运量。",
            "表清单与粒度": [{"表名": "运量表", "表说明": "各地区运量", "粒度": "地区"}],
            "字段说明与用户说法映射": [
                {"表名": "运量表", "字段名": "地区", "字段说明": "货物流向地区", "用户说法": ["地区", "区域"], "单位": None},
                {"表名": "运量表", "字段名": "运量", "字段说明": "货物运量", "用户说法": ["运量"], "单位": "万吨"},
            ],
            "表关系": [],
            "指标计算规则": [{"指标名": "总运量", "计算规则": "SUM(运量)",
                             "说明": "统计周期：月度；统计范围：全部地区；单位：万吨",
                             "涉及字段": ["运量"]}],
            "字段分类": [{"字段名": "地区", "分类": "维度"}, {"字段名": "运量", "分类": "度量"}],
            "统计口径": [{"口径名": "月度", "说明": "按月汇总"}],
            "特殊数据处理": [{"说明": "无"}],
            "时间字段": [{"字段名": "月份", "类型": "date", "格式": "YYYY-MM-DD"}],
            "业务词映射": [{"业务词": "区域", "标准说法": "地区"}],
            "SQL生成规则": [{"场景": "按月查询", "规则": "GROUP BY 月份"}],
        },
        "检索Chunk": [{
            "topic": "运量概览",
            "标题": "各地区月度运量数据",
            "内容": "本数据集记录了各地区各月份的货物运量，可用于分析货物流向与运量趋势。",
            "用途说明": "回答运量相关问题",
        }],
        "数据库schema与入库材料": {
            "tables": [{
                "表名": "运量表", "表说明": "各地区运量",
                "columns": [
                    {"字段名": "地区", "字段类型": "VARCHAR", "是否可空": False, "主键": True, "默认值": None, "说明": "货物流向地区", "源列": "地区"},
                    {"字段名": "运量", "字段类型": "DECIMAL", "是否可空": True, "主键": False, "默认值": None, "说明": "货物运量", "源列": "运量"},
                ],
                "表关系": [],
            }],
            "清洗规则": [{"表名": "运量表", "字段名": "地区", "规则": "trim", "说明": "去空格"}],
        },
        "处理说明": "样例",
    }


def _msgs(errors):
    return [e["message"] for e in errors]


def _errors(structure=None, analysis1=None, analysis2=None, chunks=None):
    return validate_assets.validate(
        structure or _structure(),
        analysis1 or _analysis1(),
        analysis2 or _analysis2(),
        chunks or None,
    )


# ---- 6.1 一致性校验 ----

def test_clean_for_valid():
    errors = _errors()
    assert errors == []


def test_field_exists_in_source():
    a2 = _analysis2()
    a2["数据库说明书"]["字段说明与用户说法映射"].append(
        {"表名": "运量表", "字段名": "幽灵字段", "字段说明": "不存在", "用户说法": [], "单位": None}
    )
    errors = _errors(analysis2=a2)
    assert any("幽灵字段" in m and "不存在" in m for m in _msgs(errors))


def test_metric_references_unknown_field():
    a2 = _analysis2()
    a2["数据库说明书"]["指标计算规则"][0]["涉及字段"] = ["不存在的度量"]
    errors = _errors(analysis2=a2)
    assert any("指标" in m and "不存在的度量" in m for m in _msgs(errors))


def test_table_relation_inconsistent():
    a2 = _analysis2()
    a2["数据库说明书"]["表关系"] = [{"表名": "运量表", "关联表": "维度表", "关联方式": "1:N", "说明": "x"}]
    errors = _errors(analysis2=a2)
    assert any("表关系不一致" in m or "维度表" in m for m in _msgs(errors))


def test_relation_join_key_inconsistent():
    """说明书与 schema 表关系关联键不一致 → 报错（P0-1）。"""
    a2 = _analysis2()
    a2["数据库说明书"]["表关系"] = [
        {"表名": "运量表", "关联表": "运量表", "关联方式": "自关联", "说明": "x", "关联字段": "地区 = 地区"},
    ]
    a2["数据库schema与入库材料"]["tables"][0]["表关系"] = [
        {"关联表": "运量表", "关联方式": "自关联", "关联字段": "地区 = 运量"},
    ]
    errors = _errors(analysis2=a2)
    assert any("关联键" in m and "不一致" in m for m in _msgs(errors))


def test_relation_join_key_consistent_ok():
    """说明书与 schema 表关系关联键一致 → 不报错（P0-1）。"""
    a2 = _analysis2()
    a2["数据库说明书"]["表关系"] = [
        {"表名": "运量表", "关联表": "运量表", "关联方式": "自关联", "说明": "x", "关联字段": "地区 = 地区"},
    ]
    a2["数据库schema与入库材料"]["tables"][0]["表关系"] = [
        {"关联表": "运量表", "关联方式": "自关联", "关联字段": "地区 = 地区"},
    ]
    errors = _errors(analysis2=a2)
    assert not any("关联键" in m for m in _msgs(errors))


def test_chunk_spec_consistent_with_index():
    """Chunk topic 必须出现在索引，且元数据指向的说明书存在。"""
    chunks = [{"topic": "运量概览", "标题": "各地区月度运量数据",
               "内容": "业务描述", "用途说明": "x", "来源Excel": "t.xlsx", "关联说明书": "database-spec.md"}]
    errors = _errors(chunks=chunks)
    assert errors == []


def test_chunk_topic_not_in_analysis2():
    """Chunk topic 不在 analysis2 检索Chunk 中 → 不一致。"""
    chunks = [{"topic": "幽灵主题", "标题": "x", "内容": "业务描述",
               "用途说明": "x", "来源Excel": "t.xlsx", "关联说明书": "database-spec.md"}]
    errors = _errors(chunks=chunks)
    assert any("幽灵主题" in m for m in _msgs(errors))


# ---- 6.2 Chunk 纯净性 ----

def test_chunk_no_schema_detail():
    a2 = _analysis2()
    a2["检索Chunk"][0]["内容"] = "表 运量表 的字段 地区 用于 CREATE TABLE 建表。"
    errors = _errors(analysis2=a2)
    assert any("Chunk" in m and "schema" in m.lower() for m in _msgs(errors))


def test_chunk_clean_content_ok():
    a2 = _analysis2()
    a2["检索Chunk"][0]["内容"] = "本数据记录各地区货物运量，可分析运量趋势。"
    errors = _errors(analysis2=a2)
    assert not any("Chunk" in m for m in _msgs(errors))


# ---- 6.3 报告与修正辅助 ----

def test_render_final_report(tmp_path):
    errors = _errors()
    report = validate_assets.render_final_report(_structure(), _analysis2(), errors, rounds=2)
    assert "第 2 轮" in report or "修正" in report
    assert "校验通过" in report or "校验" in report


def test_max_rounds_constant():
    assert validate_assets.MAX_ASSET_CORRECTION_ROUNDS == 3


def _analysis2_degraded():
    """降级产物：深拷贝 _analysis2() 后移除 schema 键（步骤C失败跳过的形态）。"""
    import copy
    a2 = copy.deepcopy(_analysis2())
    a2.pop("数据库schema与入库材料")
    return a2


def test_validate_degraded_no_crash():
    """降级产物（无 schema 键）+ 表关系引用不存在表 → 不抛异常、RELATION 校验跳过。"""
    a2 = _analysis2_degraded()
    a2["数据库说明书"]["表关系"] = [{"表名": "运量表", "关联表": "维度表", "关联方式": "1:N", "说明": "x"}]
    errors = _errors(analysis2=a2)
    assert errors == [], f"降级模式应跳过表关系校验: {[e['message'] for e in errors]}"


def test_validate_degraded_hierarchy_skips_hier_errors():
    """层级数据集降级时 draft_errors 必须跳过（空 tables 会误报 HIER_* 错误）。"""
    import copy
    structure = copy.deepcopy(_structure())
    structure["sheets"] = [
        {"name": "S1", "columns": [], "data_range": {"start_row": 2, "end_row": 3},
         "hierarchy": {"draft": {"groups_table": "S1_groups", "detail_table": "S1",
                                 "groups_columns": [], "detail_columns": []}}},
    ]
    errors = _errors(structure=structure, analysis2=_analysis2_degraded())
    hier = [e for e in errors if e["code"].startswith("HIER")]
    assert hier == [], f"降级模式不应报 HIER 错误: {[e['message'] for e in hier]}"


def test_validate_degraded_report_marks():
    errors = _errors(analysis2=_analysis2_degraded())
    report = validate_assets.render_final_report(_structure(), _analysis2_degraded(), errors)
    assert "降级模式" in report
    assert "database_schema.json" in report
    # 非降级对照不含降级字样
    normal = validate_assets.render_final_report(_structure(), _analysis2(), [])
    assert "降级模式" not in normal


def test_validate_degraded_keeps_other_checks():
    """降级只跳过表关系/schema 校验，说明书字段/指标校验强度不减。"""
    a2 = _analysis2_degraded()
    a2["数据库说明书"]["字段说明与用户说法映射"].append(
        {"表名": "运量表", "字段名": "幽灵字段", "字段说明": "不存在", "用户说法": [], "单位": None}
    )
    errors = _errors(analysis2=a2)
    assert any("幽灵字段" in m and "不存在" in m for m in _msgs(errors)), \
        "降级模式仍应校验字段存在性"


def test_hierarchy_errors_not_duplicated_per_sheet():
    """M7：draft_errors 内部已遍历全部 sheet——validate 只调用一次，
    多层级 sheet 的 HIER 错误不按 sheet 数重复 N 遍。"""
    structure = _structure()
    structure["sheets"] = [
        {"name": "S1", "columns": [], "data_range": {"start_row": 2, "end_row": 3},
         "hierarchy": {"draft": {"groups_table": "S1_groups", "detail_table": "S1",
                                 "groups_columns": [], "detail_columns": []}}},
        {"name": "S2", "columns": [], "data_range": {"start_row": 2, "end_row": 3},
         "hierarchy": {"draft": {"groups_table": "S2_groups", "detail_table": "S2",
                                 "groups_columns": [], "detail_columns": []}}},
    ]
    analysis2 = _analysis2()
    analysis2["数据库schema与入库材料"] = {"tables": [], "清洗规则": []}
    errors = validate_assets.validate(structure, _analysis1(), analysis2, None)
    hier = [e for e in errors if e["code"].startswith("HIER")]
    # 2 sheet × 2 表缺失 = 4 条；逐 sheet 循环的旧实现会重复成 8 条
    assert len(hier) == 4, f"HIER 错误应按 sheet 数去重: {hier}"
    msgs = [e["message"] for e in hier]
    assert msgs.count("层级表 S1_groups（groups）缺失") == 1
    assert msgs.count("层级表 S2（detail）缺失") == 1

def test_relation_join_key_column_unknown():
    """schema 表关系关联键引用不存在的列 → 报错（P1-7）。"""
    a2 = _analysis2()
    a2["数据库schema与入库材料"]["tables"][0]["表关系"] = [
        {"表名": "运量表", "关联表": "运量表", "关联方式": "多对一", "说明": "x", "关联字段": "地区 = 幽灵列"}
    ]
    errors = _errors(analysis2=a2)
    assert any("幽灵列" in m and "关联键" in m for m in _msgs(errors))


def test_relation_join_key_column_with_table_prefix_ok():
    """关联键带表名前缀但字段实际存在 → 不报错（P1-7）。"""
    a2 = _analysis2()
    a2["数据库schema与入库材料"]["tables"][0]["表关系"] = [
        {"表名": "运量表", "关联表": "运量表", "关联方式": "多对一", "说明": "x", "关联字段": "地区 = 运量表.地区"}
    ]
    errors = _errors(analysis2=a2)
    assert not any("关联键" in m for m in _msgs(errors))
