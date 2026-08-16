# -*- coding: utf-8 -*-
"""保存 数据集→表→文件→Chunk 关联关系到 excel_qa 公共 schema 元数据表。

dataset 为数据集内部标识（uuid）：asset_* 表的 dataset_id 直接用原始 uuid
（不再 normalize——数字开头 uuid 若 normalize 会加 ds_ 前缀，与删除方不一致）；
展示名（dataset_name）由 --dataset-name 传入中文名（缺省回退为 dataset）。
"""

import argparse
import os
import sys

from scripts import common, db_utils

DDL = [
    """CREATE TABLE IF NOT EXISTS public.asset_datasets (
        dataset_id TEXT PRIMARY KEY,
        dataset_name TEXT NOT NULL,
        source_file TEXT,
        file_md5 TEXT DEFAULT '',
        is_active BOOLEAN DEFAULT TRUE,
        inactive_reason TEXT DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    # 老表幂等迁移：版本管理字段（file_md5/is_active/inactive_reason）
    """ALTER TABLE public.asset_datasets ADD COLUMN IF NOT EXISTS file_md5 TEXT DEFAULT '',
        ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE,
        ADD COLUMN IF NOT EXISTS inactive_reason TEXT DEFAULT ''""",
    """CREATE TABLE IF NOT EXISTS public.asset_tables (
        dataset_id TEXT NOT NULL,
        table_name TEXT NOT NULL,
        row_count INT NOT NULL,
        PRIMARY KEY (dataset_id, table_name)
    )""",
    """CREATE TABLE IF NOT EXISTS public.asset_files (
        dataset_id TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        object_key TEXT,
        file_type TEXT,
        PRIMARY KEY (dataset_id, rel_path)
    )""",
    """CREATE TABLE IF NOT EXISTS public.asset_chunks (
        dataset_id TEXT NOT NULL,
        topic TEXT NOT NULL,
        chunk_file TEXT NOT NULL,
        chunk_count INT NOT NULL DEFAULT 1,
        PRIMARY KEY (dataset_id, topic)
    )""",
]


def save(schema_path, stats_path, assets_index_path, objects_path, dataset, params,
         dataset_name=None, excel_path=None):
    """单事务先删后插四张元数据表，返回每表写入数。

    dataset: 数据集内部标识（uuid），直接作为 asset_* 表的 dataset_id（不 normalize）。
    dataset_name: 中文展示名，写入 asset_datasets.dataset_name（缺省回退为 dataset）。
    excel_path: 源 Excel 路径——非空时计算 md5 写入 asset_datasets.file_md5
                （上传同名文件时用于版本比较：md5 相同拒绝上传，不同则旧副本失效）。
    """
    schema = common.load_json(schema_path)
    stats = common.load_json(stats_path)
    assets_index = common.load_json(assets_index_path)
    objects = common.load_json(objects_path)
    dataset_id = dataset

    tables = []
    for t in schema["tables"]:
        name = t["表名"]
        row_count = stats.get("tables", {}).get(name, {}).get("counted", 0)
        tables.append((dataset_id, name, row_count))

    files = []
    for rel, obj in objects.get("objects", {}).items():
        ftype = "chunk" if rel.startswith("chunks/") else os.path.splitext(rel)[1].lstrip(".") or "asset"
        files.append((dataset_id, rel, obj, ftype))

    chunks = [(dataset_id, c["topic"], c.get("文件", ""), 1)
              for c in assets_index.get("chunks", [])]

    source_file = assets_index.get("来源Excel", "")
    file_md5 = ""
    if excel_path and os.path.exists(excel_path):
        import hashlib
        with open(excel_path, "rb") as f:
            file_md5 = hashlib.md5(f.read()).hexdigest()
    rows = {
        "asset_datasets": [(dataset_id, dataset_name or dataset, source_file, file_md5)],
        "asset_tables": tables,
        "asset_files": files,
        "asset_chunks": chunks,
    }
    columns = {
        "asset_datasets": ("dataset_id", "dataset_name", "source_file", "file_md5"),
        "asset_tables": ("dataset_id", "table_name", "row_count"),
        "asset_files": ("dataset_id", "rel_path", "object_key", "file_type"),
        "asset_chunks": ("dataset_id", "topic", "chunk_file", "chunk_count"),
    }

    with db_utils.connect(params) as conn, conn.cursor() as cur:
        for ddl in DDL:
            cur.execute(ddl)
        counts = {}
        for table, vals in rows.items():
            cur.execute(
                f"DELETE FROM public.{table} WHERE dataset_id = %s", (dataset_id,))
            if vals:
                cols = ",".join(columns[table])
                ph = ",".join(["%s"] * len(columns[table]))
                cur.executemany(
                    f"INSERT INTO public.{table} ({cols}) VALUES ({ph})", vals)
            counts[table] = len(vals)
        conn.commit()
    print(f"关联关系已保存: excel_qa 公共 schema  dataset_id={dataset_id}  {counts}")
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description="保存数据集→表→文件→Chunk 关联关系到 excel_qa")
    ap.add_argument("--dataset", required=True, help="数据集内部标识（uuid）")
    ap.add_argument("--dataset-name", help="数据集展示名（中文名，写入 asset_datasets；缺省用 --dataset）")
    ap.add_argument("--assets-dir", help="资产目录（默认 data/knowledge-assets/<uuid>）")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--maintenance-db")
    ap.add_argument("--host")
    ap.add_argument("--port")
    ap.add_argument("--user")
    ap.add_argument("--password")
    args = ap.parse_args(argv)
    assets_dir = args.assets_dir or os.path.join("data", "knowledge-assets", args.dataset)
    try:
        save(
            os.path.join(assets_dir, "database_schema.json"),
            os.path.join(assets_dir, "load-stats.json"),
            os.path.join(assets_dir, "assets-index.json"),
            os.path.join(assets_dir, "minio-objects.json"),
            args.dataset, db_utils.postgres_params(args),
            dataset_name=args.dataset_name)
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
