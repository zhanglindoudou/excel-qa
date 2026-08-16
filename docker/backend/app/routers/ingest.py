# docker/backend/app/routers/ingest.py
import os
import re
import shutil
import uuid

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse

import psycopg
import redis.asyncio as redis_async
from minio import Minio
from psycopg.sql import Identifier

from app.config import settings
from app.logging_config import get_logger
from app.sse import sse_stream
from app.task_store import TASK_EVENT_CHANNEL, TaskStore
from scripts.db_utils import postgres_params, minio_params

logger = get_logger(__name__)

router = APIRouter(prefix="/api/ingest")
store = TaskStore(settings.redis_url)


def _find_same_file(filename, file_md5):
    """查 asset_datasets 中 source_file 相同且 file_md5 相同的已入库数据集。

    返回 {dataset_name, dataset_id, source_file} 或 None。PG 不可用时返回 None
    （不阻断上传——校验是增强项，非硬闸门）。
    """
    if not file_md5:
        return None
    try:
        from scripts.db_utils import connect
        pg = postgres_params({})
        conn = connect(pg)
        cur = conn.cursor()
        cur.execute(
            "SELECT dataset_name, dataset_id, source_file FROM public.asset_datasets "
            "WHERE source_file = %s AND file_md5 = %s AND file_md5 <> '' LIMIT 1",
            (filename, file_md5))
        row = cur.fetchone()
        cur.close()
        conn.close()
        if not row:
            return None
        return {"dataset_name": row[0], "dataset_id": row[1], "source_file": row[2]}
    except Exception as exc:
        logger.warning("同名文件校验查询失败（放行上传）: %s", exc)
        return None


@router.post("")
async def create_ingest(file: UploadFile = File(...), dataset: str = Form(...)):
    logger.info("上传请求: dataset=%r filename=%r content_type=%r",
                dataset, file.filename, file.content_type)
    if not re.match(r'^[\w\u4e00-\u9fff-]+$', dataset):
        logger.warning("上传被拒(数据集名非法): dataset=%r filename=%r",
                       dataset, file.filename)
        raise HTTPException(400, "数据集名非法，请使用字母开头，仅含字母/数字/下划线/连字符")
    if '..' in dataset or '/' in dataset or '\\' in dataset:
        logger.warning("上传被拒(路径字符): dataset=%r filename=%r",
                       dataset, file.filename)
        raise HTTPException(400, "数据集名包含非法路径字符")
    if not (file.filename or "").lower().endswith((".xlsx", ".xls")):
        logger.warning("上传被拒(文件类型): dataset=%r filename=%r",
                       dataset, file.filename)
        raise HTTPException(400, "仅支持 .xlsx/.xls")
    ext = os.path.splitext(file.filename or "")[1]
    # 数据集标识 uuid 化：dataset_id 为程序标识（目录/schema/MinIO 全用它），
    # dataset 保留中文展示名，二者映射由任务记录 + PG asset_datasets 维护。
    dataset_id = uuid.uuid4().hex[:16]
    tid = store.create("ingest", dataset=dataset, dataset_id=dataset_id,
                       filename=file.filename)
    upload_dir = os.path.join(settings.work_dir, "uploads")
    os.makedirs(upload_dir, exist_ok=True)
    path = os.path.join(upload_dir, f"{tid}{ext}")
    with open(path, "wb") as f:
        f.write(await file.read())

    # 同名版本校验（md5）：文件名相同且 md5 相同 → 拒绝上传（已有相同文件）
    import hashlib
    with open(path, "rb") as f:
        file_md5 = hashlib.md5(f.read()).hexdigest()
    existing = _find_same_file(file.filename, file_md5)
    if existing:
        os.remove(path)
        store.delete(tid)
        logger.info("上传被拒(相同文件已存在): filename=%r md5=%s existing=%s",
                    file.filename, file_md5, existing)
        raise HTTPException(409, {
            "message": "相同文件已存在（文件名与内容均相同），无需重复上传",
            "existing": existing,
        })

    store.update(tid, upload_path=path)  # 记录落盘路径(worker 据此执行)
    store.enqueue("ingest", tid)
    logger.info("上传入库 task=%s dataset=%s dataset_id=%s file=%s size=%s -> %s (已入队)",
                tid, dataset, dataset_id, file.filename, os.path.getsize(path), path)
    return {"task_id": tid, "dataset_id": dataset_id}


@router.get("/tasks")
def list_ingests(limit: int = 50):
    return store.list("ingest", limit=limit)


@router.get("/events")
async def ingest_events():
    """全局任务事件流（SSE）：订阅 Redis 广播 channel，转发任务状态变化。"""

    async def gen():
        r = redis_async.from_url(settings.redis_url, decode_responses=True)
        pubsub = r.pubsub()
        await pubsub.subscribe(TASK_EVENT_CHANNEL)
        try:
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=20)
                if msg and msg["type"] == "message":
                    yield f"event: task\ndata: {msg['data']}\n\n"
                else:
                    yield ": ping\n\n"  # 空闲心跳，防代理断连
        finally:
            await pubsub.unsubscribe(TASK_EVENT_CHANNEL)
            await pubsub.aclose()
            await r.aclose()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{task_id}")
def get_ingest(task_id: str):
    rec = store.get(task_id)
    if not rec or rec["kind"] != "ingest":
        raise HTTPException(404, "not found")
    return rec


@router.delete("/{task_id}")
def delete_ingest(task_id: str):
    """级联删除数据集：PG schema+向量、asset 记录、MinIO 对象、目录、任务记录。

    PG/asset/MinIO/目录一律按 dataset_id(uuid) 级联（与流水线落点一致），
    同名任务各有独立 dataset_id，删除互不误伤。旧记录无 dataset_id 时
    回退按 dataset 名级联（兼容）。任一 PG/MinIO 清理失败 → 保留任务记录
    并返回 500，便于重试。
    """
    rec = store.get(task_id)
    if not rec or rec["kind"] != "ingest":
        raise HTTPException(404, "not found")
    if rec.get("status") == "running":
        raise HTTPException(409, "任务正在运行，无法删除")
    dataset_id = rec.get("dataset_id") or rec.get("dataset", "")
    if not dataset_id:
        raise HTTPException(400, "任务缺少 dataset_id/dataset 字段")
    errors = []
    # 1. PostgreSQL：DROP schema + 清理 asset 记录（uuid 名）
    try:
        pg = postgres_params({})
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"], autocommit=True,
                             connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("DROP SCHEMA IF EXISTS " + Identifier(dataset_id).as_string(conn) + " CASCADE")
                deleted_rows = 0
                for t in ("asset_chunk_vectors", "asset_chunks", "asset_files",
                          "asset_tables", "asset_datasets"):
                    cur.execute(f"DELETE FROM public.{t} WHERE dataset_id = %s", (dataset_id,))
                    deleted_rows += cur.rowcount or 0
        if deleted_rows == 0:
            # 中间态兜底：正常数据集应有 asset 记录；0 行提示可能残留（如曾按旧名落点）
            logger.warning("级联删除 PG 无 asset 行被删 dataset_id=%s（0 行，可能中间态残留）",
                           dataset_id)
    except Exception as e:
        logger.exception("级联删除 PG 失败 dataset=%s", dataset_id)
        errors.append(f"PG: {e}")
    # 2. MinIO：删除数据集前缀对象（uuid 名）
    try:
        mc_cfg = minio_params({})
        mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
                   secret_key=mc_cfg["secret_key"], secure=False)
        removed = 0
        for o in mc.list_objects(mc_cfg["bucket"], prefix=dataset_id + "/", recursive=True):
            mc.remove_object(mc_cfg["bucket"], o.object_name)
            removed += 1
        if removed == 0:
            logger.warning("级联删除 MinIO 0 个对象 dataset_id=%s（前缀可能残留或本就不存在）",
                           dataset_id)
    except Exception as e:
        logger.exception("级联删除 MinIO 失败 dataset=%s", dataset_id)
        errors.append(f"MinIO: {e}")
    # 3. 本地目录（uuid 名；ignore_errors 不失败，继续执行）
    shutil.rmtree(os.path.join(settings.work_dir, dataset_id), ignore_errors=True)
    shutil.rmtree(os.path.join(settings.assets_dir, dataset_id), ignore_errors=True)
    # 4. 任一 PG/MinIO 清理失败 → 保留任务记录，返回 500 供重试
    if errors:
        raise HTTPException(500, "级联删除部分失败，任务记录已保留，请重试: " + "; ".join(errors))
    # 5. 全部成功 → 删除任务记录
    store.delete(task_id)
    return Response(status_code=204)


@router.get("/{task_id}/events")
async def ingest_events(task_id: str):
    return StreamingResponse(
        sse_stream(lambda: store.get(task_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
