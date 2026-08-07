# -*- coding: utf-8 -*-
"""CLI 检索测试（mock 检索核心）"""
import io
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import vector_search


def test_cli_hit_output(monkeypatch, capsys):
    """CLI 命中：输出格式正确"""
    mock_results = [
        {
            "dataset_id": "test_ds", "topic": "总览", "chunk_id": "总览",
            "content": "管道总里程为 15000 公里", "similarity": 0.8523,
            "tables": ["管道里程明细", "区域汇总"],
            "files": ["chunks/总览/chunk.json"],
            "source_excel": "pipeline.xlsx", "trace_available": True,
        }
    ]
    monkeypatch.setattr(vector_search, "search",
                        lambda query, dataset, top_k, threshold, params, embed_url, model: mock_results)
    monkeypatch.setattr(vector_search.db_utils, "postgres_params",
                        lambda args: {"database": "excel_qa", "host": "localhost"})

    rc = vector_search.main(["--query", "管道里程"])
    captured = capsys.readouterr()

    assert rc == 0
    assert "共 1 条命中" in captured.out
    assert "dataset=test_ds" in captured.out
    assert "similarity=0.8523" in captured.out
    assert "管道里程明细" in captured.out
    assert "pipeline.xlsx" in captured.out


def test_cli_no_hit(monkeypatch, capsys):
    """CLI 无命中：输出提示"""
    monkeypatch.setattr(vector_search, "search",
                        lambda *a, **kw: [])
    monkeypatch.setattr(vector_search.db_utils, "postgres_params",
                        lambda args: {"database": "excel_qa", "host": "localhost"})

    rc = vector_search.main(["--query", "不存在的数据"])
    captured = capsys.readouterr()

    assert rc == 0
    assert "无命中" in captured.out


def test_cli_service_unavailable(monkeypatch, capsys):
    """CLI embedding 服务不可用时非零退出 + stderr 可读错误"""
    def _fail_search(*a, **kw):
        raise RuntimeError("embedding 服务不可用 (http://localhost:8006/v1/embeddings)")

    monkeypatch.setattr(vector_search, "search", _fail_search)
    monkeypatch.setattr(vector_search.db_utils, "postgres_params",
                        lambda args: {"database": "excel_qa", "host": "localhost"})

    rc = vector_search.main(["--query", "测试"])
    captured = capsys.readouterr()

    assert rc == 1
    assert "embedding 服务不可用" in captured.err


def test_cli_db_unavailable(monkeypatch, capsys):
    """CLI 数据库不可用时非零退出 + stderr 错误"""
    def _fail_search(*a, **kw):
        raise RuntimeError("数据库查询失败: connection refused")

    monkeypatch.setattr(vector_search, "search", _fail_search)
    monkeypatch.setattr(vector_search.db_utils, "postgres_params",
                        lambda args: {"database": "excel_qa", "host": "localhost"})

    rc = vector_search.main(["--query", "测试"])
    captured = capsys.readouterr()

    assert rc == 1
    assert "数据库查询失败" in captured.err


def test_cli_with_options(monkeypatch, capsys):
    """CLI 参数传递正确"""
    search_calls = []

    def _capture_search(query, dataset, top_k, threshold, params, embed_url, model):
        search_calls.append({
            "query": query, "dataset": dataset, "top_k": top_k,
            "threshold": threshold, "embed_url": embed_url, "model": model,
        })
        return []

    monkeypatch.setattr(vector_search, "search", _capture_search)
    monkeypatch.setattr(vector_search.db_utils, "postgres_params",
                        lambda args: {"database": "excel_qa", "host": "localhost"})

    vector_search.main([
        "--query", "管道里程统计",
        "--dataset", "pipeline_mileage",
        "--top-k", "10",
        "--threshold", "0.7",
        "--embed-url", "http://custom:9000",
        "--model", "custom-model",
    ])

    assert len(search_calls) == 1
    c = search_calls[0]
    assert c["query"] == "管道里程统计"
    assert c["dataset"] == "pipeline_mileage"
    assert c["top_k"] == 10
    assert c["threshold"] == 0.7
    assert c["embed_url"] == "http://custom:9000"
    assert c["model"] == "custom-model"
