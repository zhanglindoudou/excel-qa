# -*- coding: utf-8 -*-
"""OpenAI 兼容 /rerank 客户端：query + documents → 按 score 降序排序结果。

失败抛 RerankError（RuntimeError 子类），调用方据此实现降级逻辑。
"""

import json
import urllib.request
import urllib.error


class RerankError(RuntimeError):
    """Rerank 服务调用失败异常。"""


def rerank(query, documents, url=None, model=None):
    """调用 rerank 服务对文档重新排序。

    Args:
        query: 查询文本
        documents: 待排序文档列表 list[str]
        url: rerank 服务地址（默认 http://localhost:8081）
        model: 模型名（默认 bge-reranker-v2-m3-q8_0）

    Returns:
        list[dict]: 按 score 降序排列的结果，每项 {"index": int, "score": float}

    Raises:
        RerankError: 服务不可用、超时或返回异常时
    """
    url = (url or "http://localhost:8081").rstrip("/") + "/rerank"
    body = json.dumps({
        "model": model or "bge-reranker-v2-m3-q8_0",
        "query": query,
        "documents": documents,
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RerankError(f"Rerank 服务不可用 ({url}): {exc}") from exc
    except Exception as exc:
        raise RerankError(f"Rerank 服务返回异常 ({url}): {exc}") from exc

    results = data.get("results") or data.get("data") or []
    if not results:
        raise RerankError(f"Rerank 服务返回空结果: {json.dumps(data)[:200]}")

    # 标准化返回格式：确保每项有 index 和 score
    scored = []
    for item in results:
        idx = item.get("index", 0)
        score = float(item.get("relevance_score", item.get("score", 0.0)))
        scored.append({"index": idx, "score": score})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored
