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


# ============================================================
# rerank_top1 — 成功路径
# ============================================================

def test_rerank_top1_success():
    """Rerank 返回 scored list → 选择最高分候选，标记 meta__rerank_used=True"""
    from scripts.rerank_client import RerankError  # noqa: F401 — needed for clarity
    tid = _create_task("北京今年GDP")
    rerank_cfg = {"url": "http://rerank:7000", "model": "test-rerank"}
    query = "北京市 2025 年 GDP 总量"

    # Rerank returns: index 1 has highest score (0.95), index 0 has 0.72
    scored = [
        {"index": 1, "score": 0.95},
        {"index": 0, "score": 0.72},
    ]

    with mock.patch("scripts.rerank_client.rerank", return_value=scored), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rerank_top1(SAMPLE_CANDIDATES, query, tid, rerank_cfg)

    assert result == SAMPLE_CANDIDATES[1]

    mock_update.assert_any_call(tid, stage="reranking")
    mock_update.assert_any_call(tid, artifacts__best=SAMPLE_CANDIDATES[1],
                                meta__rerank_used=True)

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["best"] == SAMPLE_CANDIDATES[1]
    assert task["meta"]["rerank_used"] is True


# ============================================================
# rerank_top1 — RerankError 降级
# ============================================================

def test_rerank_top1_degrade_on_rerank_error():
    """Rerank 抛出 RerankError → 降级使用 candidates[0]，meta__rerank_used=False"""
    from scripts.rerank_client import RerankError
    tid = _create_task("北京今年GDP")
    rerank_cfg = {"url": "http://rerank:7000", "model": "test-rerank"}
    query = "北京市 2025 年 GDP 总量"

    with mock.patch("scripts.rerank_client.rerank",
                    side_effect=RerankError("rerank service down")), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rerank_top1(SAMPLE_CANDIDATES, query, tid, rerank_cfg)

    assert result == SAMPLE_CANDIDATES[0]

    mock_update.assert_any_call(tid, stage="reranking")
    mock_update.assert_any_call(tid, artifacts__best=SAMPLE_CANDIDATES[0],
                                meta__rerank_used=False)

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["best"] == SAMPLE_CANDIDATES[0]
    assert task["meta"]["rerank_used"] is False


# ============================================================
# rerank_top1 — 通用异常降级
# ============================================================

def test_rerank_top1_degrade_on_generic_exception():
    """Rerank 抛出通用 RuntimeError → 降级使用 candidates[0]，meta__rerank_used=False"""
    tid = _create_task("北京今年GDP")
    rerank_cfg = {"url": "http://rerank:7000", "model": "test-rerank"}
    query = "北京市 2025 年 GDP 总量"

    with mock.patch("scripts.rerank_client.rerank",
                    side_effect=RuntimeError("network timeout")), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rerank_top1(SAMPLE_CANDIDATES, query, tid, rerank_cfg)

    assert result == SAMPLE_CANDIDATES[0]

    mock_update.assert_any_call(tid, stage="reranking")
    mock_update.assert_any_call(tid, artifacts__best=SAMPLE_CANDIDATES[0],
                                meta__rerank_used=False)

    task = rag_task_store.get_task(tid)
    assert task["meta"]["rerank_used"] is False


# ============================================================
# locate_spec — 辅助：计算 skill 根路径
# ============================================================

def _skill_root():
    """返回 skill 根目录，与 locate_spec 内部计算方式一致。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(rag_pipeline.__file__)))


# ============================================================
# locate_spec — 通过 dataset_id 路径找到
# ============================================================

def test_locate_spec_found_via_dataset_id():
    """第一个 candidate 的 dataset_id 路径存在 → 返回 spec 内容"""
    tid = _create_task("北京GDP")
    spec_content = "# Database Spec for ds1\n\n## Tables\n- gdp_summary\n"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")

    def mock_exists(p):
        return p == ds1_path

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", mock.mock_open(read_data=spec_content)), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == spec_content
    mock_update.assert_any_call(tid, stage="generating_sql")
    mock_update.assert_any_call(tid, artifacts__source_excel="report_2025.xlsx")

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["source_excel"] == "report_2025.xlsx"


# ============================================================
# locate_spec — 通过 source_excel stem 路径找到
# ============================================================

def test_locate_spec_found_via_source_excel_stem():
    """dataset_id 路径不存在，source_excel stem 路径存在 → 返回 spec 内容"""
    tid = _create_task("北京GDP")
    spec_content = "# Database Spec for report_2025\n"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")
    stem_path = os.path.join(root, "data", "report_2025", "database-spec.md")

    def mock_exists(p):
        return p == stem_path  # ds1_path 不存在，stem_path 存在

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", mock.mock_open(read_data=spec_content)), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == spec_content
    mock_update.assert_any_call(tid, artifacts__source_excel="report_2025.xlsx")


# ============================================================
# locate_spec — 未找到
# ============================================================

def test_locate_spec_not_found_returns_empty():
    """所有候选路径都不存在 → 返回空字符串"""
    tid = _create_task("北京GDP")

    with mock.patch("os.path.exists", return_value=False), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == ""
    mock_update.assert_any_call(tid, stage="generating_sql")


# ============================================================
# locate_spec — OSError 跳过
# ============================================================

def test_locate_spec_oserror_skipped():
    """读取 spec 文件时抛出 OSError → 跳过该路径，继续尝试下一个"""
    tid = _create_task("北京GDP")
    spec_content = "# Spec from ds2 candidate\n"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")
    ds2_path = os.path.join(root, "data", "ds2", "database-spec.md")

    def mock_exists(p):
        return p in (ds1_path, ds2_path)

    m_open = mock.mock_open(read_data=spec_content)

    def mock_open_side_effect(path, *args, **kwargs):
        if path == ds1_path:
            raise OSError("Permission denied")
        return m_open()

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", side_effect=mock_open_side_effect), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == spec_content
    mock_update.assert_any_call(tid, stage="generating_sql")
    mock_update.assert_any_call(tid, artifacts__source_excel="economic_2025.xlsx")
