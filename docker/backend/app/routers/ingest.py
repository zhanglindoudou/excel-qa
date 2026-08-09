# docker/backend/app/routers/ingest.py
import asyncio
import os
import re
import threading

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from app.config import settings
from app.ingest_service import run_ingest
from app.logging_config import get_logger
from app.sse import sse_stream
from app.task_store import TaskStore

logger = get_logger(__name__)

router = APIRouter(prefix="/api/ingest")
store = TaskStore(settings.redis_url)


@router.post("")
async def create_ingest(file: UploadFile = File(...), dataset: str = Form(...)):
    if not re.match(r'^[\w\u4e00-\u9fff-]+$', dataset):
        raise HTTPException(400, "数据集名非法，请使用字母开头，仅含字母/数字/下划线/连字符")
    if '..' in dataset or '/' in dataset or '\\' in dataset:
        raise HTTPException(400, "数据集名包含非法路径字符")
    if not (file.filename or "").lower().endswith((".xlsx", ".xls")):
        raise HTTPException(400, "仅支持 .xlsx/.xls")
    ext = os.path.splitext(file.filename or "")[1]
    tid = store.create("ingest", dataset=dataset, filename=file.filename)
    upload_dir = os.path.join(settings.work_dir, "uploads")
    os.makedirs(upload_dir, exist_ok=True)
    path = os.path.join(upload_dir, f"{tid}{ext}")
    with open(path, "wb") as f:
        f.write(await file.read())
    logger.info("上传入库 task=%s dataset=%s file=%s size=%s -> %s",
                tid, dataset, file.filename, os.path.getsize(path), path)
    threading.Thread(target=lambda: asyncio.run(run_ingest(tid, dataset, path, file.filename, store)),
                     daemon=True).start()
    return {"task_id": tid}


@router.get("/tasks")
def list_ingests(limit: int = 50):
    return store.list("ingest", limit=limit)


@router.get("/{task_id}")
def get_ingest(task_id: str):
    rec = store.get(task_id)
    if not rec or rec["kind"] != "ingest":
        raise HTTPException(404, "not found")
    return rec


@router.get("/{task_id}/events")
async def ingest_events(task_id: str):
    return StreamingResponse(
        sse_stream(lambda: store.get(task_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
