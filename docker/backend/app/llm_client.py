# docker/backend/app/llm_client.py
import httpx
from app.config import settings


class LLMError(RuntimeError):
    pass


def chat(system: str, user: str, *, url: str | None = None,
         model: str | None = None, api_key: str | None = None,
         temperature: float | None = None,
         max_tokens: int = 16000) -> str:
    """调用 OpenAI 兼容 chat completions，返回去空白后的 assistant 文本。

    支持带认证的公网 API（如 DeepSeek）：api_key 非空时加
    Authorization: Bearer 头；url 默认 settings.llm_url（DeepSeek 兼容
    base_url，自动补 /v1/chat/completions；DeepSeek 官方 base 为
    https://api.deepseek.com）。
    """
    base = (url or settings.llm_url).rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    body = {
        "model": model or settings.llm_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": settings.llm_temperature if temperature is None else temperature,
        "max_tokens": max_tokens,
    }
    headers = {}
    key = api_key or settings.llm_api_key
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        resp = httpx.post(base + "/chat/completions", json=body,
                          headers=headers, timeout=180)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        raise LLMError(f"LLM 调用失败: {exc}") from exc
