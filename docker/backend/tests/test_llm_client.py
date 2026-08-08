# docker/backend/tests/test_llm_client.py
import pytest
from unittest import mock
from app.llm_client import chat, LLMError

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
