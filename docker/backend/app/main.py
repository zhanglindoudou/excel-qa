# docker/backend/app/main.py
import logging
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.ingest_queue import ensure_started
from app.routers import ask, datasets, ingest, qa, stats
from app.task_store import TaskStore

logger = logging.getLogger(__name__)

app = FastAPI(title="智能问数系统", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(ingest.router)
app.include_router(ask.router)
app.include_router(qa.router)
app.include_router(datasets.router)
app.include_router(stats.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0"}


# ── 启动时健康检查 ─────────────────────────────────────────
@app.on_event("startup")
async def startup_check():
    """关键依赖的启动检查（仅警报，不阻断启动）。"""
    opencode_url = os.getenv("OPENCODE_URL", "").strip()
    if not opencode_url:
        logger.warning(
            "OPENCODE_URL 未配置 — OpenCode 兜底诊断不可用。"
            "当所有修正轮次耗尽时，将直接抛出异常而不是请求 opencode 深度修复。"
            "生产环境建议配置 OPENCODE_URL 环境变量（如 http://qa-opencode:4096）。"
        )
    else:
        logger.info("OPENCODE_URL=%s — OpenCode 兜底诊断已启用", opencode_url)

    # 重启清扫：入库/问答任务在 daemon 线程中执行，进程重启后所有在途任务
    # 已随进程死亡，Redis 记录会永远停在 running/pending（既不能删除也无法流转）。
    # 启动时统一标记为失败，恢复「可删除」。
    try:
        store = TaskStore(settings.redis_url)
        n = store.sweep_after_restart()
        if n:
            logger.warning("启动清扫：%s 个在途任务已标记失败", n)
    except Exception:
        logger.exception("启动清扫失败（不影响服务启动）")

    # 启动入库队列工作线程(幂等;失败不阻断服务启动,排队任务会停留在 pending)
    try:
        ensure_started()
    except Exception:
        logger.exception("入库队列 worker 启动失败(不影响服务启动)")
