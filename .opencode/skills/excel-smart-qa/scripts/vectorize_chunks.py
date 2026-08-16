# -*- coding: utf-8 -*-
"""Chunk 向量化导入 pgvector（D1/D2/D3）。

读取 data/knowledge-assets/<数据集>/chunks/<topic>/chunk.json，
调用 OpenAI 兼容 embedding 服务，写入 excel_qa 库 public.asset_chunk_vectors 表。
每次按 dataset_id 先删后插（单事务，幂等）。
"""

import argparse
import json
import os
import sys
import urllib.request

from scripts import common, db_utils

TABLE_NAME = "public.asset_chunk_vectors"

CREATE_VECTOR_DDL = """CREATE EXTENSION IF NOT EXISTS vector"""


def _build_create_table_sql(dim):
    """生成 CREATE TABLE IF NOT EXISTS 语句（维度参数化）。"""
    return f"""CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
        id BIGSERIAL PRIMARY KEY,
        dataset_id TEXT NOT NULL,
        topic TEXT NOT NULL,
        chunk_id TEXT NOT NULL,
        content TEXT,
        embedding vector({dim}),
        tables JSONB DEFAULT '[]'::jsonb,
        files JSONB DEFAULT '[]'::jsonb,
        source_excel TEXT DEFAULT '',
        answer_sql TEXT,
        raw JSONB,
        is_active BOOLEAN DEFAULT TRUE,
        UNIQUE (dataset_id, topic, chunk_id)
    )"""


# embedding 输入截断上限：llama.cpp llama-server 的 physical batch size=256
# tokens，超长输入（长 chunk 内容）会触发 500（"input N tokens is too large"）；
# 中文约 2 字符/token，500 字符 ≈ 250 tokens 留余量。截断尾部对检索语义影响小。
MAX_EMBED_CHARS = 300


def call_embedding(text, embed_url, model):
    """调用 OpenAI 兼容 embedding 服务，返回向量列表。
    输入超长时截断（见 MAX_EMBED_CHARS）。

    Raises:
        RuntimeError: 服务不可用或返回异常时。
    """
    if len(text) > MAX_EMBED_CHARS:
        text = text[:MAX_EMBED_CHARS]
    url = embed_url.rstrip("/") + "/v1/embeddings"
    body = json.dumps({"model": model, "input": text}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"embedding 服务不可用 ({url}): {exc}") from exc
    except Exception as exc:
        raise RuntimeError(f"embedding 服务返回异常 ({url}): {exc}") from exc

    if "data" not in data or not data["data"]:
        raise RuntimeError(f"embedding 服务返回缺少 data 字段: {json.dumps(data)[:200]}")
    emb = data["data"][0].get("embedding")
    if emb is None:
        raise RuntimeError(f"embedding 服务返回缺少 embedding: {json.dumps(data)[:200]}")
    return emb


def load_snapshot_data(assets_dir):
    """从资产目录读取快照数据（tables/files/source_excel），任一缺失时返回空值。

    Returns:
        (tables: list[str], files: list[str], source_excel: str)
    """
    tables = []
    try:
        schema = common.load_json(os.path.join(assets_dir, "database_schema.json"))
        for t in schema.get("tables", []):
            name = t.get("表名")
            if name:
                tables.append(name)
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    files = []
    try:
        objects = common.load_json(os.path.join(assets_dir, "minio-objects.json"))
        files = list(objects.get("objects", {}).keys())
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    source_excel = ""
    try:
        assets_index = common.load_json(os.path.join(assets_dir, "assets-index.json"))
        source_excel = assets_index.get("来源Excel", "")
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    return tables, files, source_excel


