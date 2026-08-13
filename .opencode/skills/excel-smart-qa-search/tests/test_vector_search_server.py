# -*- coding: utf-8 -*-
"""HTTP 检索服务测试（FastAPI TestClient + mock 检索核心）"""
import concurrent.futures
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import vector_search_server


@pytest.fixture
def mock_app(monkeypatch):
    """构造 FastAPI app，注入 mock 检索核心。"""
    monkeypatch.setattr(vector_search_server.db_utils, "postgres_params",
                        lambda args: {"database": "excel_qa", "host": "localhost"})

    args = mock.Mock()
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""
    return vector_search_server.create_app(args)


@pytest.fixture
def client(mock_app):
    """FastAPI TestClient"""
    from fastapi.testclient import TestClient
    return TestClient(mock_app)


def test_search_endpoint_returns_json(client, monkeypatch):
    """GET /search?q=... 返回正确 JSON 结构"""
    mock_results = [
        {
            "dataset_id": "test_ds", "topic": "总览", "chunk_id": "总览",
            "content": "管道总里程为 15000 公里", "similarity": 0.8523,
            "tables": ["管道里程明细"], "files": ["chunks/总览/chunk.json"],
            "source_excel": "pipeline.xlsx", "trace_available": True,
        }
    ]
    monkeypatch.setattr(vector_search_server, "search",
                        lambda query, dataset, top_k, threshold, params, embed_url, model: mock_results)

    response = client.get("/search", params={"q": "管道里程"})
    assert response.status_code == 200
    data = response.json()
    assert data["query"] == "管道里程"
    assert len(data["results"]) == 1
    assert data["results"][0]["topic"] == "总览"
    assert data["results"][0]["similarity"] == 0.8523


def test_search_endpoint_no_hit(client, monkeypatch):
    """无命中：返回空 results 列表"""
    monkeypatch.setattr(vector_search_server, "search",
                        lambda *a, **kw: [])

    response = client.get("/search", params={"q": "不存在的查询"})
    assert response.status_code == 200
    data = response.json()
    assert data["results"] == []


def test_search_endpoint_with_dataset(client, monkeypatch):
    """带 dataset 参数正确传递"""
    search_calls = []

    def _capture(query, dataset, top_k, threshold, params, embed_url, model):
        search_calls.append({"query": query, "dataset": dataset})
        return []

    monkeypatch.setattr(vector_search_server, "search", _capture)

    response = client.get("/search", params={"q": "测试", "dataset": "my_ds"})
    assert response.status_code == 200
    assert search_calls[0]["dataset"] == "my_ds"


def test_search_endpoint_with_options(client, monkeypatch):
    """带 k 和 threshold 参数正确传递"""
    search_calls = []

    def _capture(query, dataset, top_k, threshold, params, embed_url, model):
        search_calls.append({"top_k": top_k, "threshold": threshold})
        return []

    monkeypatch.setattr(vector_search_server, "search", _capture)

    response = client.get("/search", params={"q": "测试", "k": "10", "threshold": "0.7"})
    assert response.status_code == 200
    assert search_calls[0]["top_k"] == 10
    assert search_calls[0]["threshold"] == 0.7


def test_search_endpoint_server_error(client, monkeypatch):
    """异常时返回 500 JSON"""
    def _fail(*a, **kw):
        raise RuntimeError("数据库连接失败")

    monkeypatch.setattr(vector_search_server, "search", _fail)

    response = client.get("/search", params={"q": "测试"})
    assert response.status_code == 500
    data = response.json()
    assert "error" in data
    assert "数据库连接失败" in data["error"]


def test_main_pg_host_not_polluted_by_http_host(monkeypatch):
    """未指定 --pg-host 时，PG host 不应回退到 HTTP 监听地址 0.0.0.0"""
    captured = {}

    def _fake_create_app(pg_args):
        captured["pg_args"] = pg_args
        return mock.Mock()

    monkeypatch.setattr(vector_search_server, "create_app", _fake_create_app)
    monkeypatch.setattr("uvicorn.run", lambda *a, **kw: None)

    vector_search_server.main(["--host", "0.0.0.0", "--port", "8011"])
    assert captured["pg_args"].host is None


# ========================
# Task 8: /ask and /ask/result endpoint tests
# ========================

def _make_mock_args():
    """Create a minimal mock args object for create_app."""
    a = mock.Mock()
    a.embed_url = "http://localhost:8006"
    a.model = "gemma3:4b"
    a.database = "excel_qa"
    a.host = "localhost"
    a.port = "5432"
    a.user = "postgres"
    a.password = ""
    return a


