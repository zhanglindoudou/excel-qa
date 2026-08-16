# docker/backend/app/routers/datasets.py
import os
import re
import sys

from fastapi import APIRouter, HTTPException, Query

from app.config import settings
from app.logging_config import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/datasets")

# inject skill search path for db_utils
sys.path.insert(0, settings.skill_search)

# 数据集标识字符集校验（与 spec 接口/上传校验一致，防路径穿越）
_DATASET_ID_RE = re.compile(r"^[\w一-鿿-]+$")


def _validate_dataset_id(dataset_id: str) -> None:
    """路径穿越防护：dataset_id 只允许字母/数字/下划线/连字符/中文。"""
    if (not _DATASET_ID_RE.match(dataset_id)
            or ".." in dataset_id or "/" in dataset_id or "\\" in dataset_id):
        raise HTTPException(status_code=404, detail="数据集不存在")


def _load_mapping():
    """加载 datasets-mapping.json，返回 {中文名: {en, description_cn, description_en}}。"""
    try:
        from scripts.db_utils import load_dataset_mapping
        return load_dataset_mapping()
    except Exception:
        return {}


@router.get("")
def list_datasets():
    """查 PG asset_datasets 表，返回 [{dataset_id, name, name_en, source_file}]。

    dataset_id 为程序标识(uuid)，name 为中文展示名，source_file 为源文件名。
    name_en 从 datasets-mapping.json 按中文名查（无映射为空串）。
    """
    try:
        from scripts.db_utils import postgres_params, connect
    except ImportError:
        raise HTTPException(500, "db_utils 模块不可用")
    pg = postgres_params({})
    try:
        conn = connect(pg)
        cur = conn.cursor()
        cur.execute(
            "SELECT dataset_id, dataset_name, source_file, file_md5, is_active, inactive_reason "
            "FROM public.asset_datasets ORDER BY created_at DESC"
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
    except Exception as e:
        logger.warning("查询数据集列表失败: %s", e)
        return []
    mapping = _load_mapping()
    out = []
    for dataset_id, dataset_name, source_file, file_md5, is_active, inactive_reason in rows:
        m = mapping.get(dataset_name, {})
        out.append({
            "dataset_id": dataset_id,
            "name": dataset_name,
            "name_en": m.get("en", ""),
            "source_file": source_file or "",
            "file_md5": file_md5 or "",
            "is_active": bool(is_active),
            "inactive_reason": inactive_reason or "",
        })
    return out


def _dataset_display_name(dataset_id: str) -> str:
    """从 asset_datasets 按 uuid 查中文名（查不到/DB 异常回退 dataset_id）。"""
    try:
        from scripts.db_utils import postgres_params, connect
        pg = postgres_params({})
        conn = connect(pg)
        cur = conn.cursor()
        cur.execute(
            "SELECT dataset_name FROM public.asset_datasets "
            "WHERE dataset_id = %s",
            (dataset_id,),
        )
        r = cur.fetchone()
        cur.close()
        conn.close()
        if r and r[0]:
            return r[0]
    except Exception as e:
        logger.warning("查询数据集 %s 中文名失败: %s", dataset_id, e)
    return dataset_id


@router.get("/{dataset_id}/spec")
def get_dataset_spec(dataset_id: str):
    """返回数据集说明书 database-spec.md 全文。

    优先读本地 /assets/{dataset_id}/database-spec.md（settings.assets_dir），
    无则回退 MinIO {bucket}/{dataset_id}/database-spec.md（minio_params）；
    均无 → 404 {"detail": "说明书不存在"}。
    """
    # 路径穿越防护：dataset_id 为原始 path 段(Starlette 已做百分号解码)，
    # 直接拼入文件路径可读 assets_dir 之外的文件。校验字符集与上传校验
    # (ingest.py) 一致：字母/数字/下划线/连字符/中文(兼容 16 位 hex uuid
    # 与旧数据集 normalize 中文名)，并显式拒绝路径分隔符与 '..'。
    if (not re.match(r"^[\w一-鿿-]+$", dataset_id)
            or ".." in dataset_id or "/" in dataset_id or "\\" in dataset_id):
        raise HTTPException(status_code=404, detail="说明书不存在")

    name = _dataset_display_name(dataset_id)
    local = os.path.join(settings.assets_dir, dataset_id, "database-spec.md")
    if os.path.exists(local):
        try:
            with open(local, encoding="utf-8") as f:
                spec = f.read()
            if spec.strip():
                return {"dataset_id": dataset_id, "name": name, "spec": spec}
        except OSError as e:
            logger.warning("读取说明书 %s 失败: %s", local, e)
    try:
        from scripts.db_utils import minio_params
        from minio import Minio

        minio_cfg = minio_params({})
        mc = Minio(
            minio_cfg["endpoint"],
            access_key=minio_cfg["access_key"],
            secret_key=minio_cfg["secret_key"],
            secure=False,
        )
        resp = mc.get_object(minio_cfg["bucket"],
                             f"{dataset_id}/database-spec.md")
        try:
            spec = resp.read().decode("utf-8")
        finally:
            resp.close()
            resp.release_conn()
        if spec.strip():
            return {"dataset_id": dataset_id, "name": name, "spec": spec}
    except Exception as e:
        logger.warning("MinIO 读取说明书 %s 失败: %s", dataset_id, e)
    raise HTTPException(status_code=404, detail="说明书不存在")


@router.get("/{dataset_id}/chunks")
def get_dataset_chunks(dataset_id: str):
    """读取 PG asset_chunk_vectors 表返回 chunk 列表（Excel/人工 chunk 统一可见）。

    展示字段从 raw JSONB 解析（标题/内容/可回答问题），raw 缺失（旧数据）
    时用 content/topic 兜底。数据集无 chunk 返回空列表。
    """
    _validate_dataset_id(dataset_id)
    name = _dataset_display_name(dataset_id)  # 从 asset_datasets 查展示名（复用现有逻辑）
    try:
        from scripts.db_utils import postgres_params, connect
        pg = postgres_params({})
        conn = connect(pg)
        cur = conn.cursor()
        cur.execute(
            "SELECT topic, content, raw FROM public.asset_chunk_vectors "
            "WHERE dataset_id = %s ORDER BY topic",
            (dataset_id,))
        rows = cur.fetchall()
        cur.close()
        conn.close()
    except Exception as exc:
        logger.warning("读取 chunks 失败 dataset=%s: %s", dataset_id, exc)
        return {"dataset_id": dataset_id, "name": name, "chunks": []}

    chunks = []
    for topic, content, raw in rows:
        raw_data = raw if isinstance(raw, dict) else {}
        chunks.append({
            "topic": topic,
            "标题": raw_data.get("标题") or topic,
            "内容": raw_data.get("内容") or content or "",
            "用途说明": raw_data.get("用途说明", ""),
            "可回答问题": raw_data.get("可回答问题") or [],
        })
    return {"dataset_id": dataset_id, "name": name, "chunks": chunks}


@router.get("/{dataset}/tables")
def list_tables(dataset: str):
    """列出某个数据集（uuid schema）下的所有表名（从 PostgreSQL schema 查询）。

    dataset 为数据集标识（uuid），直接作为 PG schema 名（不再 normalize——
    数字开头 uuid 若 normalize 会加 ds_ 前缀导致 schema 对不上）。
    """
    try:
        from scripts.db_utils import postgres_params, connect
    except ImportError:
        raise HTTPException(500, "db_utils 模块不可用")

    schema = dataset
    pg = postgres_params({})
    display_name = dataset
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
        # 展示名：从 asset_datasets 按 uuid 取中文名（用于查 name_en 映射）
        try:
            cur.execute(
                "SELECT dataset_name FROM public.asset_datasets "
                "WHERE dataset_id = %s",
                (dataset,),
            )
            r = cur.fetchone()
            if r and r[0]:
                display_name = r[0]
        except Exception:
            pass
        cur.close()
        conn.close()
    except Exception as e:
        logger.warning("查询数据集 %s (schema=%s) 的表列表失败: %s", dataset, schema, e)
        return {"dataset": dataset, "schema": schema, "tables": [], "error": str(e)}

    # 获取双语信息
    mapping = _load_mapping()
    m = mapping.get(display_name, {})
    return {
        "dataset": dataset,
        "name_en": m.get("en", ""),
        "schema": schema,
        "tables": tables,
    }


@router.get("/{dataset}/tables/{table}/rows")
def get_table_rows(
    dataset: str,
    table: str,
    limit: int = Query(default=500, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
):
    """获取某个数据集的某张表的全部数据行。

    dataset 为数据集标识（uuid），直接作为 PG schema 名（不再 normalize）。
    """
    try:
        from scripts.db_utils import postgres_params, connect
    except ImportError:
        raise HTTPException(500, "db_utils 模块不可用")

    schema = dataset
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

        # 安全构建查询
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
