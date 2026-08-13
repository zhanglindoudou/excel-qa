# -*- coding: utf-8 -*-
"""rag_qa CLI 主入口与流水线串联测试。"""

import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scripts  # noqa: E402 — 为 mock 断言提供 scripts.rag_qa 引用


# ============================================================
# RED — 此时 rag_qa.py 不存在，import 应抛 ModuleNotFoundError
# ============================================================
# 当实现完成后，以下 import 才会成功：
# from scripts import rag_qa


# ============================================================
# helpers
# ============================================================

def _mock_args(**overrides):
    """构造一个类 argparse.Namespace 的 mock 对象。"""
    defaults = {
        "query": "test query",
        "dataset": "test_dataset",
        "llm_url": "http://llm:8000",
        "llm_model": "test-model",
        "rerank_url": "http://rerank:7000",
        "rerank_model": "test-rerank",
        "embed_url": "http://embed:9000",
        "model": "test-embed",
        "database": "excel_qa",
        "pg_host": "localhost",
        "pg_port": "5432",
        "user": "user",
        "password": "pass",
        "temperature": 0.3,
    }
    defaults.update(overrides)
    return mock.MagicMock(**defaults)


def _mock_db_configs():
    """返回 db_utils 四个加载器的 patch 装饰器嵌套。"""
    return (
        mock.patch("scripts.rag_qa.db_utils.llm_params",
                   return_value={"url": "http://llm:8000", "model": "test-model",
                                 "temperature": 0.3, "max_tokens": 2000, "timeout": 120}),
        mock.patch("scripts.rag_qa.db_utils.postgres_params",
                   return_value={"database": "excel_qa", "host": "localhost",
                                 "port": 5432, "user": "user", "password": "pass"}),
        mock.patch("scripts.rag_qa.db_utils.embedding_params",
                   return_value={"url": "http://embed:9000", "model": "test-embed", "dim": 768}),
        mock.patch("scripts.rag_qa.db_utils.rerank_params",
                   return_value={"url": "http://rerank:7000", "model": "test-rerank", "top_k": 1}),
    )


def _mock_all_stages(**overrides):
    """返回所有阶段函数 + task store 的 mock 装饰器嵌套。

    overrides 可覆盖各 mock 的返回值，例如:
        _mock_all_stages(rewrite_query_return="rewritten",
                         summarize_answer_return="The answer is 42!")
    """
    task_id = "mock-task-001"
    return (
        mock.patch("scripts.rag_qa.create_task", return_value=task_id),
        mock.patch("scripts.rag_qa.get_task", return_value={
            "task_id": task_id, "stage": "done",
            "artifacts": {"answer": "mock answer"},
            "meta": {"rewrite_ok": True, "rerank_used": True, "answer_ok": True, "error": None},
        }),
        mock.patch("scripts.rag_qa.rewrite_query",
                   return_value=overrides.get("rewrite_query_return", "rewritten query")),
        mock.patch("scripts.rag_qa.retrieve_top5",
                   return_value=overrides.get("retrieve_top5_return",
                                             [{"chunk_id": "c001", "topic": "Test",
                                               "source_excel": "test.xlsx"}])),
        mock.patch("scripts.rag_qa.rerank_top1",
                   return_value=overrides.get("rerank_top1_return",
                                             {"chunk_id": "c001", "topic": "Test",
                                              "source_excel": "test.xlsx"})),
        mock.patch("scripts.rag_qa.locate_spec",
                   return_value=overrides.get("locate_spec_return", "# Database Spec\n")),
        mock.patch("scripts.rag_qa.generate_sql",
                   return_value=overrides.get("generate_sql_return", "SELECT 1")),
        mock.patch("scripts.rag_qa.execute_query",
                   return_value=overrides.get("execute_query_return",
                                             (["col1"], [["val1"]]))),
        mock.patch("scripts.rag_qa.summarize_answer",
                   return_value=overrides.get("summarize_answer_return", "The answer is 42!")),
    )


def _enter_mocks(patch_tuples):
    """对一组 (patcher, ...) 调用 __enter__，返回结果列表。"""
    return [p.__enter__() for p in patch_tuples]


def _exit_mocks(patch_tuples):
    """对一组 (patcher, ...) 调用 __exit__。"""
    for p in patch_tuples:
        p.__exit__(None, None, None)


