# -*- coding: utf-8 -*-
"""db_utils 测试：llm_params、rerank_params、call_chat"""
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import db_utils


# ============================================================
# llm_params
# ============================================================

def test_llm_params_defaults():
    """无配置、无参数 → 返回内置默认值"""
    params = db_utils.llm_params({})
    assert params["url"] == "http://localhost:8000"
    assert params["model"] == "qwen3:32b"
    assert params["temperature"] == 0.3
    assert params["max_tokens"] == 2000
    assert params["timeout"] == 120


def test_llm_params_config_override(monkeypatch):
    """config.json 有 llm 段 → 以 config 值为准"""
    monkeypatch.setattr(db_utils, "load_config",
                        lambda: {"llm": {"url": "http://cfg:9000", "model": "cfg-model",
                                         "temperature": 0.5, "max_tokens": 500, "timeout": 60}})
    params = db_utils.llm_params({})
    assert params["url"] == "http://cfg:9000"
    assert params["model"] == "cfg-model"
    assert params["temperature"] == 0.5
    assert params["max_tokens"] == 500
    assert params["timeout"] == 60


def test_llm_params_env_override(monkeypatch):
    """环境变量优先于 config.json"""
    monkeypatch.setattr(db_utils, "load_config",
                        lambda: {"llm": {"url": "http://cfg:9000", "model": "cfg-model"}})
    env = {"LLM_URL": "http://env:9001", "LLM_MODEL": "env-model"}
    params = db_utils.llm_params({}, env=env)
    assert params["url"] == "http://env:9001"
    assert params["model"] == "env-model"


def test_llm_params_args_override():
    """CLI 参数（dict）最高优先级"""
    args = {"llm_url": "http://cli:9002", "llm_model": "cli-model",
            "temperature": 0.1, "max_tokens": 100, "timeout": 10}
    params = db_utils.llm_params(args)
    assert params["url"] == "http://cli:9002"
    assert params["model"] == "cli-model"
    assert params["temperature"] == 0.1
    assert params["max_tokens"] == 100
    assert params["timeout"] == 10


# ============================================================
# rerank_params
# ============================================================

def test_rerank_params_defaults():
    """无配置、无参数 → 返回内置默认值"""
    params = db_utils.rerank_params({})
    assert params["url"] == "http://localhost:8081"
    assert params["model"] == "bge-reranker-v2-m3-q8_0"
    assert params["top_k"] == 1


def test_rerank_params_config_override(monkeypatch):
    """config.json 有 rerank 段 → 以 config 值为准"""
    monkeypatch.setattr(db_utils, "load_config",
                        lambda: {"rerank": {"url": "http://cfg:9090", "model": "cfg-rerank",
                                            "top_k": 5}})
    params = db_utils.rerank_params({})
    assert params["url"] == "http://cfg:9090"
    assert params["model"] == "cfg-rerank"
    assert params["top_k"] == 5


def test_rerank_params_args_override():
    """CLI 参数（dict）最高优先级"""
    args = {"rerank_url": "http://cli:9091", "rerank_model": "cli-rerank", "rerank_top_k": 3}
    params = db_utils.rerank_params(args)
    assert params["url"] == "http://cli:9091"
    assert params["model"] == "cli-rerank"
    assert params["top_k"] == 3


# ============================================================
# call_chat
# ============================================================

FAKE_CHAT_RESPONSE = {
    "choices": [{
        "message": {"role": "assistant", "content": "答案是 42。"}
    }]
}


def _mock_urlopen(body_json, status=200):
    """构造一个 urlopen 返回的上下文管理器 mock，包含 read() 方法。"""
    body_bytes = json.dumps(body_json).encode("utf-8")
    mock_resp = mock.MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = False
    mock_resp.read.return_value = body_bytes
    mock_resp.status = status
    return lambda req, timeout=None: mock_resp


def test_call_chat_success(monkeypatch):
    """正常调用 → 返回 assistant content"""
    monkeypatch.setattr(db_utils.urllib.request, "urlopen",
                        _mock_urlopen(FAKE_CHAT_RESPONSE))

    messages = [{"role": "user", "content": "1+1=?"}]
    result = db_utils.call_chat(messages)
    assert result == "答案是 42。"


