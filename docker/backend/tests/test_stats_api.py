# docker/backend/tests/test_stats_api.py
from fastapi.testclient import TestClient

from app.main import app  # 必须先 import（触发 routers/ask → ask_service 的 sys.path.insert(skill_search)）
from app.task_store import TaskStore
import psycopg

# 依赖 skill scripts 路径（app.main import 后 sys.path 已含 SKILL_SEARCH），故放 app.main 之后
from scripts.db_utils import postgres_params


def _seed_stats_demo():
    """在 PG 造 stats_demo 数据集（asset_datasets + 1 表），使明细断言有据。

    注：brief 原文测试仅写 Redis 任务记录，而 /api/stats 的 datasets 明细
    来自 PG asset_datasets 表，故必须先在 PG 落一条 stats_demo 记录。
    """
    _clean_stats_demo()  # 幂等：清理上次中断运行的可能残留
    pg = postgres_params({})
    with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                         user=pg["user"], password=pg["password"], autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO public.asset_datasets (dataset_id, dataset_name, source_file) VALUES (%s, %s, %s)",
                        ("stats_demo", "stats_demo", "stats_demo.xlsx"))
            cur.execute("INSERT INTO public.asset_tables (dataset_id, table_name, row_count) VALUES (%s, %s, %s)",
                        ("stats_demo", "t1", 3))


def _clean_stats_demo():
    pg = postgres_params({})
    with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                         user=pg["user"], password=pg["password"], autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM public.asset_tables WHERE dataset_id = %s", ("stats_demo",))
            cur.execute("DELETE FROM public.asset_datasets WHERE dataset_id = %s", ("stats_demo",))


def test_stats_empty_ok():
    c = TestClient(app)
    r = c.get("/api/stats")
    assert r.status_code == 200
    data = r.json()
    assert "overview" in data and "datasets" in data
    assert data["overview"]["datasets"] >= 0


def test_stats_aggregates():
    store = TaskStore("redis://localhost:6379/15")
    tid = store.create("ingest", dataset="stats_demo", stage="done", status="success")
    tid2 = store.create("ingest", dataset="stats_demo2", stage="failed", status="error")
    tid3 = store.create("ask", question="测试问题", stage="done", status="success")
    _seed_stats_demo()
    try:
        c = TestClient(app)
        data = c.get("/api/stats").json()
        assert data["overview"]["ingest_success"] >= 1
        assert data["overview"]["ingest_failed"] >= 1
        assert data["overview"]["ask_count"] >= 1
        assert any(d["dataset_id"] == "stats_demo" for d in data["datasets"])
    finally:
        store.delete(tid)
        store.delete(tid2)
        store.delete(tid3)
        _clean_stats_demo()
