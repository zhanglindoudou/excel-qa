# -*- coding: utf-8 -*-
"""共享检索核心（D4/D6）：CLI 与 HTTP 共用同一检索逻辑。

查询流程：embedding → pgvector 余弦距离检索 → 阈值过滤 → 回溯组装。
回溯采用快照优先策略（D6）：行内快照列非空直接使用，为空时回退 JOIN asset_* 元数据表。
"""

import psycopg

from scripts.db_utils import call_embedding


def _resolve_trace(cur, row, dataset_id):
    """快照优先回溯：非空时直接用行内快照，否则 JOIN asset_* 表。

    Args:
        cur: psycopg cursor
        row: 从 asset_chunk_vectors 查询返回的行
        dataset_id: 数据集标识

    Returns:
        (tables: list, files: list, source_excel: str, trace_available: bool)
    """
    tables_val = row[4]  # tables JSONB column
    files_val = row[5]   # files JSONB column
    source_val = row[6]  # source_excel column

    tables = tables_val if isinstance(tables_val, list) else []
    files = files_val if isinstance(files_val, list) else []
    source_excel = source_val if isinstance(source_val, str) else ""

    # 快照非空，直接使用
    if tables or files or source_excel:
        return tables, files, source_excel, True

    # 快照为空，回退 JOIN asset_* 元数据表
    trace_available = True
    try:
        # 回溯表名
        cur.execute(
            "SELECT table_name FROM public.asset_tables WHERE dataset_id = %s ORDER BY table_name",
            (dataset_id,))
        tables = [r[0] for r in cur.fetchall()]

        # 回溯文件路径
        cur.execute(
            "SELECT object_key FROM public.asset_files WHERE dataset_id = %s ORDER BY rel_path",
            (dataset_id,))
        files = [r[0] for r in cur.fetchall()]
    except Exception:
        trace_available = False

    # asset_datasets 回溯 source_excel
    if not source_excel:
        try:
            cur.execute(
                "SELECT source_file FROM public.asset_datasets WHERE dataset_id = %s",
                (dataset_id,))
            r = cur.fetchone()
            if r and r[0]:
                source_excel = r[0]
        except Exception:
            trace_available = False

    if not trace_available and not tables and not files and not source_excel:
        trace_available = False

    return tables, files, source_excel, trace_available


def search(query, dataset=None, top_k=5, threshold=0.6,
           params=None, embed_url=None, model=None):
    """执行向量检索并返回命中结果列表。

    Args:
        query: 查询文本（中文或英文）
        dataset: 可选，限定检索特定数据集
        top_k: 返回最大结果数（默认 5）
        threshold: 相似度阈值（默认 0.6），低于此值不返回
        params: PostgreSQL 连接参数 dict
        embed_url: embedding 服务地址
        model: embedding 模型名

    Returns:
        list[dict]: 结果列表，每项包含 dataset_id, topic, chunk_id, content,
                    similarity, tables, files, source_excel, trace_available
    """
    embed_url = embed_url or "http://localhost:8006"
    model = model or "gemma3:4b"
    params = params or {}
    # 查询侧不再 normalize：dataset 为 uuid 程序标识，直接与 asset_chunk_vectors.dataset_id 匹配
    # （数字开头 uuid 若 normalize 会加 ds_ 前缀，导致 WHERE 过滤 0 命中）

    # 查询向量化
    embedding = call_embedding(query, embed_url, model)

    host = params.get("host", "localhost")
    port = params.get("port", "5432")
    user = params.get("user", "postgres")
    password = params.get("password", "")
    database = params.get("database", "excel_qa")

    results = []
    try:
        with psycopg.connect(
            dbname=database, host=host, port=port,
            user=user, password=password, autocommit=True,
        ) as conn:
            with conn.cursor() as cur:
                sql = """
                    SELECT dataset_id, topic, chunk_id, content,
                           tables, files, source_excel,
                           1 - (embedding <=> %s::vector) AS similarity,
                           answer_sql, raw
                    FROM public.asset_chunk_vectors
                    WHERE dataset_id = COALESCE(%s, dataset_id)
                      AND is_active = TRUE
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                """
                cur.execute(sql, (embedding, dataset, embedding, top_k))
                rows = cur.fetchall()

                for row in rows:
                    similarity = row[7]
                    if similarity is None or similarity < threshold:
                        continue

                    dataset_id = row[0]
                    tables, files, source_excel, trace_available = _resolve_trace(cur, row, dataset_id)

                    results.append({
                        "dataset_id": dataset_id,
                        "topic": row[1],
                        "chunk_id": row[2],
                        "content": row[3],
                        "similarity": round(float(similarity), 4),
                        "tables": tables,
                        "files": files,
                        "source_excel": source_excel,
                        "answer_sql": row[8],
                        "raw": row[9],
                        "trace_available": trace_available,
                    })
    except psycopg.Error as exc:
        raise RuntimeError(f"数据库查询失败: {exc}") from exc

    return results
