# -*- coding: utf-8 -*-
"""HTTP 检索服务测试（FastAPI TestClient + mock 检索核心）"""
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
