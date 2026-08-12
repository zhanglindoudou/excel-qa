#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""智能问数系统数据清理脚本（在 qa-backend 容器内执行）。

用法：
    python3 /app/scripts/cleanup_data.py                      # dry-run：仅展示将清理的内容
    python3 /app/scripts/cleanup_data.py --yes                # 确认后执行清理
    python3 /app/scripts/cleanup_data.py --yes --keep-redis   # 保留 Redis 任务记录
    python3 /app/scripts/cleanup_data.py --yes --keep-work    # 保留 /work 中间产物
    python3 /app/scripts/cleanup_data.py --help

清理范围：
    1. PostgreSQL  — 重建 PGDATABASE 指定库（删除所有数据集 schema 与表）
    2. MinIO       — 清空 MINIO_BUCKET 指定 bucket 的全部对象（bucket 本身保留）
    3. Redis       — 删除本项目任务记录（ingest:* / ask:* / task_index:*，仅 REDIS_URL 指定 db）
    4. WORK_DIR    — 清空 /work（uploads 与数据集中间产物）
    5. ASSETS_DIR  — 清空 /assets（渲染的知识资产）

配置全部来自容器环境变量（与 docker-compose 中 qa-backend 的 environment 一致），
不依赖任何配置文件。缺失必填变量时报错退出。
"""

import argparse
import os
import shutil
import sys


def env_required(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        print(f"✗ 缺少环境变量 {name}，无法确定清理目标，已中止（dry-run 也会中止）")
        sys.exit(1)
    return v


def parse_args():
    p = argparse.ArgumentParser(description="清理智能问数系统全部数据（默认 dry-run）")
    p.add_argument("--yes", action="store_true", help="确认执行（默认仅展示将清理的内容）")
    p.add_argument("--keep-redis", action="store_true", help="保留 Redis 任务记录")
    p.add_argument("--keep-work", action="store_true", help="保留 /work 中间产物")
    return p.parse_args()


def clean_postgres(dry_run: bool) -> str:
    """重建 PGDATABASE：terminate 连接 → DROP → CREATE。返回统计描述。"""
    import psycopg
    from psycopg.sql import Identifier

    host = env_required("PGHOST")
    port = env_required("PGPORT")
    user = env_required("PGUSER")
    password = env_required("PGPASSWORD")
    db = env_required("PGDATABASE")
    maint = env_required("PGMAINTENANCE_DB")

    # 1) 统计将删除的 schema（连目标库统计，重建才用维护库）
    with psycopg.connect(dbname=maint, host=host, port=port,
                         user=user, password=password, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,))
            db_exists = cur.fetchone() is not None
    schemas, tables = [], 0
    if db_exists:
        with psycopg.connect(dbname=db, host=host, port=port,
                             user=user, password=password, connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT schemaname, count(*)
                    FROM pg_tables
                    WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
                    GROUP BY schemaname ORDER BY schemaname
                """)
                schemas = cur.fetchall()
                tables = sum(n for _, n in schemas)
    desc = f"PostgreSQL: 库 {db}（{'存在' if db_exists else '不存在'}）"
    if schemas:
        desc += f"，将删除 {len(schemas)} 个数据集 schema / {tables} 张表: " + ", ".join(s for s, _ in schemas)
    if dry_run or not db_exists:
        return desc

    # 2) 终止连接后重建
    with psycopg.connect(dbname=maint, host=host, port=port,
                         user=user, password=password, autocommit=True,
                         connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()", (db,))
            cur.execute("DROP DATABASE IF EXISTS " + Identifier(db).as_string(conn))
            cur.execute("CREATE DATABASE " + Identifier(db).as_string(conn) + " OWNER " + Identifier(user).as_string(conn))
    return desc + " → 已重建（空库）"


def clean_minio(dry_run: bool) -> str:
    """清空 MINIO_BUCKET 的全部对象。"""
    from minio import Minio

    endpoint = env_required("MINIO_ENDPOINT")
    access_key = env_required("MINIO_ACCESS_KEY")
    secret_key = env_required("MINIO_SECRET_KEY")
    bucket = env_required("MINIO_BUCKET")

    mc = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=False)
    objs = list(mc.list_objects(bucket, recursive=True))
    desc = f"MinIO: bucket {bucket}，将删除 {len(objs)} 个对象"
    if dry_run:
        return desc
    for o in objs:
        mc.remove_object(bucket, o.object_name)
    return desc + " → 已清空（bucket 保留）"


def clean_redis(dry_run: bool) -> str:
    """删除本项目任务记录 key（ingest:* / ask:* / task_index:*）。"""
    import redis

    url = env_required("REDIS_URL")
    r = redis.Redis.from_url(url, decode_responses=True)
    prefixes = ("ingest:", "ask:", "task_index:")
    keys = [k for k in r.scan_iter("*", count=1000) if k.startswith(prefixes)]
    desc = f"Redis: {url}，将删除 {len(keys)} 条任务记录"
    if dry_run:
        return desc
    if keys:
        r.delete(*keys)
    return desc + " → 已清理"


def clean_dir(dir_path: str, dry_run: bool) -> str:
    """清空目录内容（保留目录本身）。"""
    if not os.path.isdir(dir_path):
        return f"目录 {dir_path}: 不存在，跳过"
    items = os.listdir(dir_path)
    desc = f"目录 {dir_path}: 将删除 {len(items)} 项"
    if dry_run:
        return desc
    for name in items:
        p = os.path.join(dir_path, name)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            os.remove(p)
    return desc + " → 已清空"


def main():
    args = parse_args()
    dry_run = not args.yes
    mode = "DRY-RUN（仅展示，加 --yes 执行）" if dry_run else "执行清理"
    print("=" * 64)
    print(f"智能问数系统数据清理 — {mode}")
    print("=" * 64)

    results = []
    results.append(clean_postgres(dry_run))
    results.append(clean_minio(dry_run))
    if args.keep_redis:
        results.append("Redis: 已跳过（--keep-redis）")
    else:
        results.append(clean_redis(dry_run))
    if args.keep_work:
        results.append(f"目录 {env_required('WORK_DIR')}: 已跳过（--keep-work）")
    else:
        results.append(clean_dir(env_required("WORK_DIR"), dry_run))
    results.append(clean_dir(env_required("ASSETS_DIR"), dry_run))

    print()
    for r in results:
        print(" • " + r)
    print()
    if dry_run:
        print("以上为将清理的内容。确认执行: python3 /app/scripts/cleanup_data.py --yes")
    else:
        print("清理完成。重新上传 Excel 即可开始使用。")


if __name__ == "__main__":
    main()
