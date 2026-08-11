# docker/backend/app/llm_client.py
import re

import httpx

from app.config import settings
from app.logging_config import get_logger

logger = get_logger(__name__)


class LLMError(RuntimeError):
    pass


def _strip_markdown_fence(text: str) -> str:
    """移除 LLM 输出中可能包裹的 markdown 代码围栏（```json ... ```）。"""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            return "\n".join(lines[1:-1]).strip()
    # 仅有开始围栏无结尾围栏的情况（截断等）
    m = re.match(r"^```[^\n]*\n", text)
    if m:
        text = text[m.end():]
    if text.endswith("```"):
        text = text[:-3].strip()
    return text


def chat(system: str, user: str, *, url: str | None = None,
         model: str | None = None, api_key: str | None = None,
         temperature: float | None = None,
         max_tokens: int = 16000,
         json_mode: bool = False,
         no_think: bool | None = None,
         timeout: int = 180) -> str:
    """调用 OpenAI 兼容 chat completions，返回去空白后的 assistant 文本。

    支持带认证的公网 API（如 DeepSeek）：api_key 非空时加
    Authorization: Bearer 头；url 默认 settings.llm_url（DeepSeek 兼容
    base_url，自动补 /v1/chat/completions；DeepSeek 官方 base 为
    https://api.deepseek.com）。

    json_mode=True 时开启 response_format: {"type": "json_object"}，
    并自动剥离返回文本中可能残留的 markdown 代码围栏。

    no_think=True 时关闭 LLM thinking 模式（DeepSeek v3/r1 等支持思考的模型），
    节省 token 和响应时间。默认从 LLM_NO_THINK 环境变量读取。
    """
    base = (url or settings.llm_url).rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    body: dict = {
        "model": model or settings.llm_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": settings.llm_temperature if temperature is None else temperature,
        "max_tokens": max_tokens,
    }
    # 关闭 thinking 模式（默认开启，省 token）
    _no_think = settings.llm_no_think if no_think is None else no_think
    if _no_think:
        body["thinking"] = {"type": "disabled"}

    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {}
    key = api_key or settings.llm_api_key
    if key:
        headers["Authorization"] = f"Bearer {key}"
    import time as _time
    t0 = _time.time()
    logger.debug("LLM 调用 model=%s json_mode=%s no_think=%s 输入%sb",
                 model or settings.llm_model, json_mode, _no_think, len(user))
    # 瞬时网络/DNS 故障重试：最多 3 次，退避 2s/4s（解析失败等偶发错误自动恢复）
    max_attempts = 3
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = httpx.post(base + "/chat/completions", json=body,
                              headers=headers, timeout=timeout)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"].strip()
            if json_mode:
                content = _strip_markdown_fence(content)
            logger.debug("LLM 返回 耗时%.1fs 长度%sb", _time.time() - t0, len(content))
            return content
        except Exception as exc:
            last_exc = exc
            if attempt < max_attempts:
                logger.warning("LLM 调用第 %s/%s 次失败，%.0fs 后重试: %s",
                               attempt, max_attempts, attempt * 2, exc)
                _time.sleep(attempt * 2)
    logger.error("LLM 调用失败 耗时%.1fs url=%s: %s",
                 _time.time() - t0, base, last_exc)
    raise LLMError(f"LLM 调用失败: {last_exc}") from last_exc
