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

    embed_url = getattr(args, "embed_url", None) or "http://localhost:8006"
    model = getattr(args, "model", None) or "gemma3:4b"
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