# ============================================================
# RED — 确认 rag_qa 尚未存在
# ============================================================

def test_import_succeeds():
    """GREEN 阶段：rag_qa.py 存在，import 应成功，且导出两个生产函数。"""
    from scripts import rag_qa  # noqa: F401 — 仅验证导入不崩溃
    assert hasattr(rag_qa, "run_pipeline")
    assert hasattr(rag_qa, "main")


# ============================================================
# run_pipeline — 完整流水线
# ============================================================

def test_run_pipeline_happy_path():
    """mock 全部 6 阶段 + 配置 → run_pipeline 返回完整结果字典"""
    from scripts import rag_qa

    args = _mock_args()
    stages = _mock_all_stages()
    configs = _mock_db_configs()
    all_mocks = tuple(stages) + tuple(configs)

    entered = _enter_mocks(all_mocks)
    # 从 stage patchers 捕获 mock 引用（索引 0-8 = _mock_all_stages, 9-12 = configs）
    mock_create = entered[0]
    mock_get = entered[1]
    mock_rewrite = entered[2]
    mock_retrieve = entered[3]
    mock_rerank = entered[4]
    mock_locate = entered[5]
    mock_generate = entered[6]
    mock_execute = entered[7]
    mock_summarize = entered[8]
    mock_llm_params = entered[9]
    mock_postgres_params = entered[10]
    mock_embedding_params = entered[11]
    mock_rerank_params = entered[12]
    try:
        result = rag_qa.run_pipeline("北京GDP是多少", "test_dataset", args)
    finally:
        _exit_mocks(all_mocks)

    assert isinstance(result, dict)
    assert "answer" in result
    assert result["answer"] == "The answer is 42!"
    assert "stage" in result
    assert result["stage"] == "done"
    assert "artifacts" in result
    assert "meta" in result

    # 验证 config loaders 各调用一次
    mock_llm_params.assert_called_once_with(args)
    mock_postgres_params.assert_called_once_with(args)
    mock_embedding_params.assert_called_once_with(args)
    mock_rerank_params.assert_called_once_with(args)

    # 验证 create_task / get_task
    mock_create.assert_called_once_with("北京GDP是多少", "test_dataset")
    mock_get.assert_called_once_with("mock-task-001")

    # 阶段 1：rewrite_query(query, task_id, llm_cfg)
    mock_rewrite.assert_called_once_with("北京GDP是多少", "mock-task-001", mock.ANY)
    # 阶段 2：retrieve_top5(rewritten, dataset, task_id, pg_params, embed_cfg, threshold=..., top_k=...)
    mock_retrieve.assert_called_once_with(
        "rewritten query", "test_dataset", "mock-task-001", mock.ANY, mock.ANY,
        threshold=mock.ANY, top_k=mock.ANY)
    # 阶段 3：rerank_top1(candidates, rewritten, task_id, rerank_cfg)
    mock_rerank.assert_called_once_with(mock.ANY, "rewritten query", "mock-task-001", mock.ANY)
    # 阶段 4：locate_spec(candidates, task_id, minio_cfg)
    mock_locate.assert_called_once_with(mock.ANY, "mock-task-001", mock.ANY, schema="test_dataset")
    # 阶段 5：generate_sql(rewritten, spec_content, task_id, llm_cfg, schema=..., tables=...)
    mock_generate.assert_called_once_with(
        "rewritten query", "# Database Spec\n", "mock-task-001", mock.ANY,
        schema="test_dataset", tables=[])
    # 阶段 6：execute_query(sql, task_id, pg_params, tables=..., schema=...)
    mock_execute.assert_called_once_with(
        "SELECT 1", "mock-task-001", mock.ANY, tables=[], schema="test_dataset")
    # 阶段 7：summarize_answer(rewritten, best, columns, rows, sql, task_id, llm_cfg)
    mock_summarize.assert_called_once_with(
        "rewritten query", mock.ANY, mock.ANY, mock.ANY, "SELECT 1", "mock-task-001", mock.ANY)


