# -*- coding: utf-8 -*-
"""子 prompt 文件存在性与关键结构测试（analysis2-workflow Task 1）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PROMPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")

SUB_PROMPTS = [
    "分析2.结构骨架.prompt.md",
    "分析2.字段细节.prompt.md",
    "分析2.schema.prompt.md",
    "分析2.chunk.prompt.md",
]


def test_sub_prompts_exist():
    for f in SUB_PROMPTS:
        assert os.path.exists(os.path.join(PROMPTS, f)), f"缺失子 prompt: {f}"


def test_sub_prompts_nonempty():
    for f in SUB_PROMPTS:
        content = open(os.path.join(PROMPTS, f), encoding="utf-8").read()
        assert len(content) > 200, f"{f} 内容过短"


def test_structure_prompt_covers_six_sections():
    c = open(os.path.join(PROMPTS, "分析2.结构骨架.prompt.md"), encoding="utf-8").read()
    for k in ["整体说明", "表清单与粒度", "表关系", "字段分类", "统计口径", "特殊数据处理"]:
        assert k in c, f"结构骨架 prompt 缺章节: {k}"


def test_structure_prompt_relation_join_key():
    """结构骨架 prompt 必须指导表关系写明关联键（P0-1）。"""
    c = open(os.path.join(PROMPTS, "分析2.结构骨架.prompt.md"), encoding="utf-8").read()
    assert "关联字段" in c


def test_fields_prompt_covers_five_sections():
    c = open(os.path.join(PROMPTS, "分析2.字段细节.prompt.md"), encoding="utf-8").read()
    for k in ["字段说明与用户说法映射", "指标计算规则", "时间字段", "业务词映射", "SQL生成规则"]:
        assert k in c, f"字段细节 prompt 缺章节: {k}"


def test_prompts_require_write_file():
    for f in SUB_PROMPTS:
        c = open(os.path.join(PROMPTS, f), encoding="utf-8").read()
        assert "写入文件" in c or "写文件" in c, f"{f} 未要求写文件"