def _patch_store_and_app(monkeypatch, create_task_ret="mock-task-123", get_task_fn=None):
    """Patch rag_task_store + executor, return (app, submit_calls, mock_args)."""
    monkeypatch.setattr("scripts.rag_task_store.create_task",
                        lambda q, d=None: create_task_ret)
    if get_task_fn is not None:
        monkeypatch.setattr("scripts.rag_task_store.get_task", get_task_fn)
    monkeypatch.setattr(vector_search_server.db_utils, "postgres_params",
                        lambda args: {"database": "excel_qa", "host": "localhost"})

    # Capture submit calls but do NOT execute real pipeline
    submit_calls = []

    class _MockFuture:
        def result(self, timeout=None):
            pass

        def done(self):
            return True

    def _mock_submit(fn, *args, **kwargs):
        submit_calls.append({"fn": fn, "args": args, "kwargs": kwargs})
        return _MockFuture()

    monkeypatch.setattr(concurrent.futures.ThreadPoolExecutor, "submit", _mock_submit)

    mock_args = _make_mock_args()
    app = vector_search_server.create_app(mock_args)
    from fastapi.testclient import TestClient
    return app, TestClient(app), submit_calls, mock_args


def test_ask_endpoint_returns_task_id(monkeypatch):
    """POST /ask: returns {"task_id": "..."} and submits background job"""
    app, client, submit_calls, mock_args = _patch_store_and_app(monkeypatch)

    response = client.post("/ask", json={"query": "测试查询", "dataset": "test_ds"})
    assert response.status_code == 200
    data = response.json()
    assert data["task_id"] == "mock-task-123"
    assert len(submit_calls) == 1
    # Verify the executor received correct args
    assert submit_calls[0]["args"][0].__name__ == "_execute_pipeline"  # actual callable
    assert submit_calls[0]["args"][1] == "mock-task-123"   # task_id
    assert submit_calls[0]["args"][2] == "测试查询"          # query
    assert submit_calls[0]["args"][3] == "test_ds"           # dataset
    assert submit_calls[0]["args"][4] is mock_args           # F2: must be args, not pg_params dict


def test_ask_result_done_task(monkeypatch):
    """GET /ask/result: done task returns full artifacts"""
    done_task = {
        "task_id": "done-123",
        "stage": "done",
        "artifacts": {
            "answer": "答案是42",
            "sql": "SELECT count(*) FROM t",
            "columns": ["cnt"],
            "rows": [[42]],
            "topic": "总览",
            "source_excel": "test.xlsx",
        },
        "meta": {},
    }
    app, client, _, _ = _patch_store_and_app(
        monkeypatch,
        get_task_fn=lambda tid: done_task if tid == "done-123" else None,
    )

    response = client.get("/ask/result", params={"task_id": "done-123"})
    assert response.status_code == 200
    data = response.json()
    assert data["task_id"] == "done-123"
    assert data["stage"] == "done"
    assert data["status"] == "done"
    assert data["artifacts"]["answer"] == "答案是42"
    assert data["artifacts"]["sql"] == "SELECT count(*) FROM t"
    assert data["artifacts"]["columns"] == ["cnt"]
    assert data["artifacts"]["rows"] == [[42]]
    assert data["artifacts"]["topic"] == "总览"
    assert data["artifacts"]["source_excel"] == "test.xlsx"


