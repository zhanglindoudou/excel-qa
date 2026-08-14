# docker/backend/tests/test_api.py
import os
import json
import re
from io import BytesIO

from fastapi.testclient import TestClient

from app.main import app
from app.task_store import TaskStore


def test_health():
    c = TestClient(app)
    assert c.get("/api/health").json()["status"] == "ok"


def test_datasets_empty_ok():
    c = TestClient(app)
    r = c.get("/api/datasets")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


# ============================================================
# datasets API uuid 化: 列表查 PG asset_datasets, tables/rows 以 uuid 为 schema
# ============================================================

class _FakeCursor:
    """按最后一条 SQL 内容路由结果的假 cursor(覆盖 datasets 三个接口的查询流程)。"""

    def __init__(self, rows=None, dataset_name=None, columns=None,
                 count=0, data_rows=None, chunks_rows=None):
        self.rows = rows or []           # list_datasets 的 fetchall / list_tables 的表行
        self.dataset_name = dataset_name  # asset_datasets SELECT 的 fetchone 结果
        self.columns = columns or []      # information_schema.columns 的 fetchall 结果
        self.count = count                # COUNT(*) 的 fetchone 结果
        self.data_rows = data_rows or []  # 数据 SELECT 的 fetchall 结果
        self.chunks_rows = chunks_rows or []  # chunks 接口行 (asset_chunk_vectors)
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        u = self.executed[-1][0].upper()
        if "INFORMATION_SCHEMA.COLUMNS" in u:
            return self.columns
        if "INFORMATION_SCHEMA.TABLES" in u or "ASSET_DATASETS" in u:
            return self.rows
        if "ASSET_CHUNK_VECTORS" in u:
            return self.chunks_rows
        return self.data_rows  # 数据 SELECT

    def fetchone(self):
        u = self.executed[-1][0].upper()
        if "COUNT" in u:
            return (self.count,)
        if "ASSET_DATASETS" in u:
            return (self.dataset_name,) if self.dataset_name is not None else None
        return None

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _patch_db_connect(monkeypatch, cursor):
    """datasets 路由在函数体内 `from scripts.db_utils import connect`,
    直接 patch 模块属性即可生效。"""
    from scripts import db_utils as skill_db_utils
    monkeypatch.setattr(skill_db_utils, "connect", lambda pg: _FakeConn(cursor))


def test_datasets_list_new_format_with_uuid(monkeypatch):
    """datasets 列表改查 PG asset_datasets, 返回 {dataset_id, name, name_en, source_file}。"""
    rows = [
        ("1a2b3c4d5e6f7890", "十五五期间原油管网项目规划表", "规划表.xlsx"),
        ("abcd1234ef567890", "计算机周边设备销售", "销售.xlsx"),
    ]
    _patch_db_connect(monkeypatch, _FakeCursor(rows=rows))
    c = TestClient(app)
    r = c.get("/api/datasets")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 2
    d0 = data[0]
    assert d0["dataset_id"] == "1a2b3c4d5e6f7890"
    assert d0["name"] == "十五五期间原油管网项目规划表"
    assert d0["source_file"] == "规划表.xlsx"
    assert "name_en" in d0
    assert data[1]["dataset_id"] == "abcd1234ef567890"
    assert data[1]["name"] == "计算机周边设备销售"


def test_datasets_tables_uses_raw_uuid_schema(monkeypatch):
    """tables 接口以 uuid 直接作为 schema(数字开头 uuid 不再 normalize 加 ds_ 前缀)。"""
    uuid = "1a2b3c4d5e6f7890"
    cur = _FakeCursor(rows=[("表A",), ("表B",)], dataset_name="展示名X")
    _patch_db_connect(monkeypatch, cur)
    c = TestClient(app)
    r = c.get(f"/api/datasets/{uuid}/tables")
    assert r.status_code == 200
    data = r.json()
    assert data["schema"] == uuid  # 无 ds_ 前缀
    assert data["tables"] == ["表A", "表B"]
    # information_schema 查询参数为 uuid 原值
    infos = [p for sql, p in cur.executed if "INFORMATION_SCHEMA" in sql.upper()]
    assert infos and infos[0][0] == uuid


