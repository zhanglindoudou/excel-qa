# docker/backend/tests/test_llm_client.py
import os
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


def test_chat_default_max_tokens_reasonable():
    """chat() 默认 max_tokens ≥ 8000（分析类输出需要足够空间）。"""
    import inspect
    sig = inspect.signature(chat)
    default = sig.parameters["max_tokens"].default
    assert default >= 8000, \
        f"chat() 默认 max_tokens={default}，分析类输出需 ≥ 8000"


def test_chat_accepts_and_uses_timeout():
    """chat() 接受 timeout 参数并传递给 httpx.post。"""
    import inspect
    sig = inspect.signature(chat)
    assert "timeout" in sig.parameters, "chat() 缺少 timeout 参数"
    default = sig.parameters["timeout"].default
    assert default == 180, f"chat() timeout 默认值应为 180，实际 {default}"

    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake) as m:
        chat("s", "u", url="http://x", model="m", timeout=60)
    assert m.call_args.kwargs["timeout"] == 60, \
        "chat() 未将 timeout 传给 httpx.post"


def test_ask_service_chat_passes_timeout():
    """ask_service _chat() 的 timeout 参数应传递给 chat()。

    验证 _chat() 签名含 timeout 且 _chat() 调用 chat() 时
    传递了 timeout 参数（通过源码分析，避免运行时依赖 skill 模块）。
    """
    import re
    ask_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "app", "ask_service.py",
    )
    with open(ask_path, encoding="utf-8") as f:
        source = f.read()
    # 1. _chat 签名含 timeout 参数
    assert "timeout" in source.split("def _chat")[1].split("):")[0], \
        "_chat() 签名缺少 timeout 参数"
    # 2. _chat 调用 chat() 时传递了 timeout（含 timeout=timeout 或 timeout=）
    chat_call = source.split("return chat(")[1].split(")")[0] if "return chat(" in source else ""
    assert "timeout" in chat_call, \
        "_chat() 调用 chat() 时未传递 timeout 参数"


def test_ask_service_max_tokens_reasonable():
    """ask_service monkeypatch _chat 的 max_tokens 默认值 ≥ 8000。"""
    import re
    ask_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "app", "ask_service.py",
    )
    with open(ask_path, encoding="utf-8") as f:
        source = f.read()
    # 匹配 _chat 函数签名中的 max_tokens 默认值
    match = re.search(r'max_tokens\s*[=:]\s*(\d+)', source)
    assert match, "ask_service.py 中未找到 max_tokens 参数"
    val = int(match.group(1))
    assert val >= 8000, \
        f"ask_service _chat() 默认 max_tokens={val}，应 ≥ 8000"
