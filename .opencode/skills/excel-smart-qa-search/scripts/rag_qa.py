# -*- coding: utf-8 -*-
"""RAG 问答流水线 CLI 入口（Design Doc §4 模块划分 + §5.4 同步路径）。

用法：
    python scripts/rag_qa.py --query "哪个地区销售额最高"
    python scripts/rag_qa.py --query "管道里程" --dataset pipeline

同步执行全部 6 阶段，输出最终答案。
"""

import argparse
import json
import sys

from scripts import db_utils
from scripts.rag_pipeline import (
    rewrite_query,
    retrieve_top5,
    rerank_top1,
    locate_spec,
    generate_sql,
    execute_query,
    summarize_answer,
    filter_tables_for_schema,
)
from scripts.rag_task_store import create_task, get_task


def run_pipeline(query, dataset, args):
    """执行完整 RAG 问答流水线（同步模式）。

    Args:
        query: 用户自然语言问题
        dataset: 数据集标识（可选）
        args: argparse.Namespace 或 dict，用于获取配置参数

    Returns:
        dict: 包含 answer、stage、artifacts、meta 的结果字典
    """
    task_id = create_task(query, dataset)
    llm_cfg = db_utils.llm_params(args)
    pg_params = db_utils.postgres_params(args)
    embed_cfg = db_utils.embedding_params(args)
    rerank_cfg = db_utils.rerank_params(args)

    # 阶段 1：改写
    rewritten = rewrite_query(query, task_id, llm_cfg)

    # 阶段 2：检索
    candidates = retrieve_top5(rewritten, dataset, task_id, pg_params, embed_cfg,
                               threshold=getattr(args, "retrieve_threshold", None),
                               top_k=getattr(args, "retrieve_top_k", None))

    # 阶段 3：重排序
    best = rerank_top1(candidates, rewritten, task_id, rerank_cfg)

    # 阶段 4：定位说明书（按 schema 取对数据集的说明书，防跨数据集污染）
    # 查询侧不再 normalize：dataset 为 uuid 程序标识，直接作为 schema 名
    # （数字开头 uuid 若 normalize 会加 ds_ 前缀，导致 schema 对不上、检索 0 命中）
    schema = dataset if dataset else None
    spec_content = locate_spec(candidates, task_id, db_utils.minio_params(args), schema=schema)
    if not spec_content:
        print("[warn] 未找到 database-spec.md，继续生成 SQL", file=sys.stderr)

    # 表清单（按 schema 隔离，防跨数据集表名污染）
    all_tables = filter_tables_for_schema(candidates, schema)

    # 阶段 5：生成 SQL
    sql = generate_sql(rewritten, spec_content, task_id, llm_cfg,
                       schema=schema, tables=all_tables)

    # 阶段 6：执行查询
    columns, rows = execute_query(sql, task_id, pg_params, tables=all_tables, schema=schema)
    if not rows:
        print("[warn] 查询结果为空", file=sys.stderr)

    # 阶段 7：整理答案
    answer = summarize_answer(rewritten, best, columns, rows, sql, task_id, llm_cfg)

    task = get_task(task_id)
    return {
        "answer": answer,
        "stage": task["stage"],
        "artifacts": task["artifacts"],
        "meta": task["meta"],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="RAG 问答流水线")
    ap.add_argument("--query", required=True, help="用户自然语言问题")
    ap.add_argument("--dataset", help="限定数据集（可选）")
    ap.add_argument("--llm-url", help="LLM 服务地址")
    ap.add_argument("--llm-model", help="LLM 模型名")
    ap.add_argument("--rerank-url", help="Rerank 服务地址")
    ap.add_argument("--rerank-model", help="Rerank 模型名")
    ap.add_argument("--embed-url", help="Embedding 服务地址")
    ap.add_argument("--model", help="Embedding 模型名")
    ap.add_argument("--retrieve-threshold", type=float,
                    help="向量召回相似度阈值（embedding 服务区分度低时可调低，如 0.3）")
    ap.add_argument("--retrieve-top-k", type=int, help="向量召回条数（默认 5）")
    ap.add_argument("--database", help="PG 目标库")
    ap.add_argument("--pg-host", help="PG 主机")
    ap.add_argument("--pg-port", help="PG 端口")
    ap.add_argument("--user", help="PG 用户")
    ap.add_argument("--password", help="PG 密码")
    ap.add_argument("--temperature", type=float, help="LLM 温度")
    args = ap.parse_args(argv)

    # db_utils.postgres_params 读取 host/port，桥接 --pg-host/--pg-port
    args.host = args.pg_host
    args.port = args.pg_port

    print(f"[info] 问题: {args.query}", file=sys.stderr)
    if args.dataset:
        print(f"[info] 数据集: {args.dataset}", file=sys.stderr)

    result = run_pipeline(args.query, args.dataset, args)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result["stage"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
