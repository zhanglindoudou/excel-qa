# docker/backend/app/routers/ask.py
import threading
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.ask_service import run_ask, save_knowledge
from app.config import settings
from app.logging_config import get_logger
from app.sse import sse_stream
from app.task_store import TaskStore

logger = get_logger(__name__)

router = APIRouter(prefix="/api/ask")
store = TaskStore(settings.redis_url)


class AskBody(BaseModel):
    query: str
    dataset: str | None = None


@router.post("")
def create_ask(body: AskBody):
    if not body.query.strip():
        raise HTTPException(400, "query 不能为空")
    tid = store.create("ask", question=body.query, dataset=body.dataset)
    logger.info("发起问答 task=%s dataset=%r query=%s", tid, body.dataset, body.query[:100])
    threading.Thread(target=run_ask, args=(tid, body.query, body.dataset, store), daemon=True).start()
    return {"task_id": tid}


@router.get("/tasks")
def list_asks(limit: int = 50):
    return store.list("ask", limit=limit)


@router.get("/{task_id}")
def get_ask(task_id: str):
    rec = store.get(task_id)
    if not rec or rec["kind"] != "ask":
        raise HTTPException(404, "not found")
    return rec


@router.post("/{task_id}/knowledge")
def save_ask_knowledge(task_id: str):
    """把人工认可的问答保存为向量库 chunk（问题+SQL）。"""
    rec = store.get(task_id)
    if not rec or rec.get("kind") != "ask":
        raise HTTPException(404, "not found")
    try:
        result = save_knowledge(task_id, store)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(500, str(exc))
    return result


@router.delete("/{task_id}")
def delete_ask(task_id: str):
    """删除历史问答任务记录（redis）。

    无级联资产：问答任务不产生 PG/MinIO 资源；已保存的人工知识 chunk
    独立存于 asset_chunk_vectors，随数据集级联，不受本删除影响。
    """
    rec = store.get(task_id)
    if not rec or rec.get("kind") != "ask":
        raise HTTPException(404, "not found")
    store.delete(task_id)
    return {"deleted": True}


@router.get("/{task_id}/events")
async def ask_events(task_id: str):
    return StreamingResponse(
        sse_stream(lambda: store.get(task_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
