# docker/backend/app/main.py
from fastapi import FastAPI
from app.config import settings

app = FastAPI(title="智能问数系统", version="0.1.0")

@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0"}