def test_call_chat_default_url(monkeypatch):
    """未指定 url → 使用默认 http://localhost:8000，拼接 /v1/chat/completions"""
    captured_url = []

    def _record_open(req, timeout=None):
        captured_url.append(req.full_url)
        return _mock_urlopen(FAKE_CHAT_RESPONSE)(req, timeout)

    monkeypatch.setattr(db_utils.urllib.request, "urlopen", _record_open)

    db_utils.call_chat([{"role": "user", "content": "hi"}])
    assert captured_url[0] == "http://localhost:8000/v1/chat/completions"


def test_call_chat_custom_url(monkeypatch):
    """指定 url → 拼接 /v1/chat/completions"""
    captured_url = []

    def _record_open(req, timeout=None):
        captured_url.append(req.full_url)
        return _mock_urlopen(FAKE_CHAT_RESPONSE)(req, timeout)

    monkeypatch.setattr(db_utils.urllib.request, "urlopen", _record_open)

    db_utils.call_chat([{"role": "user", "content": "hi"}],
                       url="http://custom:9000")
    assert captured_url[0] == "http://custom:9000/v1/chat/completions"


def test_call_chat_urlerror(monkeypatch):
    """URLError → RuntimeError"""
    import urllib.error
    monkeypatch.setattr(db_utils.urllib.request, "urlopen",
                        mock.Mock(side_effect=urllib.error.URLError("refused")))

    with pytest.raises(RuntimeError, match="LLM 服务不可用"):
        db_utils.call_chat([{"role": "user", "content": "hi"}])


def test_call_chat_no_choices(monkeypatch):
    """返回缺少 choices 字段 → RuntimeError"""
    monkeypatch.setattr(db_utils.urllib.request, "urlopen",
                        _mock_urlopen({"no_choices": True}))

    with pytest.raises(RuntimeError, match="缺少 choices 字段"):
        db_utils.call_chat([{"role": "user", "content": "hi"}])


def test_call_chat_empty_choices(monkeypatch):
    """choices 为空列表 → RuntimeError"""
    monkeypatch.setattr(db_utils.urllib.request, "urlopen",
                        _mock_urlopen({"choices": []}))

    with pytest.raises(RuntimeError, match="缺少 choices 字段"):
        db_utils.call_chat([{"role": "user", "content": "hi"}])


def test_call_chat_empty_content(monkeypatch):
    """content 为空 → RuntimeError"""
    monkeypatch.setattr(db_utils.urllib.request, "urlopen",
                        _mock_urlopen({"choices": [{"message": {"content": ""}}]}))

    with pytest.raises(RuntimeError, match="空 content"):
        db_utils.call_chat([{"role": "user", "content": "hi"}])


def test_call_chat_reasoning_fallback(monkeypatch):
    """无 content 但有 reasoning_content → 使用 reasoning_content"""
    resp = {"choices": [{"message": {"reasoning_content": "推理过程..."}}]}
    monkeypatch.setattr(db_utils.urllib.request, "urlopen", _mock_urlopen(resp))

    result = db_utils.call_chat([{"role": "user", "content": "复杂问题"}])
    assert result == "推理过程..."


def test_call_chat_model_param_sent(monkeypatch):
    """自定义 model → 请求体中携带"""
    captured_body = []

    def _record_open(req, timeout=None):
        captured_body.append(json.loads(req.data.decode("utf-8")))
        return _mock_urlopen(FAKE_CHAT_RESPONSE)(req, timeout)

    monkeypatch.setattr(db_utils.urllib.request, "urlopen", _record_open)

    db_utils.call_chat([{"role": "user", "content": "hi"}], model="custom-model")
    assert captured_body[0]["model"] == "custom-model"


def test_call_chat_temperature_max_tokens_sent(monkeypatch):
    """自定义 temperature 和 max_tokens → 请求体中携带"""
    captured_body = []

    def _record_open(req, timeout=None):
        captured_body.append(json.loads(req.data.decode("utf-8")))
        return _mock_urlopen(FAKE_CHAT_RESPONSE)(req, timeout)

    monkeypatch.setattr(db_utils.urllib.request, "urlopen", _record_open)

    db_utils.call_chat([{"role": "user", "content": "hi"}],
                       temperature=0.7, max_tokens=500)
    assert captured_body[0]["temperature"] == 0.7
    assert captured_body[0]["max_tokens"] == 500
