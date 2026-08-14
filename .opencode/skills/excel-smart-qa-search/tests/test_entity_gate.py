# -*- coding: utf-8 -*-
"""实体词相关性闸门测试：跨数据集候选过滤（防串扰核心防线）。

背景：2026 上半年网络设备经营分析问题，检索候选混入 LNG/酒店等其他数据集
chunk，导致汇总时跨数据集串扰。闸门规则：
- 候选来自 ≥2 个数据集时才启用（单数据集不拦，防误删）
- 只保留至少命中 1 个核心业务实体词的候选（内容子串匹配）
- 全部被滤时回退原候选（保底，宁可保留也不让检索空转）
- 无实体词（提取失败/提取为空）时原样返回
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import rag_pipeline


# ============================================================
# filter_candidates_by_entity_gate — 跨数据集过滤
# ============================================================

def _mk_candidate(dataset_id, topic, content):
    return {"dataset_id": dataset_id, "topic": topic, "content": content,
            "source_excel": f"{dataset_id}.xlsx"}


def test_entity_gate_filters_cross_dataset_zero_hits():
    """跨数据集候选：与核心实体词零共现的数据集被剔除。

    复现 bug 场景：问「网络设备」问题，检索候选混入 LNG 数据集。
    实体词 [网络设备, 收入, 毛利] 中「网络设备」在 LNG chunk 零共现 → 剔除。
    """
    candidates = [
        _mk_candidate("ds_network", "销售业绩总览",
                      "网络设备订单的收入与毛利分析，覆盖各产品线"),
        _mk_candidate("ds_lng", "分省份进口量分析",
                      "LNG接收站进口量预测，按省份汇总进口规模"),
        _mk_candidate("ds_lng", "区域分布分析",
                      "华东华南华北等地区的LNG进口量分布"),
    ]
    result = rag_pipeline.filter_candidates_by_entity_gate(
        candidates, ["网络设备", "收入", "毛利"])
    assert len(result) == 1
    assert result[0]["dataset_id"] == "ds_network"


def test_entity_gate_keeps_multiple_datasets_when_each_hits():
    """问题实体确实跨多个数据集时，各数据集都保留（不误拦真多主题）。"""
    candidates = [
        _mk_candidate("ds_network", "产品分析", "网络设备销售分析"),
        _mk_candidate("ds_hotel", "预订分析", "酒店预订与网络设备订单对比"),
    ]
    result = rag_pipeline.filter_candidates_by_entity_gate(
        candidates, ["网络设备", "酒店"])
    assert len(result) == 2


def test_entity_gate_any_entity_hit_keeps_candidate():
    """多实体词中任一命中即保留（实体提取含多个业务词时的宽松策略）。"""
    candidates = [
        _mk_candidate("ds_a", "A", "只有路由器相关内容，不含网络设备字样"),
    ]
    result = rag_pipeline.filter_candidates_by_entity_gate(candidates, ["网络设备", "路由器"])
    assert len(result) == 1


def test_entity_gate_skips_when_single_dataset():
    """单数据集候选：不过滤（0 命中也不剔除，防止实体提取不全误删）。"""
    candidates = [
        _mk_candidate("ds_network", "数据集总览", "涵盖计算机设备销售业务"),
    ]
    result = rag_pipeline.filter_candidates_by_entity_gate(candidates, ["网络设备"])
    assert len(result) == 1


def test_entity_gate_noop_when_no_entities():
    """实体词为空（提取失败）：原样返回候选。"""
    candidates = [
        _mk_candidate("ds_network", "销售总览", "销售业绩分析"),
        _mk_candidate("ds_lng", "进口量", "LNG进口量"),
    ]
    assert rag_pipeline.filter_candidates_by_entity_gate(candidates, []) == candidates
    assert rag_pipeline.filter_candidates_by_entity_gate(candidates, None) == candidates


def test_entity_gate_falls_back_when_all_filtered():
    """全部候选被滤：回退原候选，不让检索结果变空。"""
    candidates = [
        _mk_candidate("ds_network", "销售总览", "销售额汇总"),
        _mk_candidate("ds_lng", "进口量", "LNG进口量"),
    ]
    result = rag_pipeline.filter_candidates_by_entity_gate(candidates, ["网络设备"])
    assert result == candidates


# ============================================================
# rewrite_query — JSON 输出解析（query + entities）
# ============================================================

def test_rewrite_query_parses_json_with_entities():
    """LLM 返回 JSON（query + entities）→ 返回 query 文本，实体写入 store。

    同时验证：retrieve_top5 的查询文本（embedding 输入）不含实体清单 JSON。
    """
    from unittest import mock
    import json as _json
    from scripts import rag_task_store

    rag_task_store._clear_all()
    tid = rag_task_store.create_task("2026年上半年网络设备经营分析", None)
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.1, "max_tokens": 2000, "timeout": 120}

    payload = _json.dumps({
        "query": "2026年上半年网络设备经营情况，收入毛利及目标完成情况",
        "entities": ["网络设备", "路由器", "交换机"],
    }, ensure_ascii=False)

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=payload) as mock_chat:
        result = rag_pipeline.rewrite_query("2026年上半年网络设备经营分析", tid, llm_cfg)

    assert result == "2026年上半年网络设备经营情况，收入毛利及目标完成情况"
    mock_chat.assert_called_once()

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["rewrite_entities"] == ["网络设备", "路由器", "交换机"]


def test_rewrite_query_plain_text_fallback():
    """LLM 返回非 JSON 纯文本 → 原样返回文本，实体为空（不崩溃、不误判）。"""
    from unittest import mock
    from scripts import rag_task_store

    rag_task_store._clear_all()
    tid = rag_task_store.create_task("北京今年GDP是多少？", None)
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.1, "max_tokens": 2000, "timeout": 120}

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="北京市 2025 年 GDP 总量"):
        result = rag_pipeline.rewrite_query("北京今年GDP是多少？", tid, llm_cfg)

    assert result == "北京市 2025 年 GDP 总量"
    task = rag_task_store.get_task(tid)
    assert task["artifacts"].get("rewrite_entities", []) == []


# ============================================================
# summarize_multi — 跨数据源隔离约束
# ============================================================

def test_summarize_multi_prompt_forbids_cross_source_usage():
    """多数据集汇总 prompt 必须包含跨数据源隔离约束。

    背景：网络设备问题混入 LNG 数据时，LLM 把进口量当作「地区表现」写入
    回答——汇总 prompt 无「不得跨数据源引用」约束。此测试防止回归。
    """
    from unittest import mock
    from scripts import rag_task_store

    rag_task_store._clear_all()
    tid = rag_task_store.create_task("网络设备经营分析", None)
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.7, "max_tokens": 1000, "timeout": 60}

    all_results = [
        {"schema": "ds_network", "best": {}, "sql": "SELECT 1",
         "cols": ["收入"], "rows": [[7537738.98]]},
        {"schema": "ds_lng", "best": {}, "sql": "SELECT 2",
         "cols": ["进口量"], "rows": [[105.00]]},
    ]

    captured = {}
    def _fake_chat(messages, **kwargs):
        captured["user"] = messages[-1]["content"]
        return "2026年上半年网络设备业务收入753.77万元。"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat", _fake_chat):
        answer = rag_pipeline.summarize_multi(all_results, "网络设备经营分析", tid, llm_cfg)

    assert answer.startswith("2026年上半年")
    # 跨数据源隔离约束：必须显式禁止「不同数据源的数据混用/互相引用」
    assert "数据来源" in captured["user"]
    assert ("混用" in captured["user"] or "互相引用" in captured["user"]
            or "独立数据源" in captured["user"])


# ============================================================
# SQL_SYSTEM_PROMPT — 枚举值两级匹配规则（2026-08-14）
# ============================================================

def test_sql_prompt_exact_match_for_complete_enum():
    """枚举值完整的字段必须精确匹配（= / IN / 多值 OR），不用 ILIKE 泛化。

    背景：问「L485M(X70M)管材」SQL 用了 %L485% / %X70% 宽匹配，把 296 条
    L485(X70) 非 M 级误捞（42 → 338 条）。枚举值完整时应用标准值精确匹配。
    """
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "完整枚举" in prompt or "取值" in prompt
    assert "精确匹配" in prompt
    assert "禁止" in prompt  # 有禁止性规则（泛化/混入）

def test_sql_prompt_iliike_fallback_for_incomplete_enum():
    """枚举值不全（标注仅展示前N）或未给出时，才允许 ILIKE 模糊匹配。"""
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "仅展示前N" in prompt
    assert "ILIKE" in prompt

def test_sql_prompt_forbids_keyword_generalization():
    """禁止从精确词派生更短关键词（L485M 禁止拆出 L485、X70M 禁止拆出 X70）。"""
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "L485M" in prompt or "L485" in prompt  # 规则含牌号示例
    assert ("禁止" in prompt and "拆" in prompt) or "派生" in prompt

def test_sql_prompt_annotation_reference():
    """规则 8 d) 段：说明书字段说明的匹配方式标注必须被 SQL 提示词引用。

    校验 d) 段四类标注的引用内容均在 prompt 中：
    - 枚举「用 = / IN」精确匹配（含空值 → 补 IS NULL）
    - 自由文本「用 LIKE」ILIKE 匹配
    - 「日期格式：YYYY-MM-DD」等按格式写日期过滤
    - 精确词示例 L485M / X70M（禁止泛化拆词）
    """
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "用 = / IN" in prompt          # 枚举完整标注
    assert "IS NULL" in prompt            # 含空值 NULL 标注
    assert "日期格式" in prompt           # 日期格式标注
    assert "L485M" in prompt and "X70M" in prompt  # 精确词示例

def test_sql_prompt_original_rules_preserved():
    """规则 8 追加 d) 段而非替换：a/b/c 原有关键原文仍在。"""
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "仅展示前N" in prompt          # c) 段
    assert "ILIKE" in prompt              # b) 段
    assert "命名差异" in prompt or "用户口语化表达" in prompt  # 规则 8 引言


def test_sql_prompt_invalid_values_rule():
    """SQL 提示词必须含「无效值」排除规则（统计默认排除，问题明确要求时除外）。

    背景：通用系统的状态列语义各异，无效值由入库时程序识别并写入说明书
    标注；SQL 生成按标注执行，不针对任何具体表写死值。
    """
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "无效值" in prompt
    assert "NOT IN" in prompt or "排除" in prompt


# ============================================================
# SQL 生成修复：实体词过滤 + 比率口径（2026-08-14）
# ============================================================

def test_sql_prompt_ratio_aggregation_rule():
    """SQL 提示词必须含比率口径规则：分子分母独立聚合，禁止 JOIN 后 SUM 目标列。

    背景：LEFT JOIN monthly_target 后 SUM(sales_target) 被订单行重复计数
    （放大 5.11 倍），完成率虚低（5.99% vs 真实 30.61%）。
    """
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "独立聚合" in prompt or "分别" in prompt
    assert "重复计数" in prompt or "放大" in prompt


def test_generate_sql_injects_entity_filter_requirement():
    """generate_sql 必须把改写提取的核心实体词注入 prompt，要求 WHERE 过滤。

    背景：问「网络设备经营分析」SQL 漏了 product_category 过滤，把全品类
    （1,323 万）冒充网络设备（175 万）。
    """
    from unittest import mock
    from scripts import rag_task_store

    rag_task_store._clear_all()
    tid = rag_task_store.create_task("网络设备经营分析", None)
    rag_task_store.update_task(tid, artifacts__rewrite_entities=["网络设备", "路由器"])

    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "max_tokens": 2000, "timeout": 120}

    captured = {}
    def _fake_chat(messages, **kwargs):
        captured["user"] = messages[-1]["content"]
        return "SELECT 1"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat", _fake_chat):
        rag_pipeline.generate_sql("网络设备经营分析", "# spec", tid, llm_cfg,
                                  schema="ds1", tables=["orders"])

    assert "网络设备" in captured["user"]
    assert "WHERE" in captured["user"] or "过滤" in captured["user"]


def test_summary_prompt_no_calculation_role():
    """总结提示词必须明确：LLM 只做整理，禁止计算 SQL 未返回的指标。

    背景：智能问数系统中 SQL 负责全部计算，LLM 曾自行计算查询结果之外的
    数字（如把折后销售额说成"折扣金额166.07万"、自行算占比），应禁止。
    """
    prompt = rag_pipeline.SUMMARY_SYSTEM_PROMPT
    assert ("禁止计算" in prompt or "不得计算" in prompt or "不要计算" in prompt
            or "不进行任何计算" in prompt or "自行计算" in prompt)
    assert "查询结果" in prompt


def test_sql_prompt_forbids_invented_filters():
    """SQL 提示词必须禁止自行发明过滤条件（备注/说明列内容不得用于过滤）。

    背景：LLM 看到 remark 备注含「质量问题退货」就脑补排除条件，导致
    确认收入从 125.63 万虚减到 82.86 万（多过滤 30 条正常订单）。
    """
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "禁止" in prompt
    assert ("发明" in prompt or "不存在" in prompt or "自行" in prompt)
    assert "备注" in prompt or "说明" in prompt
