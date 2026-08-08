# docker/backend/app/routers/datasets.py
import os
from fastapi import APIRouter

from app.config import settings

router = APIRouter(prefix="/api/datasets")


@router.get("")
def list_datasets():
    """扫描 assets_dir 下的数据集目录（含 database-spec.md 判定）。"""
    out = []
    if os.path.isdir(settings.assets_dir):
        for name in sorted(os.listdir(settings.assets_dir)):
            if os.path.isfile(os.path.join(settings.assets_dir, name, "database-spec.md")):
                out.append(name)
    return out