def test_datasets_rows_uses_raw_uuid_schema(monkeypatch):
    """rows 接口以 uuid 直接作为 schema。"""
    uuid = "1a2b3c4d5e6f7890"
    cur = _FakeCursor(columns=[("c1",), ("c2",)], count=2, data_rows=[[1, "x"], [2, "y"]])
    _patch_db_connect(monkeypatch, cur)
    c = TestClient(app)
    r = c.get(f"/api/datasets/{uuid}/tables/t1/rows", params={"limit": 10})
    assert r.status_code == 200
    data = r.json()
    assert data["schema"] == uuid
    assert data["columns"] == ["c1", "c2"]
    assert data["total"] == 2
    assert data["rows"] == [[1, "x"], [2, "y"]]


def test_ask_missing_query_422():
    c = TestClient(app)
    assert c.post("/api/ask", json={}).status_code == 422


def test_ingest_tasks_route_not_shadowed():
    """/tasks 列表路由不被 /{task_id} 遮蔽（FastAPI 注册顺序）。"""
    c = TestClient(app)
    r = c.get("/api/ingest/tasks")
    assert r.status_code == 200
    assert isinstance(r.json(), list)
    r2 = c.get("/api/ask/tasks")
    assert r2.status_code == 200
    assert isinstance(r2.json(), list)


def _ingest_post(dataset: str, filename: str = "test.xlsx"):
    """Helper: POST /api/ingest with multipart form data."""
    return TestClient(app).post(
        "/api/ingest",
        files={"file": (filename, BytesIO(b"fake"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"dataset": dataset},
    )


def test_ingest_dataset_path_traversal_rejected():
    """数据集名含 ../ 应返回 400。"""
    r = _ingest_post("../etc")
    assert r.status_code == 400


def test_ingest_dataset_slash_rejected():
    """数据集名含 / 应返回 400。"""
    r = _ingest_post("a/b")
    assert r.status_code == 400


def _cleanup_upload(task_id: str) -> None:
    """上传 API 为入队式：会创建任务记录并入队。测试后清理，避免污染共享 db15。"""
    if not task_id:
        return
    st = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    st._r.lrem("ingest:queue", 0, task_id)
    st.delete(task_id)


def test_ingest_dataset_chinese_accepted(monkeypatch, tmp_path):
    """中文数据集名应通过校验（不返回 400 表示通过 dataset 校验）。"""
    from app import config
    monkeypatch.setattr(config.settings, "work_dir", str(tmp_path))
    r = _ingest_post("智能问数测试数据_随机")
    assert r.status_code != 400
    _cleanup_upload(r.json().get("task_id"))


def test_ingest_dataset_english_accepted(monkeypatch, tmp_path):
    """合法英文数据集名应通过校验。"""
    from app import config
    monkeypatch.setattr(config.settings, "work_dir", str(tmp_path))
    r = _ingest_post("valid_dataset-01")
    assert r.status_code != 400
    _cleanup_upload(r.json().get("task_id"))


def test_ingest_creates_dataset_id(monkeypatch, tmp_path):
    """上传任务必须生成 uuid 格式的 dataset_id(16 位 hex),dataset 保持中文名。"""
    from app import config
    monkeypatch.setattr(config.settings, "work_dir", str(tmp_path))
    r = _ingest_post("数据集A")
    assert r.status_code == 200
    tid = r.json()["task_id"]
    assert re.fullmatch(r"[0-9a-f]{16}", r.json()["dataset_id"])
    from app.task_store import TaskStore
    rec = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")).get(tid)
    assert rec["dataset"] == "数据集A"
    assert re.fullmatch(r"[0-9a-f]{16}", rec["dataset_id"])
    _cleanup_upload(tid)  # 本文件惯例：清理任务记录与队列残留，避免污染共享 db15


# ============================================================
# datasets spec API — 说明书读取（来源区 Task 1）
# ============================================================

def test_datasets_spec_returns_md(monkeypatch, tmp_path):
    """spec API: 本地 assets 有 database-spec.md → 返回 md 文本。"""
    from app import config
    ds_dir = tmp_path / "1a2b3c4d5e6f7890"
    ds_dir.mkdir()
    (ds_dir / "database-spec.md").write_text(
        "# 说明书\n\n## 表\n- lng_import_forecast\n", encoding="utf-8")
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    _patch_db_connect(monkeypatch, _FakeCursor(dataset_name="展示名X"))
    c = TestClient(app)
    r = c.get("/api/datasets/1a2b3c4d5e6f7890/spec")
    assert r.status_code == 200
    data = r.json()
    assert data["dataset_id"] == "1a2b3c4d5e6f7890"
    assert data["name"] == "展示名X"
    assert data["spec"] == "# 说明书\n\n## 表\n- lng_import_forecast\n"


def test_datasets_spec_falls_back_to_minio(monkeypatch, tmp_path):
    """本地无 database-spec.md → 回退 MinIO 读取。"""
    from unittest import mock
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))

    class _FakeResp:
        def __init__(self, content):
            self._content = content

        def read(self, *a, **kw):
            return self._content

        def close(self):
            pass

        def release_conn(self):
            pass

    fake_client = mock.Mock()
    fake_client.get_object.return_value = _FakeResp("# MinIO 说明书\n".encode("utf-8"))
    _patch_db_connect(monkeypatch, _FakeCursor(dataset_name=None))
    c = TestClient(app)
    with mock.patch("minio.Minio", return_value=fake_client) as m:
        r = c.get("/api/datasets/1a2b3c4d5e6f7890/spec")
    assert r.status_code == 200
    data = r.json()
    assert data["spec"] == "# MinIO 说明书\n"
    fake_client.get_object.assert_called_once_with(
        mock.ANY, "1a2b3c4d5e6f7890/database-spec.md")