def test_run_pipeline_schema_uses_raw_dataset_uuid():
    """查询侧不再 normalize：数字开头 uuid 直接作为 schema（不加 ds_ 前缀，否则 0 命中）。"""
    from scripts import rag_qa

    uuid = "1a2b3c4d5e6f7890"
    args = _mock_args(dataset=uuid)
    stages = _mock_all_stages()
    configs = _mock_db_configs()
    all_mocks = tuple(stages) + tuple(configs)

    entered = _enter_mocks(all_mocks)
    mock_locate = entered[5]
    mock_generate = entered[6]
    mock_execute = entered[7]
    try:
        rag_qa.run_pipeline("北京GDP是多少", uuid, args)
    finally:
        _exit_mocks(all_mocks)

    # locate_spec/generate_sql/execute_query 均收到原始 uuid（normalize 会给数字开头 uuid 加 ds_ 前缀）
    mock_locate.assert_called_once_with(mock.ANY, "mock-task-001", mock.ANY, schema=uuid)
    mock_generate.assert_called_once_with(
        "rewritten query", "# Database Spec\n", "mock-task-001", mock.ANY,
        schema=uuid, tables=[])
    mock_execute.assert_called_once_with(
        "SELECT 1", "mock-task-001", mock.ANY, tables=[], schema=uuid)


def test_run_pipeline_no_spec_warns_to_stderr():
    """locate_spec 返回空字符串 → 打印 warn 到 stderr，不崩溃"""
    from scripts import rag_qa

    args = _mock_args()
    stages = _mock_all_stages(locate_spec_return="")
    all_mocks = tuple(stages) + tuple(_mock_db_configs())

    entered = _enter_mocks(all_mocks)
    mock_generate = entered[6]  # generate_sql 在第 6 个位置
    try:
        with mock.patch("sys.stderr", new_callable=lambda: open(os.devnull, "w")):
            result = rag_qa.run_pipeline("test", "ds", args)
    finally:
        _exit_mocks(all_mocks)

    assert result["answer"] == "The answer is 42!"
    # verify generate_sql was still called even with empty spec
    mock_generate.assert_called_once()
    # the rewritten query (not original) is passed to generate_sql
    _, spec_arg, _, _ = mock_generate.call_args[0]
    assert spec_arg == ""


def test_run_pipeline_no_rows_warns_to_stderr():
    """execute_query 返回空 rows → 打印 warn 到 stderr，不崩溃"""
    from scripts import rag_qa

    args = _mock_args()
    stages = _mock_all_stages(execute_query_return=(["col1"], []))
    all_mocks = tuple(stages) + tuple(_mock_db_configs())

    entered = _enter_mocks(all_mocks)
    mock_summarize = entered[8]  # summarize_answer 在第 8 个位置
    try:
        result = rag_qa.run_pipeline("test", "ds", args)
    finally:
        _exit_mocks(all_mocks)

    assert result["answer"] == "The answer is 42!"
    mock_summarize.assert_called_once()
    # rows 应为空列表（execute_query 返回 (["col1"], [])）
    _, _, _, rows_arg, _, _, _ = mock_summarize.call_args[0]
    assert rows_arg == []


# ============================================================
# main — happy path
# ============================================================

def test_main_happy_path_exit_0():
    """run_pipeline 返回 stage='done' → main 返回 0，stdout 输出有效 JSON"""
    from scripts import rag_qa

    stages = _mock_all_stages()
    configs = _mock_db_configs()
    all_mocks = tuple(stages) + tuple(configs)

    entered = _enter_mocks(all_mocks)
    try:
        with mock.patch("sys.stdout", new_callable=lambda: open(os.devnull, "w")), \
             mock.patch("sys.stderr", new_callable=lambda: open(os.devnull, "w")):
            exit_code = rag_qa.main(["--query", "x", "--dataset", "d"])
    finally:
        _exit_mocks(all_mocks)

    assert exit_code == 0


def test_main_stdout_is_valid_json():
    """main 打印到 stdout 的是有效 JSON，ensure_ascii=False + indent=2"""
    from scripts import rag_qa
    from io import StringIO

    stages = _mock_all_stages()
    configs = _mock_db_configs()
    all_mocks = tuple(stages) + tuple(configs)

    entered = _enter_mocks(all_mocks)
    try:
        stdout_buf = StringIO()
        stderr_buf = StringIO()
        with mock.patch("sys.stdout", stdout_buf), \
             mock.patch("sys.stderr", stderr_buf):
            exit_code = rag_qa.main(["--query", "x", "--dataset", "d"])
    finally:
        _exit_mocks(all_mocks)

    assert exit_code == 0
    output = stdout_buf.getvalue()
    parsed = json.loads(output)
    assert parsed["answer"] == "The answer is 42!"
    assert parsed["stage"] == "done"
    assert "artifacts" in parsed
    assert "meta" in parsed


