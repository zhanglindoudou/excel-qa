# docker/backend/tests/test_llm_client.py
import pytest
from unittest import mock
from app.llm_client import chat, LLMError

def test_chat_success():
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": " 答案 "}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake):
        out = chat("你是助手", "你好", url="http://x:8080", model="m")
    assert out == "答案"

def test_chat_error_raises():
    with mock.patch("app.llm_client.httpx.post", side_effect=Exception("boom")):
        with pytest.raises(LLMError):
            chat("s", "u", url="http://x", model="m")
