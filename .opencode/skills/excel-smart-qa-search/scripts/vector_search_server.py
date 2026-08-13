# -*- coding: utf-8 -*-
"""HTTP 向量检索服务（D5）：FastAPI + uvicorn，复用 vector_search_core.search()。

接口:
    GET /search?q=...&k=5&threshold=0.6&dataset=...
    返回: {"query": "...", "results": [...]}
"""

import argparse
import sys

from scripts import db_utils
from scripts.vector_search_core import search


def create_app(args=None):
    """创建 FastAPI 应用，绑定参数。"""
    from fastapi import FastAPI, Query
    from fastapi.responses import JSONResponse

    app = FastAPI(title="Excel Smart QA - Vector Search", version="1.0.0")

    ep = db_utils.embedding_params(args)
    embed_url, model = ep["url"], ep["model"]
    pg_params = db_utils.postgres_params(args or {})

    @app.get("/search")
    async def search_endpoint(
        q: str = Query(..., description="查询文本"),
        k: int = Query(5, ge=1, le=100, description="返回最大结果数"),
        threshold: float = Query(0.6, ge=0.0, le=1.0, description="相似度阈值"),
        dataset: str = Query(None, description="限定数据集（可选）"),
    ):
        try:
            results = search(
                query=q,
                dataset=dataset,
                top_k=k,
                threshold=threshold,
                params=pg_params,
                embed_url=embed_url,
                model=model,
            )
        except RuntimeError as exc:
            return JSONResponse(
                status_code=500,
                content={"error": str(exc)},
            )
        return {"query": q, "results": results}

    import concurrent.futures
    import threading
    import time
    from scripts.rag_task_store import create_task as store_create_task
    from scripts.rag_task_store import get_task as store_get_task
    from scripts.rag_task_store import cleanup_expired

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)

    def _execute_pipeline(task_id, query, dataset, args):
        """后台执行完整 RAG 流水线（Design Doc §5.4）。"""
        from scripts.rag_pipeline import (
            rewrite_query,
            retrieve_top5,
            rerank_top1,
            locate_spec,
            generate_sql,
            execute_query,
            summarize_answer,
        )
        from scripts.rag_task_store import update_task, get_task as _get

        try:
            llm_cfg = db_utils.llm_params(args)
            pg_params = db_utils.postgres_params(args)
            embed_cfg = db_utils.embedding_params(args)
            rerank_cfg = db_utils.rerank_params(args)

            rewritten = rewrite_query(query, task_id, llm_cfg)
            candidates = retrieve_top5(rewritten, dataset, task_id, pg_params, embed_cfg)
            best = rerank_top1(candidates, rewritten, task_id, rerank_cfg)
            update_task(task_id, artifacts__topic=best.get("topic"))
            spec_content = locate_spec(candidates, task_id, db_utils.minio_params(args))
            all_tables = sorted({t for c in candidates for t in (c.get("tables") or [])})
            # 查询侧不再 normalize：dataset 为 uuid 程序标识，直接作为 schema 名
            # （数字开头 uuid 若 normalize 会加 ds_ 前缀，导致 schema 对不上、检索 0 命中）
            schema = dataset if dataset else None
            sql = generate_sql(rewritten, spec_content, task_id, llm_cfg,
                               schema=schema, tables=all_tables)
            columns, rows = execute_query(sql, task_id, pg_params, tables=all_tables, schema=schema)
            answer = summarize_answer(rewritten, best, columns, rows, sql, task_id, llm_cfg)
        except Exception as exc:
            task = _get(task_id)
            if task and task["stage"] != "done":
                update_task(task_id, stage="failed", meta__error=str(exc))

    # 定期清理过期任务（每 5 分钟）
    def _cleanup_loop():
        while True:
            time.sleep(300)
            removed = cleanup_expired(max_age_seconds=1800)
            if removed:
                print(f"[cleanup] 清理了 {removed} 个过期任务", flush=True)

    _cleanup_thread = threading.Thread(target=_cleanup_loop, daemon=True)
    _cleanup_thread.start()

    from pydantic import BaseModel

    class AskRequest(BaseModel):
        query: str
        dataset: str | None = None

    @app.post("/ask")
    async def ask_endpoint(req: AskRequest):
        """提交问答任务（Design Doc §5.4 POST /ask）。"""
        task_id = store_create_task(req.query, req.dataset)
        executor.submit(_execute_pipeline, task_id, req.query, req.dataset, args)
        return {"task_id": task_id}

    @app.get("/ask/result")
    async def ask_result_endpoint(task_id: str):
        """查询任务状态与结果（Design Doc §5.4 GET /ask/result）。"""
        task = store_get_task(task_id)
        if not task:
            return JSONResponse(status_code=404, content={"error": "任务不存在"})
        stage = task["stage"]
        status = "running"
        if stage == "done":
            status = "done"
        elif stage == "failed":
            status = "failed"
        response = {
            "task_id": task_id,
            "stage": stage,
            "status": status,
        }
        if status == "done":
            response["artifacts"] = {
                "answer": task["artifacts"]["answer"],
                "sql": task["artifacts"]["sql"],
                "columns": task["artifacts"]["columns"],
                "rows": task["artifacts"]["rows"],
                "topic": task["artifacts"]["topic"],
                "source_excel": task["artifacts"]["source_excel"],
            }
        elif status == "failed":
            response["error"] = task["meta"].get("error", "未知错误")
        else:
            # running：返回已完成阶段的中间产物
            response["artifacts"] = {
                "rewritten_query": task["artifacts"]["rewritten_query"],
                "candidates_count": len(task["artifacts"]["candidates"]),
            }
        return response

    return app


def main(argv=None):
    ap = argparse.ArgumentParser(description="向量检索 HTTP 服务")
    ap.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0）")
    ap.add_argument("--port", type=int, default=8010, help="监听端口（默认 8010）")
    ap.add_argument("--embed-url", default="http://localhost:8006", help="embedding 服务地址")
    ap.add_argument("--model", default="gemma3:4b", help="embedding 模型名")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--user")
    ap.add_argument("--password")
    ap.add_argument("--pg-host", help="PG 主机")
    ap.add_argument("--pg-port", help="PG 端口")
    args = ap.parse_args(argv)

    # 将 pg 连接参数整理进 args 对象；PG host 独立于 HTTP 监听地址，
    # 未显式指定时留空交由 db_utils.postgres_params 回退环境变量/localhost
    pg_args = argparse.Namespace(
        database=getattr(args, "database", None),
        host=getattr(args, "pg_host", None),
        port=getattr(args, "pg_port", None),
        user=getattr(args, "user", None),
        password=getattr(args, "password", None),
    )

    import uvicorn

    app = create_app(pg_args)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    sys.exit(main())