def test_main_non_done_exit_1():
    """run_pipeline 返回 stage='failed' → main 返回 1"""
    from scripts import rag_qa

    stages = _mock_all_stages()
    configs = _mock_db_configs()
    # 覆盖 get_task 返回 stage=failed
    task_id = "mock-task-fail"
    overrides = (
        mock.patch("scripts.rag_qa.get_task", return_value={
            "task_id": task_id, "stage": "failed",
            "artifacts": {}, "meta": {"error": "something went wrong"},
        }),
    )
    all_mocks = tuple(stages[:1]) + tuple(overrides) + tuple(stages[2:]) + tuple(configs)

    entered = _enter_mocks(all_mocks)
    try:
        with mock.patch("sys.stdout", new_callable=lambda: open(os.devnull, "w")), \
             mock.patch("sys.stderr", new_callable=lambda: open(os.devnull, "w")):
            exit_code = rag_qa.main(["--query", "x"])
    finally:
        _exit_mocks(all_mocks)

    assert exit_code == 1


def test_main_missing_query_raises_system_exit():
    """缺少 --query → argparse 抛出 SystemExit"""
    from scripts import rag_qa

    with pytest.raises(SystemExit):
        rag_qa.main([])


def test_main_stderr_info_lines():
    """main 打印 info 行到 stderr"""
    from scripts import rag_qa
    from io import StringIO

    stages = _mock_all_stages()
    configs = _mock_db_configs()
    all_mocks = tuple(stages) + tuple(configs)

    entered = _enter_mocks(all_mocks)
    try:
        stderr_buf = StringIO()
        with mock.patch("sys.stdout", new_callable=lambda: open(os.devnull, "w")), \
             mock.patch("sys.stderr", stderr_buf):
            rag_qa.main(["--query", "北京GDP", "--dataset", "pipeline"])

        stderr_output = stderr_buf.getvalue()
    finally:
        _exit_mocks(all_mocks)

    assert "[info]" in stderr_output
    assert "北京GDP" in stderr_output
    assert "pipeline" in stderr_output


def test_main_no_dataset_info():
    """没有 --dataset 时不打印数据集 info"""
    from scripts import rag_qa
    from io import StringIO

    stages = _mock_all_stages()
    configs = _mock_db_configs()
    all_mocks = tuple(stages) + tuple(configs)

    entered = _enter_mocks(all_mocks)
    try:
        stderr_buf = StringIO()
        with mock.patch("sys.stdout", new_callable=lambda: open(os.devnull, "w")), \
             mock.patch("sys.stderr", stderr_buf):
            rag_qa.main(["--query", "test"])

        stderr_output = stderr_buf.getvalue()
    finally:
        _exit_mocks(all_mocks)

    assert "[info] 数据集" not in stderr_output


# ============================================================
# F1 — pg-host/pg-port 桥接
# ============================================================

def test_main_pg_host_port_bridge():
    """F1：--pg-host/--pg-port 桥接到 args.host/args.port ← RED 阶段先失败"""
    from scripts import rag_qa
    from io import StringIO

    fake_result = {"answer": "ok", "stage": "done", "artifacts": {}, "meta": {}}
    with mock.patch("scripts.rag_qa.run_pipeline", return_value=fake_result) as mock_run:
        stdout_buf = StringIO()
        stderr_buf = StringIO()
        with mock.patch("sys.stdout", stdout_buf), mock.patch("sys.stderr", stderr_buf):
            exit_code = rag_qa.main(
                ["--query", "x", "--pg-host", "10.0.0.5", "--pg-port", "5433"]
            )

    assert exit_code == 0
    call_args = mock_run.call_args[0]
    actual_query, actual_dataset, actual_args = call_args
    assert actual_args.host == "10.0.0.5"
    assert actual_args.port == "5433"
