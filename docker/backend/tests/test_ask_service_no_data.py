# docker/backend/tests/test_ask_service_no_data.py
"""无数据规则：查询 0 行或执行失败时，禁止调用 summarize_answer 编造答案。"""
import os
import sys

# Ensure the search skill scripts are importable in the local test environment.
_workspace = "/opt/excel-smart-qa"
_skill_search = os.path.join(_workspace, ".opencode", "skills", "excel-smart-qa-search")
if os.path.isdir(_skill_search):
    os.environ.setdefault("SKILL_SEARCH", _skill_search)
    sys.path.insert(0, _skill_search)

from unittest import mock

from app.ask_service import run_ask


def _start_patches(patches):
    """Enter all patches and return the list of mock objects."""
    return [p.start() for p in patches]


def test_empty_rows_skips_summarize():
    """rows 为空 → answer 为「未找到相关数据」，summarize_answer 不被调用。"""
    patches = [
        mock.patch("scripts.rag_pipeline.rewrite_query", return_value="rw"),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   return_value=[{"dataset_id": "d", "tables": ["t"]}]),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   return_value={"dataset_id": "d", "source_excel": "x.xlsx"}),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"),
        mock.patch("scripts.rag_pipeline.generate_sql", return_value="SELECT 1"),
        mock.patch("scripts.rag_pipeline.execute_query",
                   return_value=(["c"], [])),
        mock.patch("scripts.rag_pipeline.summarize_answer"),
    ]
    entered = _start_patches(patches)
    try:
        store = mock.Mock()
        run_ask("tid", "问题", None, store)
        # summarize_answer (last patch) should NOT be called
        entered[-1].assert_not_called()
        update_kwargs = store.update.call_args.kwargs
        assert "未找到相关数据" in update_kwargs["artifacts"]["answer"]
    finally:
        for p in patches:
            p.stop()


def test_execute_error_skips_summarize():
    """execute_query 抛错 → answer 含「未找到相关数据」，summarize_answer 不被调用。"""
    patches = [
        mock.patch("scripts.rag_pipeline.rewrite_query", return_value="rw"),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   return_value=[{"dataset_id": "d", "tables": ["t"]}]),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   return_value={"dataset_id": "d"}),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"),
        mock.patch("scripts.rag_pipeline.generate_sql", return_value="SELECT 1"),
        mock.patch("scripts.rag_pipeline.execute_query",
                   side_effect=RuntimeError("column x does not exist")),
        mock.patch("scripts.rag_pipeline.summarize_answer"),
    ]
    entered = _start_patches(patches)
    try:
        store = mock.Mock()
        run_ask("tid2", "问题", None, store)
        # summarize_answer (last patch) should NOT be called
        entered[-1].assert_not_called()
        update_kwargs = store.update.call_args.kwargs
        assert "未找到相关数据" in update_kwargs["artifacts"]["answer"]
    finally:
        for p in patches:
            p.stop()