def test_datasets_spec_404_when_missing(monkeypatch, tmp_path):
    """本地与 MinIO 均无说明书 → 404 {"detail": "说明书不存在"}。"""
    from unittest import mock
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    _patch_db_connect(monkeypatch, _FakeCursor(dataset_name=None))
    c = TestClient(app)
    with mock.patch("minio.Minio", side_effect=RuntimeError("minio down")):
        r = c.get("/api/datasets/1a2b3c4d5e6f7890/spec")
    assert r.status_code == 404
    assert r.json() == {"detail": "说明书不存在"}


def test_datasets_spec_rejects_path_traversal(monkeypatch, tmp_path):
    """路径穿越(解码后为 ..)→ 404,且不读取任何文件。

    /api/datasets/%2E%2E/spec 经 httpx 解码 → scope path /api/datasets/../spec,
    路由把 .. 作为 {dataset_id} 交给处理器(与生产 uvicorn 原始 path 路由
    收到的穿越参数一致)——正是可读 assets_dir 父目录下 database-spec.md
    的真实攻击面;必须在校验层拒绝且不触碰文件系统。
    """
    from unittest import mock
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    _patch_db_connect(monkeypatch, _FakeCursor(dataset_name=None))
    c = TestClient(app)
    with mock.patch("os.path.exists",
                    mock.Mock(side_effect=AssertionError("穿越校验未拦截,不应检查文件"))):
        r = c.get("/api/datasets/%2E%2E/spec")
    assert r.status_code == 404
    assert r.json() == {"detail": "说明书不存在"}


def test_datasets_spec_rejects_encoded_slash_traversal(monkeypatch, tmp_path):
    """编码斜杠穿越形式(..%2F..%2Fetc)→ 404,不读取任何文件。

    TestClient 对 scope path 做两次百分号解码(httpx + unquote),该形式
    因路径段数不匹配被路由层 404;生产(uvicorn 不做参数解码)下该串同样
    保持编码态。校验层再兜底拒绝含 . / % 的 dataset_id。
    """
    from unittest import mock
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    _patch_db_connect(monkeypatch, _FakeCursor(dataset_name=None))
    c = TestClient(app)
    with mock.patch("os.path.exists",
                    mock.Mock(side_effect=AssertionError("不应检查文件"))):
        r = c.get("/api/datasets/..%2F..%2Fetc/spec")
    assert r.status_code == 404


