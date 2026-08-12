# docker/backend/app/main.py
import logging
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.routers import ask, datasets, ingest, qa, stats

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
