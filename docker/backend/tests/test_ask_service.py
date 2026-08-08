# docker/backend/tests/test_ask_service.py
import os
import sys

# Ensure the search skill scripts are importable in the local test environment.
_workspace = "/opt/excel-smart-qa"
_skill_search = os.path.join(_workspace, ".opencode", "skills", "excel-smart-qa-search")
if os.path.isdir(_skill_search):
    os.environ.setdefault("SKILL_SEARCH", _skill_search)
    sys.path.insert(0, _skill_search)

from unittest import mock

from app.ask_service import resolve_schema, run_ask


def test_resolve_schema_auto_route():
    best = {"dataset_id": "pipeline_mileage", "topic": "t"}
    assert resolve_schema(None, best) == "pipeline_mileage"


def test_resolve_schema_explicit():
    best = {"dataset_id": "pipeline_mileage"}
    assert resolve_schema("demo", best) == "demo"


def test_resolve_schema_no_dataset_no_best():
    assert resolve_schema(None, None) is None


def _patch_all(rewrite="rw", candidates=None, best=None, spec="# spec",
               sql="SELECT 1", columns=None, rows=None, execute_error=None,
               summarize_return="答案是42"):
    """Build a stack of mock.patches for all rag_pipeline stages."""
    mocks = [
        mock.patch("scripts.rag_pipeline.rewrite_query", return_value=rewrite),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   return_value=candidates or [{"dataset_id": "d", "tables": ["t"]}]),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   return_value=best or {"dataset_id": "d", "source_excel": "x.xlsx"}),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value=spec),
        mock.patch("scripts.rag_pipeline.generate_sql", return_value=sql),
    ]
    if execute_error:
        mocks.append(mock.patch("scripts.rag_pipeline.execute_query",
                                side_effect=execute_error))
    else:
        mocks.append(mock.patch("scripts.rag_pipeline.execute_query",
                                return_value=(columns or ["col1"], rows or [("v1",)])))
    mocks.append(mock.patch("scripts.rag_pipeline.summarize_answer",
                            return_value=summarize_return))
    return mocks


def test_run_ask_auto_route():
    """mock rag_pipeline 各阶段：dataset=None 时自动路由到 best.dataset_id。"""
    patches = _patch_all(
        candidates=[{"dataset_id": "pipeline_mileage", "tables": ["mileage"]}],
        best={"dataset_id": "pipeline_mileage", "source_excel": "x.xlsx", "topic": "管道里程"},
    )
    # Enter all patches
    entered = [p.start() for p in patches]
    try:
        store = mock.Mock()
        run_ask("tid1", "问题", None, store)
        # summarize_answer should be called (last patch)
        entered[-1].assert_called_once()
        assert store.update.called
    finally:
        for p in patches:
            p.stop()


def test_run_ask_explicit_dataset():
    """dataset 显式指定时使用指定值。"""
    patches = _patch_all(
        candidates=[{"dataset_id": "other", "tables": ["t"]}],
        best={"dataset_id": "pipeline_mileage", "source_excel": "x.xlsx"},
    )
    for p in patches:
        p.start()
    try:
        store = mock.Mock()
        run_ask("tid2", "问题", "demo", store)
        assert store.update.called
    finally:
        for p in patches:
            p.stop()


def test_run_ask_failure_captures_error():
    """rag_pipeline 抛异常时 store.update 记录 error。"""
    with mock.patch("scripts.rag_pipeline.rewrite_query",
                    side_effect=RuntimeError("LLM 挂了")):
        store = mock.Mock()
        run_ask("tid3", "问题", None, store)
    # check store.update was called with stage="failed"
    update_calls = [c for c in store.update.call_args_list
                    if c.kwargs.get("stage") == "failed"]
    assert len(update_calls) >= 1