def test_datasets_spec_rejects_illegal_chars(monkeypatch, tmp_path):
    """非法字符 → 404: 反斜杠(解码后 \ )到达处理器被校验拒绝;a/b 被路由层 404。"""
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    _patch_db_connect(monkeypatch, _FakeCursor(dataset_name=None))
    c = TestClient(app)
    r = c.get("/api/datasets/a%5Cb/spec")  # 反斜杠: 路由可匹配,处理器校验拒绝
    assert r.status_code == 404
    assert r.json() == {"detail": "说明书不存在"}
    r2 = c.get("/api/datasets/a/b/spec")   # 字面斜杠: 路径段数不匹配,路由层 404
    assert r2.status_code == 404


# datasets chunks API — chunk 查看（数据集列表页操作列）
# ============================================================

def test_datasets_chunks_returns_list(monkeypatch, tmp_path):
    """chunks API 改读 PG：raw 解析出标题/内容/可回答问题。"""
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    cursor = _FakeCursor(
        dataset_name="展示名X",
        chunks_rows=[("总览", "覆盖全部管线数据",
                      {"标题": "数据集总览", "内容": "覆盖全部管线数据",
                       "可回答问题": ["总长度是多少"]})],
    )
    _patch_db_connect(monkeypatch, cursor)
    c = TestClient(app)
    r = c.get("/api/datasets/1a2b3c4d5e6f7890/chunks")
    assert r.status_code == 200
    data = r.json()
    assert len(data["chunks"]) == 1
    ch = data["chunks"][0]
    assert ch["topic"] == "总览"
    assert ch["标题"] == "数据集总览"
    assert ch["内容"] == "覆盖全部管线数据"
    assert ch["可回答问题"] == ["总长度是多少"]


def test_datasets_chunks_raw_missing_falls_back_content(monkeypatch, tmp_path):
    """raw 为空（旧数据）→ content 文本兜底。"""
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    cursor = _FakeCursor(
        dataset_name="展示名X",
        chunks_rows=[("总览", "拼接后的内容文本", None)],
    )
    _patch_db_connect(monkeypatch, cursor)
    c = TestClient(app)
    r = c.get("/api/datasets/1a2b3c4d5e6f7890/chunks")
    assert r.status_code == 200
    ch = r.json()["chunks"][0]
    assert ch["标题"] == "总览"            # raw 缺失 → topic 兜底
    assert ch["内容"] == "拼接后的内容文本"


def test_datasets_chunks_empty_returns_empty_list(monkeypatch, tmp_path):
    """数据集无 chunk → 200 + 空列表（前端 empty-state 处理）。"""
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    cursor = _FakeCursor(dataset_name="展示名X", chunks_rows=[])
    _patch_db_connect(monkeypatch, cursor)
    c = TestClient(app)
    r = c.get("/api/datasets/1a2b3c4d5e6f7890/chunks")
    assert r.status_code == 200
    assert r.json()["chunks"] == []


def test_datasets_chunks_path_traversal_rejected(monkeypatch, tmp_path):
    """chunk 接口同样拒绝路径穿越 dataset_id。"""
    from app import config
    monkeypatch.setattr(config.settings, "assets_dir", str(tmp_path))
    _patch_db_connect(monkeypatch, _FakeCursor(dataset_name=None))
    c = TestClient(app)
    r = c.get("/api/datasets/../etc/passwd/chunks")
    assert r.status_code == 404


# ============================================================
# ask delete API — 历史问答删除（无级联）
# ============================================================

def test_ask_delete_success(monkeypatch):
    """删除 ask 任务记录 → 200 {"deleted": true}。"""
    from app.task_store import TaskStore
    rec = {"kind": "ask", "question": "问题", "dataset": None}
    monkeypatch.setattr(TaskStore, "get", lambda self, tid: rec)
    monkeypatch.setattr(TaskStore, "delete", lambda self, tid: True)
    c = TestClient(app)
    r = c.delete("/api/ask/1a2b3c4d5e6f7890")
    assert r.status_code == 200
    assert r.json() == {"deleted": True}


def test_ask_delete_not_found(monkeypatch):
    """任务不存在或非 ask → 404。"""
    from app.task_store import TaskStore
    monkeypatch.setattr(TaskStore, "get", lambda self, tid: None)
    c = TestClient(app)
    assert c.delete("/api/ask/1a2b3c4d5e6f7890").status_code == 404