def test_ask_result_failed_task(monkeypatch):
    """GET /ask/result: failed task returns error from meta"""
    failed_task = {
        "task_id": "fail-123",
        "stage": "failed",
        "artifacts": {},
        "meta": {"error": "LLM 调用超时"},
    }
    app, client, _, _ = _patch_store_and_app(
        monkeypatch,
        get_task_fn=lambda tid: failed_task if tid == "fail-123" else None,
    )

    response = client.get("/ask/result", params={"task_id": "fail-123"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "failed"
    assert data["error"] == "LLM 调用超时"


def test_ask_result_running_task(monkeypatch):
    """GET /ask/result: running task returns rewritten_query and candidates_count"""
    running_task = {
        "task_id": "run-123",
        "stage": "retrieving",
        "artifacts": {
            "rewritten_query": "改写后的查询文本",
            "candidates": [{"id": 1}, {"id": 2}, {"id": 3}],
        },
        "meta": {},
    }
    app, client, _, _ = _patch_store_and_app(
        monkeypatch,
        get_task_fn=lambda tid: running_task if tid == "run-123" else None,
    )

    response = client.get("/ask/result", params={"task_id": "run-123"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "running"
    assert data["artifacts"]["rewritten_query"] == "改写后的查询文本"
    assert data["artifacts"]["candidates_count"] == 3


def test_ask_result_not_found(monkeypatch):
    """GET /ask/result: unknown task returns 404 JSON"""
    app, client, _, _ = _patch_store_and_app(
        monkeypatch,
        get_task_fn=lambda tid: None,
    )

    response = client.get("/ask/result", params={"task_id": "nonexistent"})
    assert response.status_code == 404
    data = response.json()
    assert data["error"] == "任务不存在"


def test_ask_result_running_pre_rewrite(monkeypatch):
    """F4: /ask/result for queued task with None rewritten_query and empty candidates"""
    pre_rewrite_task = {
        "task_id": "pre-123",
        "stage": "queued",
        "artifacts": {
            "rewritten_query": None,
            "candidates": [],
        },
        "meta": {},
    }
    app, client, _, _ = _patch_store_and_app(
        monkeypatch,
        get_task_fn=lambda tid: pre_rewrite_task if tid == "pre-123" else None,
    )

    response = client.get("/ask/result", params={"task_id": "pre-123"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "running"
    assert data["artifacts"]["rewritten_query"] is None
    assert data["artifacts"]["candidates_count"] == 0


# ========================
# F1 helper: sync pipeline execution with fully mocked stages
# ========================

def _patch_for_pipeline_exec(monkeypatch):
    """Mock all 7 pipeline stages + config loaders + task store;
    make executor.submit run synchronously. Returns (app, client, update_calls, captured)."""
    update_calls = []
    captured = {}

    def _capture_update(task_id, **fields):
        update_calls.append({"task_id": task_id, "fields": fields})

    monkeypatch.setattr("scripts.rag_task_store.update_task", _capture_update)
    monkeypatch.setattr("scripts.rag_task_store.create_task", lambda q, d=None: "pipe-tid")
    monkeypatch.setattr("scripts.rag_task_store.get_task", lambda tid: {
        "task_id": tid, "stage": "rewriting", "artifacts": {}, "meta": {}
    })

    # Mock all 7 pipeline stage functions
    monkeypatch.setattr("scripts.rag_pipeline.rewrite_query", lambda q, tid, cfg: "rewritten q")
    monkeypatch.setattr("scripts.rag_pipeline.retrieve_top5",
                        lambda q, ds, tid, pg, emb: [{"content": "x", "topic": "管线总览"}])
    monkeypatch.setattr("scripts.rag_pipeline.rerank_top1",
                        lambda cands, q, tid, cfg: {"topic": "管线总览", "content": "x", "source_excel": "test.xlsx"})
    monkeypatch.setattr("scripts.rag_pipeline.locate_spec",
                        lambda cands, tid, minio_cfg: "spec content")

    def _fake_generate_sql(q, spec, tid, cfg, **kw):
        captured["schema"] = kw.get("schema")
        return "SELECT 1"

    monkeypatch.setattr("scripts.rag_pipeline.generate_sql", _fake_generate_sql)
    monkeypatch.setattr("scripts.rag_pipeline.execute_query",
                        lambda sql, tid, pg, **kw: (["c"], [[1]]))
    monkeypatch.setattr("scripts.rag_pipeline.summarize_answer",
                        lambda q, b, cols, rows, sql, tid, cfg: "answer")

    # Mock config loaders
    monkeypatch.setattr(vector_search_server.db_utils, "llm_params",
                        lambda args: {"url": "u", "model": "m", "temperature": 0.3,
                                       "max_tokens": 2000, "timeout": 120})
    monkeypatch.setattr(vector_search_server.db_utils, "postgres_params",
                        lambda args: {"database": "d", "host": "h", "port": "p",
                                       "user": "u", "password": "pw"})
    monkeypatch.setattr(vector_search_server.db_utils, "embedding_params",
                        lambda args: {"url": "u", "model": "m"})
    monkeypatch.setattr(vector_search_server.db_utils, "rerank_params",
                        lambda args: {"url": "u", "model": "m"})

    # Intercept executor.submit to run synchronously
    def _sync_submit(self, fn, *args, **kwargs):
        fn(*args)

        class _F:
            def result(self, timeout=None):
                pass

            def done(self):
                return True

        return _F()

    monkeypatch.setattr(concurrent.futures.ThreadPoolExecutor, "submit", _sync_submit)

    args = _make_mock_args()
    app = vector_search_server.create_app(args)
    from fastapi.testclient import TestClient
    return app, TestClient(app), update_calls, captured


def test_pipeline_writes_artifacts_topic(monkeypatch):
    """F1: _execute_pipeline calls update_task(artifacts__topic=<topic from rerank_top1>)"""
    app, client, update_calls, _ = _patch_for_pipeline_exec(monkeypatch)

    response = client.post("/ask", json={"query": "test", "dataset": "ds"})
    assert response.status_code == 200
    assert response.json()["task_id"] == "pipe-tid"

    # Verify artifacts__topic was written with the mocked rerank_top1's topic
    topic_calls = [c for c in update_calls if "artifacts__topic" in c["fields"]]
    assert len(topic_calls) >= 1, f"Expected artifacts__topic in update calls, got: {update_calls}"
    assert topic_calls[0]["fields"]["artifacts__topic"] == "管线总览"


def test_pipeline_schema_uses_raw_dataset_uuid(monkeypatch):
    """查询侧不再 normalize：数字开头 uuid 直接作为 generate_sql 的 schema（不加 ds_ 前缀）。"""
    app, client, _, captured = _patch_for_pipeline_exec(monkeypatch)

    uuid = "1a2b3c4d5e6f7890"
    response = client.post("/ask", json={"query": "test", "dataset": uuid})
    assert response.status_code == 200
    assert captured["schema"] == uuid
