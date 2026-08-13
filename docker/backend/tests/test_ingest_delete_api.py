# docker/backend/tests/test_ingest_delete_api.py
import io
import os
import shutil
from unittest import mock

from fastapi.testclient import TestClient
from minio import Minio

from app.main import app  # 必须先 import（触发 routers/ask → ask_service 的 sys.path.insert(skill_search)）
from app.task_store import TaskStore
import psycopg
from psycopg.sql import Identifier

# 依赖 skill scripts 路径（app.main import 后 sys.path 已含 SKILL_SEARCH），故放 app.main 之后
from scripts.db_utils import postgres_params, minio_params


def _setup_test_dataset(dataset: str, work_dir: str, assets_dir: str,
                        dataset_id: str | None = None) -> str:
    """造一个最小数据集（schema+1表+MinIO 对象+目录+任务记录），返回 task_id。

    dataset_id 为程序标识（uuid）：目录/PG schema/asset/MinIO 全部按 dataset_id
    落点（与流水线/删除一致）。dataset_id 缺省（旧记录兼容场景）时按原始 dataset 名。
    """
    dataset_id = dataset_id or dataset
    _teardown(dataset, work_dir, assets_dir, dataset_id=dataset_id)  # 幂等：清理上次中断运行的可能残留
    store = TaskStore("redis://localhost:6379/15")
    tid = store.create("ingest", dataset=dataset, dataset_id=dataset_id,
                       filename="test.xlsx", stage="done", status="success")
    # 目录（按 dataset_id）
    for d in (os.path.join(work_dir, dataset_id), os.path.join(assets_dir, dataset_id)):
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "probe.txt"), "w") as f:
            f.write("x")
    # PG schema + asset 记录（按 dataset_id）
    pg = postgres_params({})
    with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                         user=pg["user"], password=pg["password"], autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f'CREATE SCHEMA IF NOT EXISTS {Identifier(dataset_id).as_string(conn)}')
            cur.execute(f'CREATE TABLE IF NOT EXISTS {Identifier(dataset_id).as_string(conn)}.t1 (id int)')
            cur.execute("INSERT INTO public.asset_datasets (dataset_id, dataset_name, source_file) VALUES (%s, %s, %s)", (dataset_id, dataset, "test.xlsx"))
            cur.execute("INSERT INTO public.asset_tables (dataset_id, table_name, row_count) VALUES (%s, %s, %s)", (dataset_id, "t1", 3))
    # MinIO 对象（按 dataset_id 前缀）
    mc_cfg = minio_params({})
    mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
               secret_key=mc_cfg["secret_key"], secure=False)
    if not mc.bucket_exists(mc_cfg["bucket"]):
        mc.make_bucket(mc_cfg["bucket"])
    # minio 7.2.20 put_object 要求 data 为类文件对象（bytes 会抛 AttributeError）
    mc.put_object(mc_cfg["bucket"], f"{dataset_id}/probe.txt", io.BytesIO(b"x"), 1)
    return tid


def _teardown(dataset: str, work_dir: str, assets_dir: str,
              dataset_id: str | None = None):
    dataset_id = dataset_id or dataset
    shutil.rmtree(os.path.join(work_dir, dataset_id), ignore_errors=True)
    shutil.rmtree(os.path.join(assets_dir, dataset_id), ignore_errors=True)
    pg = postgres_params({})
    with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                         user=pg["user"], password=pg["password"], autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS {Identifier(dataset_id).as_string(conn)} CASCADE')
            for t in ("asset_chunk_vectors", "asset_chunks", "asset_files", "asset_tables", "asset_datasets"):
                cur.execute(f"DELETE FROM public.{t} WHERE dataset_id = %s", (dataset_id,))
    mc_cfg = minio_params({})
    mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
               secret_key=mc_cfg["secret_key"], secure=False)
    for o in mc.list_objects(mc_cfg["bucket"], prefix=dataset_id + "/", recursive=True):
        mc.remove_object(mc_cfg["bucket"], o.object_name)


