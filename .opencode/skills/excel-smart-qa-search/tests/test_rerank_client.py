# -*- coding: utf-8 -*-
"""rerank_client 测试：rerank() 和 RerankError"""
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import rerank_client


# ============================================================
# helpers
# ============================================================

def _mock_urlopen(body_json, status=200):
    """构造一个 urlopen 返回的上下文管理器 mock，包含 read() 方法。"""
    body_bytes = json.dumps(body_json).encode("utf-8")
    mock_resp = mock.MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False
    mock_resp.read.return_value = body_bytes
    mock_resp.status = status
    return lambda req, timeout=None: mock_resp


# 来自真实 llama-router :8081 (bge-reranker-v2-m3-q8_0) 的响应格式
FAKE_RERANK_RESPONSE = {
    "model": "bge-reranker-v2-m3-q8_0",
    "object": "list",
    "usage": {},
    "results": [
        {"index": 0, "relevance_score": -3.465855598449707},
        {"index": 1, "relevance_score": -8.510107040405273},
    ],
}


# ============================================================
# normal ranking
# ============================================================

def test_rerank_normal_sorted_descending(monkeypatch):
    """正常调用 → 返回按 score 降序排列的结果，每项含 index 和 score"""
    monkeypatch.setattr(rerank_client.urllib.request, "urlopen",
                        _mock_urlopen(FAKE_RERANK_RESPONSE))

    result = rerank_client.rerank("test query", ["doc A", "doc B"])
    assert len(result) == 2
    assert result[0]["index"] == 0   # score -3.46 > -8.51 → 在前
    assert result[1]["index"] == 1
    assert result[0]["score"] > result[1]["score"]
    # 检查所有项都有 index 和 score 字段
    for item in result:
        assert "index" in item
        assert "score" in item
        assert isinstance(item["index"], int)
        assert isinstance(item["score"], float)


# ============================================================
# field-name fallback
# ============================================================

def test_rerank_score_field_fallback(monkeypatch):
    """结果使用 score 字段（而非 relevance_score）→ 正确解析"""
    resp = {
        "results": [
            {"index": 0, "score": 0.95},
            {"index": 1, "score": 0.42},
        ]
    }
    monkeypatch.setattr(rerank_client.urllib.request, "urlopen",
                        _mock_urlopen(resp))

    result = rerank_client.rerank("q", ["a", "b"])
    assert len(result) == 2
    assert result[0]["index"] == 0
    assert result[0]["score"] == 0.95
    assert result[1]["index"] == 1
    assert result[1]["score"] == 0.42


# ============================================================
# empty results → RerankError
# ============================================================

def test_rerank_empty_results_raises(monkeypatch):
    """服务返回空 results → RerankError"""
    monkeypatch.setattr(rerank_client.urllib.request, "urlopen",
                        _mock_urlopen({"results": []}))

    with pytest.raises(rerank_client.RerankError, match="空结果"):
        rerank_client.rerank("q", ["a"])


def test_rerank_no_results_key_raises(monkeypatch):
    """服务返回无 results 也无 data 字段 → RerankError"""
    monkeypatch.setattr(rerank_client.urllib.request, "urlopen",
                        _mock_urlopen({"other": True}))

    with pytest.raises(rerank_client.RerankError, match="空结果"):
        rerank_client.rerank("q", ["a"])


def test_rerank_data_field_fallback(monkeypatch):
    """结果在 data 字段而非 results 字段 → 正确解析"""
    resp = {
        "data": [
            {"index": 0, "relevance_score": 0.88},
        ]
    }
    monkeypatch.setattr(rerank_client.urllib.request, "urlopen",
                        _mock_urlopen(resp))

    result = rerank_client.rerank("q", ["single doc"])
    assert len(result) == 1
    assert result[0]["score"] == 0.88


# ============================================================
# URLError → RerankError
# ============================================================

def test_rerank_urlerror_raises(monkeypatch):
    """URLError → RerankError"""
    import urllib.error
    monkeypatch.setattr(rerank_client.urllib.request, "urlopen",
                        mock.Mock(side_effect=urllib.error.URLError("refused")))

    with pytest.raises(rerank_client.RerankError, match="服务不可用"):
        rerank_client.rerank("q", ["a"])


# ============================================================
# generic exception → RerankError
# ============================================================

def test_rerank_generic_exception_raises(monkeypatch):
    """非 URLError 的通用异常 → RerankError"""
    monkeypatch.setattr(rerank_client.urllib.request, "urlopen",
                        mock.Mock(side_effect=ValueError("bad data")))

    with pytest.raises(rerank_client.RerankError, match="服务返回异常"):
        rerank_client.rerank("q", ["a"])


# ============================================================
# defaults
# ============================================================

def test_rerank_default_url(monkeypatch):
    """未指定 url → 使用默认 http://localhost:8081/rerank"""
    captured_url = []

    def _record_open(req, timeout=None):
        captured_url.append(req.full_url)
        return _mock_urlopen(FAKE_RERANK_RESPONSE)(req, timeout)

    monkeypatch.setattr(rerank_client.urllib.request, "urlopen", _record_open)

    rerank_client.rerank("q", ["a"])
    assert captured_url[0] == "http://localhost:8081/rerank"


def test_rerank_custom_url(monkeypatch):
    """指定 url → 拼接 /rerank"""
    captured_url = []

    def _record_open(req, timeout=None):
        captured_url.append(req.full_url)
        return _mock_urlopen(FAKE_RERANK_RESPONSE)(req, timeout)

    monkeypatch.setattr(rerank_client.urllib.request, "urlopen", _record_open)

    rerank_client.rerank("q", ["a"], url="http://custom:9090")
    assert captured_url[0] == "http://custom:9090/rerank"


# ============================================================
# request body
# ============================================================

def test_rerank_request_body(monkeypatch):
    """请求体中包含 query、documents、model"""
    captured_body = []

    def _record_open(req, timeout=None):
        captured_body.append(json.loads(req.data.decode("utf-8")))
        return _mock_urlopen(FAKE_RERANK_RESPONSE)(req, timeout)

    monkeypatch.setattr(rerank_client.urllib.request, "urlopen", _record_open)

    rerank_client.rerank("hello world", ["doc1", "doc2", "doc3"])
    assert captured_body[0]["query"] == "hello world"
    assert captured_body[0]["documents"] == ["doc1", "doc2", "doc3"]
    assert captured_body[0]["model"] == "bge-reranker-v2-m3-q8_0"


def test_rerank_custom_model_in_body(monkeypatch):
    """自定义 model → 请求体中携带"""
    captured_body = []

    def _record_open(req, timeout=None):
        captured_body.append(json.loads(req.data.decode("utf-8")))
        return _mock_urlopen(FAKE_RERANK_RESPONSE)(req, timeout)

    monkeypatch.setattr(rerank_client.urllib.request, "urlopen", _record_open)

    rerank_client.rerank("q", ["a"], model="my-custom-model")
    assert captured_body[0]["model"] == "my-custom-model"
