# docker/backend/app/routers/ask.py
import threading
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.ask_service import run_ask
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


@router.get("/{task_id}/events")
async def ask_events(task_id: str):
    return StreamingResponse(
        sse_stream(lambda: store.get(task_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
