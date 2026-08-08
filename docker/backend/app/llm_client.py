# docker/backend/app/llm_client.py
import httpx
from app.config import settings


class LLMError(RuntimeError):
    pass


def chat(system: str, user: str, *, url: str | None = None,
         model: str | None = None, temperature: float | None = None,
         max_tokens: int = 2000) -> str:
    """调用 OpenAI 兼容 chat completions，返回去空白后的 assistant 文本。"""
    base = (url or settings.llm_url).rstrip("/") + "/v1/chat/completions"
    body = {
        "model": model or settings.llm_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": settings.llm_temperature if temperature is None else temperature,
        "max_tokens": max_tokens,
    }
    try:
        resp = httpx.post(base, json=body, timeout=120)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        raise LLMError(f"LLM 调用失败: {exc}") from exc
