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
        mock.patch("scripts.rag_pipeline.generate_candidates",
                   return_value={"sql": "SELECT 1", "columns": ["c"], "rows": [],
                                 "difficulty": "easy", "candidates": 1,
                                 "groups": 1, "judge": False}),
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
    """候选全部执行失败（_CandidatesError mode=exec）→ 走执行失败重试链，
    重试仍失败 → answer 含「未找到相关数据」，summarize_answer 不被调用。"""
    from scripts import rag_pipeline
    _gen_err = rag_pipeline._CandidatesError(
        "SQL 候选全部失败: A:exec:column x does not exist", "exec", "SELECT 1")
    patches = [
        mock.patch("scripts.rag_pipeline.rewrite_query", return_value="rw"),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   return_value=[{"dataset_id": "d", "tables": ["t"]}]),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   return_value={"dataset_id": "d"}),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"),
        mock.patch("scripts.rag_pipeline.generate_candidates",
                   side_effect=_gen_err),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_error",
                   return_value=None),
        mock.patch("scripts.rag_pipeline.execute_query",
                   return_value=(["c"], [])),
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


def test_gen_mode_error_with_last_sql_enters_regen():
    """候选链 explain/安全校验全灭（mode=gen）但留下过 SQL → 不直抛，
    走 regenerate_sql_with_error 重生一次（v9 回归：孤儿右括号 3 候选全灭死路）。"""
    from scripts import rag_pipeline
    _gen_err = rag_pipeline._CandidatesError(
        "SQL 候选全部失败: A:explain:syntax error at or near \")\": B:gen:"
        "SQL 安全校验不通过: C:explain:syntax error at or near \")\":",
        "gen", "SELECT broken FROM t)")
    patches = [
        mock.patch("scripts.rag_pipeline.rewrite_query", return_value="rw"),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   return_value=[{"dataset_id": "d", "tables": ["t"]}]),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   return_value={"dataset_id": "d"}),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"),
        mock.patch("scripts.rag_pipeline.generate_candidates",
                   side_effect=_gen_err),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_error",
                   return_value="SELECT 1"),
        mock.patch("scripts.rag_pipeline.execute_query",
                   return_value=(["c"], [["x"]])),
        mock.patch("scripts.rag_pipeline.summarize_answer",
                   return_value="答案ok"),
    ]
    entered = _start_patches(patches)
    try:
        store = mock.Mock()
        run_ask("tid3", "问题", None, store)
        regen = entered[5]
        regen.assert_called_once()
        # 重生 SQL 被执行（execute_query 第 2 次：第 1 次已由 generate_candidates 内部消化）
        executed = [c.args[0] for c in entered[6].call_args_list]
        assert "SELECT 1" in executed
        update_kwargs = store.update.call_args.kwargs
        assert "未找到相关数据" not in update_kwargs["artifacts"]["answer"]
        assert update_kwargs["meta"].get("sql_retried_error") is True
    finally:
        for p in patches:
            p.stop()


def test_gen_mode_error_without_last_sql_raises():
    """mode=gen 且从未生成出 SQL（last_sql 空）→ 保持原语义：直接上抛。"""
    from scripts import rag_pipeline
    _gen_err = rag_pipeline._CandidatesError(
        "SQL 候选全部失败（未生成）", "gen", "")
    patches = [
        mock.patch("scripts.rag_pipeline.rewrite_query", return_value="rw"),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   return_value=[{"dataset_id": "d", "tables": ["t"]}]),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   return_value={"dataset_id": "d"}),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"),
        mock.patch("scripts.rag_pipeline.generate_candidates",
                   side_effect=_gen_err),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_error"),
        mock.patch("scripts.rag_pipeline.summarize_answer"),
    ]
    entered = _start_patches(patches)
    try:
        store = mock.Mock()
        run_ask("tid4", "问题", None, store)
        entered[5].assert_not_called()  # 不该走重生链
    finally:
        for p in patches:
            p.stop()