def collect_chunks(assets_dir):
    """遍历 chunks/<topic>/chunk.json，返回 [(topic, chunk_id, content, raw), ...]。

    chunk_id 使用 topic 自身（唯一约束 (dataset_id, topic, chunk_id) 下一致即可）；
    raw 为 chunk.json 的原文 JSON 字符串（逐字读取，不重新序列化，保证原文一致）。
    """
    chunks_dir = os.path.join(assets_dir, "chunks")
    if not os.path.isdir(chunks_dir):
        raise RuntimeError(f"chunks 目录不存在: {chunks_dir}")

    result = []
    for topic in sorted(os.listdir(chunks_dir)):
        topic_dir = os.path.join(chunks_dir, topic)
        if not os.path.isdir(topic_dir):
            continue
        chunk_path = os.path.join(topic_dir, "chunk.json")
        if not os.path.isfile(chunk_path):
            continue
        try:
            data = common.load_json(chunk_path)
        except Exception as exc:
            print(f"警告: 跳过无法解析的 chunk 文件 {chunk_path}: {exc}", file=sys.stderr)
            continue
        # chunk.json 包含 topic / 标题 / 内容 / 可回答问题 等字段
        chunk_content = data.get("内容", "")
        if not chunk_content:
            chunk_content = data.get("content", "")
        # 拼接「可回答问题」（用户 query 的天然形态），提升检索命中率；
        # 非数组/空数组/缺失时静默跳过，保持原有行为
        answerable = data.get("可回答问题", [])
        if isinstance(answerable, list) and answerable:
            questions = [str(q).strip() for q in answerable if str(q).strip()]
            if questions:
                chunk_content = chunk_content + "。可回答的问题：" + "；".join(questions[:3])
        chunk_id = topic  # 以 topic 为 chunk_id
        # raw 直接用 chunk.json 原文（含 topic/标题/内容/可回答问题），
        # 不通过 data 重新序列化，保证与文件逐字一致
        with open(chunk_path, encoding="utf-8") as f:
            raw = f.read()
        result.append((topic, chunk_id, chunk_content, raw))
    return result


