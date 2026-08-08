# docker/backend/tests/test_llm_client.py
import pytest
from unittest import mock
from app.llm_client import chat, LLMError, _strip_markdown_fence

def test_chat_success():
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": " 答案 "}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake) as m:
        out = chat("你是助手", "你好", url="http://x:8080", model="m")
    assert out == "答案"
    # base_url 不以 /v1 结尾时自动补 /v1/chat/completions
    assert m.call_args.args[0] == "http://x:8080/v1/chat/completions"


def test_chat_deepseek_style_url_not_double_v1():
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake) as m:
        chat("s", "u", url="https://api.deepseek.com/v1", model="deepseek-chat")
    assert m.call_args.args[0] == "https://api.deepseek.com/v1/chat/completions"


def test_chat_sends_bearer_when_api_key():
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake) as m:
        chat("s", "u", url="http://x", model="m", api_key="sk-test")
    headers = m.call_args.kwargs["headers"]
    assert headers["Authorization"] == "Bearer sk-test"


def test_chat_error_raises():
    with mock.patch("app.llm_client.httpx.post", side_effect=Exception("boom")):
        with pytest.raises(LLMError):
            chat("s", "u", url="http://x", model="m")


def test_chat_json_mode_adds_response_format():
    """json_mode=True 时 body 包含 response_format: {"type": "json_object"}"""
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": "{}"}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake) as m:
        chat("s", "u", url="http://x", model="m", json_mode=True)
    body = m.call_args.kwargs["json"]
    assert "response_format" in body
    assert body["response_format"] == {"type": "json_object"}


def test_chat_json_mode_without_does_not_add_response_format():
    """json_mode=False（默认）时 body 不含 response_format"""
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake) as m:
        chat("s", "u", url="http://x", model="m")
    body = m.call_args.kwargs["json"]
    assert "response_format" not in body


def test_chat_json_mode_strips_fences():
    """json_mode=True 时返回文本自动剥离 ```json ... ``` 围栏"""
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": "```json\n{\"a\": 1}\n```"}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake):
        out = chat("s", "u", url="http://x", model="m", json_mode=True)
    assert out == '{"a": 1}'


def test_chat_json_mode_no_fence_no_change():
    """json_mode=True 但无围栏时返回原文本"""
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": "{\"a\": 1}"}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake):
        out = chat("s", "u", url="http://x", model="m", json_mode=True)
    assert out == '{"a": 1}'


def test_strip_fence_only_opening():
    """仅有开头围栏无结尾围栏时也能处理（截断场景）"""
    result = _strip_markdown_fence("```json\n{\"a\": 1}")
    assert result == '{"a": 1}'


def test_strip_fence_only_closing():
    """仅有结尾围栏时也能处理"""
    result = _strip_markdown_fence('{"a": 1}\n```')
    assert result == '{"a": 1}'
