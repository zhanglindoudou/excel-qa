# -*- coding: utf-8 -*-
"""rag_pipeline 测试：rewrite_query 阶段 1 + retrieve_top5 阶段 2"""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import rag_pipeline
from scripts import rag_task_store


# ============================================================
# fixtures
# ============================================================

@pytest.fixture(autouse=True)
def _clean_store():
    """每个测试前后清空 store，避免状态泄漏。"""
    rag_task_store._clear_all()
    yield
    rag_task_store._clear_all()


def _create_task(query="北京今年GDP是多少？", dataset=None):
    """快捷创建 task 并返回 task_id。"""
    return rag_task_store.create_task(query, dataset)


# ============================================================
# REWRITE_SYSTEM_PROMPT
# ============================================================

def test_rewrite_system_prompt_is_string():
    """REWRITE_SYSTEM_PROMPT 为非空字符串"""
    assert isinstance(rag_pipeline.REWRITE_SYSTEM_PROMPT, str)
    assert len(rag_pipeline.REWRITE_SYSTEM_PROMPT) > 0


# ============================================================
# rewrite_query — 成功路径
# ============================================================

def test_rewrite_query_success():
    """LLM 正常返回改写文本 → 返回改写结果，task 状态被写入"""
    tid = _create_task("北京今年GDP是多少？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}

    rewritten_text = "北京市 2025 年 GDP 总量"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=rewritten_text) as mock_chat, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rewrite_query("北京今年GDP是多少？", tid, llm_cfg)

    assert result == rewritten_text

    # 验证 call_chat 被正确调用
    mock_chat.assert_called_once()
    call_args = mock_chat.call_args
    assert call_args.kwargs["url"] == "http://llm:8000"
    assert call_args.kwargs["model"] == "test-model"

    # 验证 update_task 被调用了 2 次：stage="rewriting" + artifacts/meta 写入
    assert mock_update.call_count >= 2
    # 第一次调用：stage="rewriting"
    mock_update.assert_any_call(tid, stage="rewriting")
    # 第二次调用：artifacts__rewritten_query + meta__rewrite_ok
    mock_update.assert_any_call(tid, artifacts__rewritten_query=rewritten_text,
                                meta__rewrite_ok=True)

    # 验证 task store 中实际状态
    task = rag_task_store.get_task(tid)
    assert task["stage"] == "rewriting"
    assert task["artifacts"]["rewritten_query"] == rewritten_text
    assert task["meta"]["rewrite_ok"] is True


# ============================================================
# rewrite_query — 异常降级
# ============================================================