def vectorize(dataset, args):
    """主流程：收集 chunks → 向量化 → 建表 → 写入。

    Returns:
        int: 写入行数。
    """
    assets_dir = getattr(args, "assets_dir", None)
    if not assets_dir:
        # 与 render_assets/materialize 基准一致：仓库根下 data/knowledge-assets/<uuid>
        _skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(_skill_root)))
        assets_dir = os.path.join(repo_root, "data", "knowledge-assets", dataset)
    if not os.path.isdir(assets_dir):
        raise RuntimeError(f"资产目录不存在: {assets_dir}")

    ep = db_utils.embedding_params(args)
    embed_url, model, dim = ep["url"], ep["model"], ep["dim"]

    chunks = collect_chunks(assets_dir)
    if not chunks:
        raise RuntimeError(f"未找到任何 chunk 文件: {assets_dir}/chunks/")

    # dataset_id 直接用原始 uuid（不再 normalize——数字开头 uuid 若 normalize
    # 会加 ds_ 前缀，与 PG schema/MinIO 前缀/删除方不一致，级联删除会删不到）。
    # 在收集与写入前统一取值，确保 DELETE/INSERT 使用同一值（幂等）。
    params = db_utils.postgres_params(args)
    dataset_id_norm = dataset

    # 读取快照数据
    snapshot_tables, snapshot_files, snapshot_excel = load_snapshot_data(assets_dir)

    # 向量化每个 chunk
    rows = []
    for topic, chunk_id, content, raw in chunks:
        text = topic + " " + content
        try:
            embedding = call_embedding(text, embed_url, model)
        except RuntimeError:
            raise  # 服务不可用，直接退出
        rows.append((dataset_id_norm, topic, chunk_id, content, embedding,
                     json.dumps(snapshot_tables, ensure_ascii=False),
                     json.dumps(snapshot_files, ensure_ascii=False),
                     snapshot_excel, None, raw))  # answer_sql 恒为 NULL（Excel chunk）

    # 建表 + 写入
    with db_utils.connect(params) as conn, conn.cursor() as cur:
        # 启用 pgvector 扩展
        try:
            cur.execute(CREATE_VECTOR_DDL)
        except Exception as exc:
            raise RuntimeError(
                f"无法启用 pgvector 扩展（请确认 excel_qa 库已安装 vector 扩展）: {exc}"
            ) from exc

        # 建表（IF NOT EXISTS 幂等）
        try:
            cur.execute(_build_create_table_sql(dim))
        except Exception as exc:
            raise RuntimeError(f"建表失败: {exc}") from exc

        # 老表幂等迁移：补 answer_sql/raw/is_active 列（ADD COLUMN IF NOT EXISTS；
        # is_active 默认 TRUE——存量数据保持有效，仅新上传同名文件后旧副本被标记无效）
        cur.execute(
            f"ALTER TABLE {TABLE_NAME} ADD COLUMN IF NOT EXISTS answer_sql TEXT, "
            f"ADD COLUMN IF NOT EXISTS raw JSONB, "
            f"ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE"
        )

        # 先删后插（单事务）：只删 Excel chunk 行，保留 answer_sql 非空的人工行
        cur.execute(
            f"DELETE FROM {TABLE_NAME} WHERE dataset_id = %s"
            f" AND (answer_sql IS NULL OR answer_sql = '')",
            (dataset_id_norm,))
        insert_sql = f"""INSERT INTO {TABLE_NAME}
            (dataset_id, topic, chunk_id, content, embedding, tables, files,
             source_excel, answer_sql, raw)
            VALUES (%s, %s, %s, %s, %s::vector, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb)"""
        cur.executemany(insert_sql, rows)

        # 同名失效：相同 source_file 的旧数据集 chunk 标记无效（最新上传生效，
        # 检索只命中有效数据——见 vector_search_core/keyword_retrieve 的 is_active 过滤）
        if snapshot_excel:
            cur.execute(
                f"UPDATE {TABLE_NAME} SET is_active = FALSE "
                f"WHERE dataset_id IN ("
                f"  SELECT dataset_id FROM public.asset_datasets "
                f"  WHERE source_file = %s AND dataset_id <> %s)"
                f"  AND is_active = TRUE",
                (snapshot_excel, dataset_id_norm))
            # 同步 asset_datasets 状态（前端展示失效标记与原因）：
            # 旧数据集 is_active=FALSE + 失效原因（含新版本数据集名/id）
            new_name = ""
            try:
                cur.execute(
                    "SELECT dataset_name FROM public.asset_datasets "
                    "WHERE dataset_id = %s", (dataset_id_norm,))
                row = cur.fetchone()
                new_name = row[0] if row else ""
            except Exception:
                new_name = ""
            reason = (f"同名文件新版本已上传（数据集「{new_name or dataset_id_norm[:8]}」"
                      f"{dataset_id_norm[:8]}）")
            cur.execute(
                "UPDATE public.asset_datasets SET is_active = FALSE, "
                "inactive_reason = %s "
                "WHERE source_file = %s AND dataset_id <> %s AND is_active = TRUE",
                (reason, snapshot_excel, dataset_id_norm))
        conn.commit()

    print(f"向量化完成: dataset={dataset}  chunks={len(rows)}  维度={len(rows[0][4]) if rows else 'N/A'}")
    return len(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Chunk 向量化导入 pgvector")
    ap.add_argument("--dataset", required=True, help="数据集内部标识（uuid，子目录名）")
    ap.add_argument("--assets-dir", help="资产目录（默认 data/knowledge-assets/<uuid>）")
    ap.add_argument("--dim", type=int, default=768, help="向量维度（默认 768）")
    ap.add_argument("--embed-url", default="http://localhost:8006", help="embedding 服务地址")
    ap.add_argument("--model", default="gemma3:4b", help="embedding 模型名")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--maintenance-db")
    ap.add_argument("--host")
    ap.add_argument("--port")
    ap.add_argument("--user")
    ap.add_argument("--password")
    args = ap.parse_args(argv)

    try:
        vectorize(args.dataset, args)
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
