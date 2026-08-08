# docker/backend/app/main.py
from fastapi import FastAPI
from app.routers import ask, datasets, ingest

app = FastAPI(title="智能问数系统", version="0.1.0")
app.include_router(ingest.router)
app.include_router(ask.router)
app.include_router(datasets.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0"}
