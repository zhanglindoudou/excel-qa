# docker/backend/app/routers/qa.py
"""简洁问答 API：提出问题 → 返回答案。不含 SQL/columns/rows 等其他 artifacts。"""

import threading

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.ask_service import run_ask
from app.config import settings
from app.logging_config import get_logger
from app.task_store import TaskStore

logger = get_logger(__name__)

router = APIRouter(prefix="/api/qa")
store = TaskStore(settings.redis_url)


class QaBody(BaseModel):
    question: str
    dataset: str | None = None


@router.post("")
def ask_question(body: QaBody):
    """提交问题，返回 task_id，之后轮询 GET /api/qa/{task_id} 获取答案。"""
    if not body.question.strip():
        raise HTTPException(400, "question 不能为空")
    tid = store.create("qa", question=body.question, dataset=body.dataset)
    logger.info("QA 提问 task=%s dataset=%r question=%s", tid, body.dataset, body.question[:100])
    threading.Thread(
        target=run_ask, args=(tid, body.question, body.dataset, store), daemon=True
    ).start()
    return {"task_id": tid}


@router.get("/{task_id}")
def get_answer(task_id: str):
    """获取答案。仅返回 status 和 answer 两个字段。"""
    rec = store.get(task_id)
    if not rec or rec["kind"] not in ("qa", "ask"):
        raise HTTPException(404, "not found")

    artifacts = rec.get("artifacts") or {}
    answer = artifacts.get("answer") or ""

    return {
        "status": rec.get("status", "pending"),
        "answer": answer,
    }