def test_delete_ingest_cascades():
    dataset = "del_test_001"
    dataset_id = "a1b2c3d4e5f60718"  # uuid（16 位小写 hex）
    work_dir = "/tmp/qa_work"
    assets_dir = "/tmp/qa_assets"
    tid = _setup_test_dataset(dataset, work_dir, assets_dir, dataset_id=dataset_id)
    try:
        c = TestClient(app)
        # 先验证 GET 存在
        r = c.get(f"/api/ingest/{tid}")
        assert r.status_code == 200
        # 删除
        r = c.delete(f"/api/ingest/{tid}")
        assert r.status_code == 204
        # 任务记录消失
        assert c.get(f"/api/ingest/{tid}").status_code == 404
        # PG schema 与 asset 记录消失（uuid 名）
        pg = postgres_params({})
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"]) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (dataset_id,))
                assert cur.fetchone() is None, "schema 未删除"
                cur.execute("SELECT count(*) FROM public.asset_datasets WHERE dataset_id = %s", (dataset_id,))
                assert cur.fetchone()[0] == 0
                cur.execute("SELECT count(*) FROM public.asset_tables WHERE dataset_id = %s", (dataset_id,))
                assert cur.fetchone()[0] == 0
        # 目录消失（uuid 名）
        assert not os.path.exists(os.path.join(work_dir, dataset_id))
        assert not os.path.exists(os.path.join(assets_dir, dataset_id))
        # MinIO 对象消失（uuid 前缀）
        mc_cfg = minio_params({})
        mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
                   secret_key=mc_cfg["secret_key"], secure=False)
        objs = list(mc.list_objects(mc_cfg["bucket"], prefix=dataset_id + "/", recursive=True))
        assert len(objs) == 0, f"MinIO 对象未删除: {objs}"
    finally:
        _teardown(dataset, work_dir, assets_dir, dataset_id=dataset_id)


def test_delete_ingest_404():
    c = TestClient(app)
    assert c.delete("/api/ingest/no_such_task").status_code == 404


def test_delete_ingest_legacy_record_without_dataset_id():
    """旧记录兼容：任务无 dataset_id 字段时，按 dataset 名级联删除（目录/PG/MinIO）。"""
    dataset = "DeleteTest2024"
    work_dir = "/tmp/qa_work"
    assets_dir = "/tmp/qa_assets"
    tid = _setup_test_dataset(dataset, work_dir, assets_dir)  # dataset_id=None → 按原始名落点
    try:
        c = TestClient(app)
        # 先验证 GET 存在
        r = c.get(f"/api/ingest/{tid}")
        assert r.status_code == 200
        # 删除
        r = c.delete(f"/api/ingest/{tid}")
        assert r.status_code == 204
        # 任务记录消失
        assert c.get(f"/api/ingest/{tid}").status_code == 404
        # PG：dataset 名 schema 与 asset 记录消失
        pg = postgres_params({})
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"]) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (dataset,))
                assert cur.fetchone() is None, "dataset 名 schema 未删除"
                cur.execute("SELECT count(*) FROM public.asset_datasets WHERE dataset_id = %s", (dataset,))
                assert cur.fetchone()[0] == 0
                cur.execute("SELECT count(*) FROM public.asset_tables WHERE dataset_id = %s", (dataset,))
                assert cur.fetchone()[0] == 0
        # 目录（dataset 名）消失
        assert not os.path.exists(os.path.join(work_dir, dataset))
        assert not os.path.exists(os.path.join(assets_dir, dataset))
        # MinIO dataset 名前缀对象消失
        mc_cfg = minio_params({})
        mc = Minio(mc_cfg["endpoint"], access_key=mc_cfg["access_key"],
                   secret_key=mc_cfg["secret_key"], secure=False)
        objs = list(mc.list_objects(mc_cfg["bucket"], prefix=dataset + "/", recursive=True))
        assert len(objs) == 0, f"MinIO 对象未删除: {objs}"
    finally:
        _teardown(dataset, work_dir, assets_dir)


def test_delete_ingest_running_409():
    store = TaskStore("redis://localhost:6379/15")
    tid = store.create("ingest", dataset="running_test", filename="test.xlsx",
                       stage="vectorize", status="running")
    try:
        c = TestClient(app)
        r = c.delete(f"/api/ingest/{tid}")
        assert r.status_code == 409
        assert "运行" in r.json()["detail"]
        # 任务记录仍在
        assert c.get(f"/api/ingest/{tid}").status_code == 200
    finally:
        store.delete(tid)


