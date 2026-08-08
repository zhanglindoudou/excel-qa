# -*- coding: utf-8 -*-
"""CLI 向量检索入口（D4）。

复用 vector_search_core.search()，解析命令行参数，输出命中列表。
"""

import argparse
import sys

from scripts import db_utils
from scripts.vector_search_core import search


def format_result(r):
    """格式化单个结果为一行输出。"""
    tables_str = ", ".join(r["tables"]) if r["tables"] else "(无)"
    files_str = ", ".join(r["files"][:3]) if r["files"] else "(无)"
    if len(r.get("files", [])) > 3:
        files_str += " ..."
    trace = "✓" if r["trace_available"] else "✗"
    return (
        f"dataset={r['dataset_id']}  topic={r['topic']}  "
        f"similarity={r['similarity']:.4f}  trace={trace}\n"
        f"  tables: {tables_str}\n"
        f"  files: {files_str}\n"
        f"  source: {r['source_excel'] or '(无)'}"
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description="向量检索 CLI")
    ap.add_argument("--query", required=True, help="查询文本（中文/英文）")
    ap.add_argument("--dataset", help="限定数据集（可选）")
    ap.add_argument("--top-k", type=int, default=5, help="返回最大结果数（默认 5）")
    ap.add_argument("--threshold", type=float, default=0.6, help="相似度阈值（默认 0.6）")
    ap.add_argument("--embed-url", default="http://localhost:8006", help="embedding 服务地址")
    ap.add_argument("--model", default="gemma3:4b", help="embedding 模型名")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--host")
    ap.add_argument("--port")
    ap.add_argument("--user")
    ap.add_argument("--password")
    args = ap.parse_args(argv)

    try:
        pg_params = db_utils.postgres_params(args)
        ep = db_utils.embedding_params(args)
        results = search(
            query=args.query,
            dataset=args.dataset,
            top_k=args.top_k,
            threshold=args.threshold,
            params=pg_params,
            embed_url=ep["url"],
            model=ep["model"],
        )
    except RuntimeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1

    if not results:
        print("无命中")
        return 0

    print(f"共 {len(results)} 条命中:\n")
    for i, r in enumerate(results, 1):
        if i > 1:
            print()
        print(f"[{i}] {format_result(r)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
