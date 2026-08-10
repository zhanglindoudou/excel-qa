# docker/backend/app/routers/datasets.py
import os
import sys

from fastapi import APIRouter, HTTPException, Query

from app.config import settings
from app.logging_config import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/datasets")

# inject skill search path for db_utils
sys.path.insert(0, settings.skill_search)


@router.get("")
def list_datasets():
    """扫描 assets_dir 下的数据集目录（含 database-spec.md 判定）。"""
    out = []
    if os.path.isdir(settings.assets_dir):
        for name in sorted(os.listdir(settings.assets_dir)):
            if os.path.isfile(os.path.join(settings.assets_dir, name, "database-spec.md")):
                out.append(name)
    return out


@router.get("/{dataset}/tables")
def list_tables(dataset: str):
    """列出某个数据集下的所有表名（从 PostgreSQL schema 查询）。"""
    try:
        from scripts.db_utils import normalize_dataset_id, postgres_params, connect
    except ImportError:
        raise HTTPException(500, "db_utils 模块不可用")

    schema = normalize_dataset_id(dataset)
    pg = postgres_params({})
    try:
        conn = connect(pg)
        cur = conn.cursor()
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = %s AND table_type = 'BASE TABLE' "
            "ORDER BY table_name",
            (schema,),
        )
        tables = [row[0] for row in cur.fetchall()]
        cur.close()
        conn.close()
    except Exception as e:
        logger.warning("查询数据集 %s (schema=%s) 的表列表失败: %s", dataset, schema, e)
        return {"dataset": dataset, "schema": schema, "tables": [], "error": str(e)}

    return {"dataset": dataset, "schema": schema, "tables": tables}


@router.get("/{dataset}/tables/{table}/rows")
def get_table_rows(
    dataset: str,
    table: str,
    limit: int = Query(default=500, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
):
    """获取某个数据集的某张表的全部数据行。"""
    try:
        from scripts.db_utils import normalize_dataset_id, postgres_params, connect
    except ImportError:
        raise HTTPException(500, "db_utils 模块不可用")

    schema = normalize_dataset_id(dataset)
    pg = postgres_params({})
    try:
        conn = connect(pg)
        cur = conn.cursor()

        # 先查列名
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s "
            "ORDER BY ordinal_position",
            (schema, table),
        )
        columns = [row[0] for row in cur.fetchall()]
        if not columns:
            cur.close()
            conn.close()
            return {"dataset": dataset, "schema": schema, "table": table,
                    "columns": [], "rows": [], "total": 0}

        # 安全构建查询（schema + table 来自 normalize_dataset_id 清洗，column 来自 information_schema）
        quoted_schema = f'"{schema}"'
        quoted_table = f'"{table}"'
        quoted_cols = ", ".join(f'"{c}"' for c in columns)

        # 查总数
        cur.execute(f"SELECT COUNT(*) FROM {quoted_schema}.{quoted_table}")
        total = cur.fetchone()[0]

        # 查数据
        cur.execute(
            f"SELECT {quoted_cols} FROM {quoted_schema}.{quoted_table} "
            f"ORDER BY ctid LIMIT %s OFFSET %s",
            (limit, offset),
        )
        rows = [list(row) for row in cur.fetchall()]
        cur.close()
        conn.close()
    except Exception as e:
        logger.warning("查询数据集 %s 表 %s 失败: %s", dataset, table, e)
        return {"dataset": dataset, "schema": schema, "table": table,
                "columns": [], "rows": [], "total": 0, "error": str(e)}

    return {
        "dataset": dataset,
        "schema": schema,
        "table": table,
        "columns": columns,
        "rows": rows,
        "total": total,
    }
