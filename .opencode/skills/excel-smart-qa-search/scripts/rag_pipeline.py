# -*- coding: utf-8 -*-
"""RAG 问答 6 阶段纯业务流水线（Design Doc §3 数据流 + §6 降级矩阵）。

无 HTTP/argparse 依赖；所有外部调用通过 db_utils/rerank_client 完成。
每个阶段函数接受 task_id 参数，通过 rag_task_store.update_task 更新状态。
"""

import json
import re

import psycopg

from scripts import db_utils
from scripts.rag_task_store import update_task

REWRITE_SYSTEM_PROMPT = (
    "你是一个数据分析查询改写助手。将用户的自然语言问题改写为更适合数据库检索与SQL生成的查询文本，"
    "保留核心业务语义（如地区、指标、时间范围），去除无关语气词。"
    "只输出改写后的查询文本，不要任何解释。"
)


def rewrite_query(query, task_id, llm_cfg):
    """阶段 1：LLM 改写查询文本（Design Doc §6 降级：失败回退原始 query）。

    Args:
        query: 原始用户问题
        task_id: 任务 ID
        llm_cfg: llm_params() 返回的配置 dict

    Returns:
        str: 改写后的查询文本（或降级时的原始 query）
    """
    update_task(task_id, stage="rewriting")
    try:
        rewritten = db_utils.call_chat(
            messages=[
                {"role": "system", "content": REWRITE_SYSTEM_PROMPT},
                {"role": "user", "content": query},
            ],
            url=llm_cfg["url"],
            model=llm_cfg["model"],
            temperature=llm_cfg["temperature"],
            max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        )
        rewritten = rewritten.strip()
        if not rewritten:
            raise RuntimeError("LLM 改写返回空内容")
        update_task(task_id, artifacts__rewritten_query=rewritten, meta__rewrite_ok=True)
        return rewritten
    except Exception as exc:
        update_task(task_id, artifacts__rewritten_query=query, meta__rewrite_ok=False,
                     meta__error=f"改写失败（使用原始查询）: {exc}")
        return query


def retrieve_top5(query, dataset, task_id, pg_params, embed_cfg):
    """阶段 2：向量检索 top-5（复用 vector_search_core.search）。

    Args:
        query: 改写后的查询文本
        dataset: 数据集标识（可选）
        task_id: 任务 ID
        pg_params: postgres_params() 返回的配置 dict
        embed_cfg: embedding_params() 返回的配置 dict

    Returns:
        list[dict]: top-5 候选结果列表（已写入 task artifacts）

    Raises:
        RuntimeError: 0 命中时
    """
    import sys
    import os
    _skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _skill_root not in sys.path:
        sys.path.insert(0, _skill_root)

    from scripts.vector_search_core import search

    update_task(task_id, stage="retrieving")
    candidates = search(
        query=query,
        dataset=dataset,
        top_k=5,
        threshold=0.6,
        params=pg_params,
        embed_url=embed_cfg["url"],
        model=embed_cfg["model"],
    )
    if not candidates:
        update_task(task_id, stage="failed", meta__error="无可匹配的检索结果")
        raise RuntimeError("无相关命中：向量检索 top-5 结果为空")
    update_task(task_id, artifacts__candidates=candidates)
    return candidates