def test_delete_ingest_partial_failure_keeps_record():
    store = TaskStore("redis://localhost:6379/15")
    c = TestClient(app)
    # 空删成功路径：只有任务记录、无任何数据 → 204 且记录消失
    tid = store.create("ingest", dataset="empty_del_test", filename="test.xlsx",
                       stage="done", status="success")
    try:
        r = c.delete(f"/api/ingest/{tid}")
        assert r.status_code == 204
        assert c.get(f"/api/ingest/{tid}").status_code == 404
    finally:
        store.delete(tid)
    # 失败路径：PG 清理抛异常 → 500，任务记录保留
    tid2 = store.create("ingest", dataset="fail_del_test", filename="test.xlsx",
                        stage="done", status="success")
    try:
        with mock.patch("app.routers.ingest.postgres_params",
                        side_effect=RuntimeError("pg boom")):
            r = c.delete(f"/api/ingest/{tid2}")
        assert r.status_code == 500
        assert "级联删除部分失败" in r.json()["detail"]
        assert "任务记录已保留" in r.json()["detail"]
        # 任务记录仍在
        assert c.get(f"/api/ingest/{tid2}").status_code == 200
    finally:
        store.delete(tid2)


def test_delete_same_name_task_does_not_break_other(monkeypatch, tmp_path):
    """同名两个任务：删除一个，另一个的任务记录/数据集不被级联误伤。

    用户实测 bug 回归：旧实现按 dataset 名级联（目录/schema/MinIO 同名共享），
    删除旧任务会摧毁同名新任务。uuid 化后按各自 dataset_id 落点与删除，互不干扰。
    待删任务 uuid 以数字开头（normalize_dataset_id 会给它加 ds_ 前缀的典型场景——
    若删除侧仍 normalize，会删到 ds_ 前缀、原始 schema 残留且幸存任务被误伤），
    删除必须直接用原始 uuid，不得经 normalize 变换。
    """
    from app import config
    work_dir = str(tmp_path / "work")
    assets_dir = str(tmp_path / "assets")
    monkeypatch.setattr(config.settings, "work_dir", work_dir)
    monkeypatch.setattr(config.settings, "assets_dir", assets_dir)
    dataset = "同名测试数据集"
    id_error = "5e6f7a8b9c0d1e2f"  # 待删任务 uuid（首字符为数字）
    id_ok = "a1b2c3d4e5f60718"     # 另一同名任务 uuid（字母开头）
    tid_error = _setup_test_dataset(dataset, work_dir, assets_dir, dataset_id=id_error)
    tid_ok = _setup_test_dataset(dataset, work_dir, assets_dir, dataset_id=id_ok)
    store = TaskStore("redis://localhost:6379/15")
    store.update(tid_error, stage="failed", status="error")
    store.update(tid_ok, status="pending")  # 保持 pending（可被删除、也应被保留）
    try:
        c = TestClient(app)
        r = c.delete(f"/api/ingest/{tid_error}")
        assert r.status_code == 204
        # 被删任务：记录 + 目录 + schema 全部消失
        assert c.get(f"/api/ingest/{tid_error}").status_code == 404
        assert not os.path.exists(os.path.join(work_dir, id_error))
        assert not os.path.exists(os.path.join(assets_dir, id_error))
        pg = postgres_params({})
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"]) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (id_error,))
                assert cur.fetchone() is None, "error 任务 schema 未删除"
        # 另一同名任务：记录完好 + 目录完好 + schema/asset 记录完好
        rec_ok = store.get(tid_ok)
        assert rec_ok is not None, "同名任务记录被误删"
        assert rec_ok["dataset"] == dataset
        assert rec_ok["dataset_id"] == id_ok
        assert os.path.exists(os.path.join(work_dir, id_ok, "probe.txt")), "同名任务 work 目录被误删"
        assert os.path.exists(os.path.join(assets_dir, id_ok, "probe.txt")), "同名任务 assets 目录被误删"
        with psycopg.connect(dbname=pg["database"], host=pg["host"], port=pg["port"],
                             user=pg["user"], password=pg["password"]) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (id_ok,))
                assert cur.fetchone() is not None, "同名任务 schema 被误删"
                cur.execute("SELECT count(*) FROM public.asset_datasets WHERE dataset_id = %s", (id_ok,))
                assert cur.fetchone()[0] == 1, "同名任务 asset 记录被误删"
    finally:
        _teardown(dataset, work_dir, assets_dir, dataset_id=id_error)
        _teardown(dataset, work_dir, assets_dir, dataset_id=id_ok)