def test_rewrite_query_fallback_on_exception():
    """LLM 调用抛出异常 → 降级返回原始 query，记录 meta__rewrite_ok=False"""
    tid = _create_task("北京今年GDP是多少？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    original_query = "北京今年GDP是多少？"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    side_effect=RuntimeError("LLM timeout")) as mock_chat, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rewrite_query(original_query, tid, llm_cfg)

    # 返回原始 query
    assert result == original_query

    # 验证 update_task 被调用：stage + 降级写入
    mock_update.assert_any_call(tid, stage="rewriting")
    # 至少有一次调用写了 meta__rewrite_ok=False
    calls_with_fallback = [
        c for c in mock_update.call_args_list
        if c.kwargs.get("meta__rewrite_ok") is False
    ]
    assert len(calls_with_fallback) >= 1

    # 验证 task store 中实际状态
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["rewritten_query"] == original_query
    assert task["meta"]["rewrite_ok"] is False
    assert "改写失败" in (task["meta"]["error"] or "")


# ============================================================
# rewrite_query — 空输出降级
# ============================================================

def test_rewrite_query_fallback_on_empty_output():
    """LLM 返回空字符串或纯空白 → 降级返回原始 query"""
    tid = _create_task("北京今年GDP是多少？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    original_query = "北京今年GDP是多少？"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="   \n  ") as mock_chat, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rewrite_query(original_query, tid, llm_cfg)

    assert result == original_query

    # 验证降级写入
    calls_with_fallback = [
        c for c in mock_update.call_args_list
        if c.kwargs.get("meta__rewrite_ok") is False
    ]
    assert len(calls_with_fallback) >= 1

    task = rag_task_store.get_task(tid)
    assert task["meta"]["rewrite_ok"] is False


# ============================================================
# retrieve_top5 — 成功路径
# ============================================================

SAMPLE_CANDIDATES = [
    {
        "dataset_id": "ds1",
        "topic": "GDP统计",
        "chunk_id": "c001",
        "content": "2025年北京市GDP达到...",
        "similarity": 0.85,
        "tables": ["gdp_summary"],
        "files": ["report_2025.xlsx"],
        "source_excel": "report_2025.xlsx",
        "trace_available": True,
    },
    {
        "dataset_id": "ds2",
        "topic": "经济指标",
        "chunk_id": "c002",
        "content": "全市地区生产总值...",
        "similarity": 0.72,
        "tables": ["economic_index"],
        "files": ["economic_2025.xlsx"],
        "source_excel": "economic_2025.xlsx",
        "trace_available": False,
    },
]


def test_retrieve_top5_success():
    """向量检索返回 2 条候选 → 返回 list，task 状态写入"""
    tid = _create_task("北京今年GDP")
    pg_params = {"host": "localhost", "dbname": "testdb"}
    embed_cfg = {"url": "http://embed:9000", "model": "test-embed"}

    with mock.patch("scripts.vector_search_core.search",
                    return_value=SAMPLE_CANDIDATES) as mock_search, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.retrieve_top5(
            "北京市 2025 年 GDP 总量", "my_dataset", tid, pg_params, embed_cfg
        )

    assert result == SAMPLE_CANDIDATES
    assert len(result) == 2

    # 验证 search 被正确调用
    mock_search.assert_called_once()
    call_kwargs = mock_search.call_args.kwargs
    assert call_kwargs["query"] == "北京市 2025 年 GDP 总量"
    assert call_kwargs["dataset"] == "my_dataset"
    assert call_kwargs["top_k"] == 5
    assert call_kwargs["threshold"] == 0.6
    assert call_kwargs["params"] == pg_params
    assert call_kwargs["embed_url"] == "http://embed:9000"
    assert call_kwargs["model"] == "test-embed"

    # 验证 update_task
    mock_update.assert_any_call(tid, stage="retrieving")
    mock_update.assert_any_call(tid, artifacts__candidates=SAMPLE_CANDIDATES)

    # 验证 task store
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["candidates"] == SAMPLE_CANDIDATES


# ============================================================
# retrieve_top5 — 零命中
# ============================================================

def test_retrieve_top5_zero_hits_raises():
    """向量检索返回空列表 → 抛出 RuntimeError，stage="failed" + error"""
    tid = _create_task("不存在的查询")
    pg_params = {"host": "localhost", "dbname": "testdb"}
    embed_cfg = {"url": "http://embed:9000", "model": "test-embed"}

    with mock.patch("scripts.vector_search_core.search",
                    return_value=[]) as mock_search, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        with pytest.raises(RuntimeError, match="无相关命中"):
            rag_pipeline.retrieve_top5(
                "不存在的查询", None, tid, pg_params, embed_cfg
            )

    # 验证 update_task 写出了失败状态
    mock_update.assert_any_call(tid, stage="retrieving")
    mock_update.assert_any_call(tid, stage="failed",
                                 meta__error="无可匹配的检索结果")

    # 验证 task store
    task = rag_task_store.get_task(tid)
    assert task["stage"] == "failed"
    assert "无可匹配" in (task["meta"]["error"] or "")


# ============================================================
# retrieve_top5 — 函数内 sys.path 操作
# ============================================================

def test_retrieve_top5_does_not_crash_on_reimport():
    """retrieve_top5 内部 import 在重复调用时不应崩溃（幂等性）"""
    tid = _create_task("重复调用测试")
    pg_params = {"host": "localhost", "dbname": "testdb"}
    embed_cfg = {"url": "http://embed:9000", "model": "test-embed"}

    with mock.patch("scripts.vector_search_core.search",
                    return_value=SAMPLE_CANDIDATES):
        result1 = rag_pipeline.retrieve_top5("q1", None, tid, pg_params, embed_cfg)
        result2 = rag_pipeline.retrieve_top5("q2", None, tid, pg_params, embed_cfg)

    assert result1 == SAMPLE_CANDIDATES
    assert result2 == SAMPLE_CANDIDATES
