# docker/backend/app/routers/stats.py
import sys

from fastapi import APIRouter

import psycopg
from app.config import settings
from app.task_store import TaskStore

sys.path.insert(0, settings.skill_search)

from scripts.db_utils import postgres_params

router = APIRouter(prefix="/api/stats")
store = TaskStore(settings.redis_url)


@router.get("")
def get_stats():
    """统计：数据集/表/行数概览 + 数据集明细 + 任务统计（Redis 近 7 天记录）。"""
    pg = postgres_params({})
    datasets = []
    overview = {"datasets": 0, "tables": 0, "rows": 0,
                "ingest_success": 0, "ingest_failed": 0, "ask_count": 0}
    try:
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"], connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT d.dataset_id, d.dataset_name, d.source_file,
                           COUNT(t.table_name) AS table_count,
                           COALESCE(SUM(t.row_count), 0) AS row_count
                    FROM public.asset_datasets d
                    LEFT JOIN public.asset_tables t ON t.dataset_id = d.dataset_id
                    GROUP BY d.dataset_id, d.dataset_name, d.source_file
                    ORDER BY d.dataset_id
                """)
                cols = [c[0] for c in cur.description]
                for row in cur.fetchall():
                    rec = dict(zip(cols, row))
                    datasets.append(rec)
                    overview["datasets"] += 1
                    overview["tables"] += rec["table_count"]
                    overview["rows"] += rec["row_count"]
    except Exception:
        pass  # PG 不可用时数据集统计为空，任务统计仍返回

    ingests = store.list("ingest")
    asks = store.list("ask")
    overview["ingest_success"] = sum(1 for r in ingests if r.get("status") == "success")
    overview["ingest_failed"] = sum(1 for r in ingests if r.get("status") == "error")
    overview["ask_count"] = len(asks)
    return {
        "overview": overview,
        "datasets": datasets,
        "tasks": {"ingest": ingests[:50], "ask": asks[:50]},
    }
