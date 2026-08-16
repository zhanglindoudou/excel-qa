# -*- coding: utf-8 -*-
"""向量化导入测试（mock 连接与 embedding 服务）"""
import argparse
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import vectorize_chunks


# ---- Fake 数据库层 ----
class FakeCursor:
    def __init__(self):
        self.calls = []
        self._executemany_rows = []

    def execute(self, sql, params=None):
        self.calls.append(("execute", sql, params))

    def executemany(self, sql, seq_of_params):
        rows = list(seq_of_params)
        self.calls.append(("executemany", sql, rows))
        self._executemany_rows.append((sql, rows))

    def fetchall(self):
        return []

    def fetchone(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    def __init__(self):
        self.cursor_ = FakeCursor()
        self.committed = False

    def cursor(self):
        return self.cursor_

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ---- 测试用 embedding 向量 ----
def _fake_embedding(text, *extra):
    """返回固定 768 维向量（全 0.1）

    *extra 兼容 mock.patch.object(call_embedding, _fake_embedding) 的 3 参调用。
    """
    return [0.1] * 768


# ---- 辅助：构造资产目录结构 ----
def _build_assets_dir(tmp_path, dataset="test_ds", chunks_data=None,
                      schema_tables=None, objects=None, source_excel=None):
    """在 tmp_path/data/knowledge-assets/<dataset>/ 下构造完整资产结构。"""
    base = tmp_path / "data" / "knowledge-assets" / dataset
    chunks_dir = base / "chunks"
    chunks_dir.mkdir(parents=True)

    if chunks_data is None:
        chunks_data = {
            "总览": {"topic": "总览", "标题": "管道里程总览", "内容": "管道总里程为 15000 公里"},
            "区域分布": {"topic": "区域分布", "标题": "区域分布", "内容": "华东地区里程最长"},
        }
    for topic, data in chunks_data.items():
        tdir = chunks_dir / topic
        tdir.mkdir(parents=True)
        (tdir / "chunk.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8")

    if schema_tables is not None:
        (base / "database_schema.json").write_text(
            json.dumps({"tables": [{"表名": t} for t in schema_tables]}, ensure_ascii=False),
            encoding="utf-8")

    if objects is not None:
        (base / "minio-objects.json").write_text(
            json.dumps({"objects": objects}, ensure_ascii=False), encoding="utf-8")

    if source_excel is not None:
        (base / "assets-index.json").write_text(
            json.dumps({"来源Excel": source_excel}, ensure_ascii=False), encoding="utf-8")

    return base


# ---- 测试 ----
def test_vectorize_success(monkeypatch, tmp_path):
    """单数据集成功写入：chunks 向量化 → 建表 → 写入 → 提交"""
    base = _build_assets_dir(
        tmp_path, "test_ds",
        schema_tables=["管道里程明细", "区域汇总"],
        objects={"chunks/总览/chunk.json": "s3://bucket/chunks/总览/chunk.json"},
        source_excel="test.xlsx",
    )

    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)
    monkeypatch.setattr(vectorize_chunks, "call_embedding",
                        lambda text, url, model: _fake_embedding(text))

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "test_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    # db params
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    count = vectorize_chunks.vectorize("test_ds", args)
    assert count == 2

    # 断言 CREATE EXTENSION
    ext_sqls = [c[1] for c in conn.cursor_.calls
                if c[0] == "execute" and "CREATE EXTENSION" in str(c[1])]
    assert len(ext_sqls) >= 1

    # 断言 CREATE TABLE
    create_sqls = [c[1] for c in conn.cursor_.calls
                   if c[0] == "execute" and "CREATE TABLE" in str(c[1])]
    assert len(create_sqls) >= 1

    # 断言 DELETE 先于 INSERT
    delete_calls = [c for c in conn.cursor_.calls
                    if c[0] == "execute" and "DELETE FROM" in str(c[1])]
    assert len(delete_calls) == 1
    insert_calls = [c for c in conn.cursor_.calls
                    if c[0] == "executemany" and "INSERT INTO" in str(c[1])]
    assert len(insert_calls) == 1

    # 断言 COMMIT
    assert conn.committed

    # 断言插入行包含快照数据
    rows = insert_calls[0][2]  # list of rows
    assert len(rows) == 2
    for row in rows:
        assert row[0] == "test_ds"  # dataset_id (normalized: test_ds)
        assert "管道里程明细" in row[5]  # tables JSONB
        assert "chunks/总览/chunk.json" in row[6]  # files JSONB
        assert row[7] == "test.xlsx"  # source_excel


def test_vectorize_table_auto_create(monkeypatch, tmp_path):
    """表不存在时自动建表（IF NOT EXISTS 幂等）"""
    base = _build_assets_dir(tmp_path, "new_ds",
                             chunks_data={"主题A": {"topic": "主题A", "标题": "A", "内容": "测试内容A"}})
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)
    monkeypatch.setattr(vectorize_chunks, "call_embedding",
                        lambda text, url, model: _fake_embedding(text))

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "new_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    count = vectorize_chunks.vectorize("new_ds", args)
    assert count == 1

    # CREATE TABLE 语句存在且包含 IF NOT EXISTS
    create_calls = [c[1] for c in conn.cursor_.calls
                    if c[0] == "execute" and "CREATE TABLE" in str(c[1])]
    assert any("IF NOT EXISTS" in s for s in create_calls)
    assert any("vector(768)" in s for s in create_calls)


def test_vectorize_idempotent(monkeypatch, tmp_path):
    """重复执行幂等：多次执行写入行数一致，每次先删后插。"""
    base = _build_assets_dir(tmp_path, "idem_ds",
                             chunks_data={"T1": {"topic": "T1", "标题": "T1", "内容": "C1"}})
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)
    monkeypatch.setattr(vectorize_chunks, "call_embedding",
                        lambda text, url, model: _fake_embedding(text))

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "idem_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    for _ in range(3):
        count = vectorize_chunks.vectorize("idem_ds", args)
        assert count == 1

    # 每轮一次 DELETE
    delete_calls = [c for c in conn.cursor_.calls
                    if c[0] == "execute" and "DELETE FROM" in str(c[1])]
    assert len(delete_calls) == 3


def test_vectorize_embedding_unavailable(monkeypatch, tmp_path):
    """embedding 服务不可用时抛出 RuntimeError（非零退出）"""
    base = _build_assets_dir(tmp_path, "err_ds",
                             chunks_data={"T1": {"topic": "T1", "标题": "T1", "内容": "C1"}})

    def _fail_embedding(text, url, model):
        raise RuntimeError("embedding 服务不可用 (http://localhost:8006/v1/embeddings): Connection refused")

    monkeypatch.setattr(vectorize_chunks, "call_embedding", _fail_embedding)

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "err_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    with pytest.raises(RuntimeError, match="embedding 服务不可用"):
        vectorize_chunks.vectorize("err_ds", args)


def test_vectorize_missing_assets_no_error(monkeypatch, tmp_path):
    """资产文件缺失时快照列为空，不报错，正常写入。"""
    base = _build_assets_dir(tmp_path, "minimal_ds",
                             chunks_data={"T1": {"topic": "T1", "标题": "T1", "内容": "C1"}})
    # 不创建 database_schema.json / minio-objects.json / assets-index.json
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)
    monkeypatch.setattr(vectorize_chunks, "call_embedding",
                        lambda text, url, model: _fake_embedding(text))

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "minimal_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    count = vectorize_chunks.vectorize("minimal_ds", args)
    assert count == 1

    insert_calls = [c for c in conn.cursor_.calls
                    if c[0] == "executemany" and "INSERT INTO" in str(c[1])]
    assert len(insert_calls) == 1
    rows = insert_calls[0][2]
    assert rows[0][5] == "[]"  # tables 空 JSON 数组
    assert rows[0][6] == "[]"  # files 空 JSON 数组
    assert rows[0][7] == ""    # source_excel 空字符串


def test_vectorize_dataset_id_passthrough_verbatim(monkeypatch, tmp_path):
    """数字开头 uuid：INSERT 与 DELETE 必须使用原始 uuid，不得 normalize 成 ds_ 前缀"""
    uuid_ds = "5e6f7a8b9c0d1e2f"
    base = _build_assets_dir(tmp_path, uuid_ds,
                             chunks_data={"T1": {"topic": "T1", "标题": "T1", "内容": "C1"}},
                             schema_tables=["管道里程明细"], objects={}, source_excel="x.xlsx")
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)
    monkeypatch.setattr(vectorize_chunks, "call_embedding",
                        lambda text, url, model: _fake_embedding(text))

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = uuid_ds
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    vectorize_chunks.vectorize(uuid_ds, args)

    delete_calls = [c for c in conn.cursor_.calls
                    if c[0] == "execute" and "DELETE FROM" in str(c[1])]
    assert delete_calls[0][2] == (uuid_ds,)

    insert_calls = [c for c in conn.cursor_.calls
                    if c[0] == "executemany" and "INSERT INTO" in str(c[1])]
    rows = insert_calls[0][2]
    assert all(row[0] == uuid_ds for row in rows)


# ---- --assets-dir 参数测试 ----

def test_vectorize_with_explicit_assets_dir(monkeypatch, tmp_path):
    """显式 --assets-dir 指定自定义目录: vectorize 使用该目录读取 chunks。"""
    # 在 tmp_path 下构造资产（不在 CWD 的 data/knowledge-assets 下依赖相对路径）
    custom_dir = str(tmp_path / "data" / "knowledge-assets" / "myds")
    _build_assets_dir(
        tmp_path, "myds",
        chunks_data={"主题A": {"topic": "主题A", "标题": "A", "内容": "测试内容A"}},
    )

    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)
    monkeypatch.setattr(vectorize_chunks, "call_embedding",
                        lambda text, url, model: _fake_embedding(text))
    # 不 monkeypatch.chdir，让 CWD 保持在项目根，确认 vectorize 走 args.assets_dir 而非相对路径

    args = mock.Mock()
    args.dataset = "myds"
    args.assets_dir = custom_dir
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    count = vectorize_chunks.vectorize("myds", args)
    assert count == 1

    # 确认从自定义目录读取了 chunk
    insert_calls = [c for c in conn.cursor_.calls
                    if c[0] == "executemany" and "INSERT INTO" in str(c[1])]
    assert len(insert_calls) == 1
    rows = insert_calls[0][2]
    assert rows[0][2] == "主题A"  # chunk_id


def test_vectorize_with_nonexistent_assets_dir(monkeypatch, tmp_path):
    """--assets-dir 指向不存在的目录 → RuntimeError 且包含该路径。"""
    # 在默认位置构造资产确保默认路径存在（以证明错误是因为显式路径不存在）
    _build_assets_dir(
        tmp_path, "myds",
        chunks_data={"主题A": {"topic": "主题A", "标题": "A", "内容": "C1"}},
    )
    monkeypatch.chdir(tmp_path)

    args = mock.Mock()
    args.dataset = "myds"
    args.assets_dir = "/nonexistent/assets/dir"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    with pytest.raises(RuntimeError, match="/nonexistent/assets/dir"):
        vectorize_chunks.vectorize("myds", args)


def test_vectorize_default_assets_dir_without_override(monkeypatch, tmp_path):
    """不传 --assets-dir 时，默认使用仓库根 data/knowledge-assets/<dataset>。"""
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)
    monkeypatch.setattr(vectorize_chunks, "call_embedding",
                        lambda text, url, model: _fake_embedding(text))

    args = mock.Mock()
    args.dataset = "no_such_ds"
    args.assets_dir = None
    # 不设置 args.assets_dir，模拟未传 --assets-dir
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    with pytest.raises(RuntimeError) as excinfo:
        vectorize_chunks.vectorize("no_such_ds", args)
    assert "data/knowledge-assets/no_such_ds" in str(excinfo.value)


# ---- 向量化文本拼接「可回答问题」----

def test_vectorize_appends_answerable_questions(monkeypatch, tmp_path):
    """chunk 带「可回答问题」数组 → embedding 文本拼接问题原文。

    背景：chunk.json 的「可回答问题」是用户 query 的天然形态，此前未参与
    向量化，导致检索时仅靠「内容」匹配。拼接后提升 query 命中率。
    """
    base = _build_assets_dir(
        tmp_path, "qa_ds",
        chunks_data={"总览": {"topic": "总览", "标题": "总览",
                              "内容": "LNG接收站进口量预测数据覆盖11省",
                              "可回答问题": [
                                  "2026年哪个接收站进口量最大",
                                  "各省份LNG进口量是多少",
                                  "进口量排名前10的接收站",
                              ]}},
    )
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)

    embedded_texts = []
    def _capture(text, url, model):
        embedded_texts.append(text)
        return _fake_embedding(text)
    monkeypatch.setattr(vectorize_chunks, "call_embedding", _capture)

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "qa_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    count = vectorize_chunks.vectorize("qa_ds", args)
    assert count == 1
    assert len(embedded_texts) == 1
    assert "LNG接收站进口量预测数据覆盖11省" in embedded_texts[0]
    assert "哪个接收站进口量最大" in embedded_texts[0]
    assert "进口量排名前10的接收站" in embedded_texts[0]


def test_vectorize_without_answerable_questions(monkeypatch, tmp_path):
    """chunk 无「可回答问题」字段 → 只编码「内容」，行为不变。"""
    base = _build_assets_dir(
        tmp_path, "noqa_ds",
        chunks_data={"T1": {"topic": "T1", "标题": "T1", "内容": "管道总里程为 15000 公里"}},
    )
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)

    embedded_texts = []
    def _capture(text, url, model):
        embedded_texts.append(text)
        return _fake_embedding(text)
    monkeypatch.setattr(vectorize_chunks, "call_embedding", _capture)

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "noqa_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    vectorize_chunks.vectorize("noqa_ds", args)
    # 主流程对内容加 topic 前缀（既有行为），无「可回答问题」时不含问题拼接
    assert embedded_texts == ["T1 管道总里程为 15000 公里"]


def test_vectorize_answerable_questions_wrong_type(monkeypatch, tmp_path):
    """「可回答问题」为字符串/空数组等异常形态 → 不崩溃，只编码内容。"""
    base = _build_assets_dir(
        tmp_path, "badqa_ds",
        chunks_data={"T1": {"topic": "T1", "标题": "T1", "内容": "内容A",
                            "可回答问题": "不是数组"},
                     "T2": {"topic": "T2", "标题": "T2", "内容": "内容B",
                            "可回答问题": []}},
    )
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)

    embedded_texts = []
    def _capture(text, url, model):
        embedded_texts.append(text)
        return _fake_embedding(text)
    monkeypatch.setattr(vectorize_chunks, "call_embedding", _capture)

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "badqa_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""

    count = vectorize_chunks.vectorize("badqa_ds", args)
    assert count == 2
    assert embedded_texts == ["T1 内容A", "T2 内容B"]


# ---- 新增：answer_sql/raw 数据模型 ----
def test_create_table_ddl_contains_answer_sql_and_raw():
    ddl = vectorize_chunks._build_create_table_sql(768)
    assert "answer_sql TEXT" in ddl
    assert "raw JSONB" in ddl


def test_vectorize_deletes_only_excel_chunks(tmp_path):
    """全量重建 DELETE 必须排除 answer_sql 非空的人工行。"""
    conn = FakeConn()
    with mock.patch.object(vectorize_chunks, "db_utils") as mock_db, \
         mock.patch.object(vectorize_chunks, "call_embedding", _fake_embedding):
        mock_db.connect.return_value.__enter__.return_value = conn
        mock_db.postgres_params.return_value = {}
        mock_db.embedding_params.return_value = {"url": "http://e", "model": "m", "dim": 768}
        tmp = tmp_path / "data" / "knowledge-assets" / "test_ds"
        _build_assets_dir(tmp_path, dataset="test_ds")  # 现有 helper
        vectorize_chunks.vectorize("test_ds", argparse.Namespace(
            assets_dir=str(tmp), dim=768, embed_url="http://e",
            model="m", database=None, host=None, port=None,
            user=None, password=None, maintenance_db=None))
    delete_sql = [c for c in conn.cursor_.calls if c[0] == "execute"
                  and "DELETE" in c[1]][0][1]
    assert "answer_sql IS NULL OR answer_sql = ''" in delete_sql


def test_vectorize_insert_includes_raw_column(tmp_path):
    """INSERT 必须携带 raw 列（chunk.json 原文 JSON 字符串）。"""
    conn = FakeConn()
    with mock.patch.object(vectorize_chunks, "db_utils") as mock_db, \
         mock.patch.object(vectorize_chunks, "call_embedding", _fake_embedding):
        mock_db.connect.return_value.__enter__.return_value = conn
        mock_db.postgres_params.return_value = {}
        mock_db.embedding_params.return_value = {"url": "http://e", "model": "m", "dim": 768}
        tmp = tmp_path / "data" / "knowledge-assets" / "test_ds"
        _build_assets_dir(tmp_path, dataset="test_ds")
        vectorize_chunks.vectorize("test_ds", argparse.Namespace(
            assets_dir=str(tmp), dim=768, embed_url="http://e",
            model="m", database=None, host=None, port=None,
            user=None, password=None, maintenance_db=None))
    insert_calls = [c for c in conn.cursor_.calls if c[0] == "executemany"][0]
    sql, rows = insert_calls[1], insert_calls[2]
    assert "raw" in sql
    raw = json.loads(rows[0][-1])
    assert isinstance(raw, dict) and raw.get("标题")


def test_vectorize_migrates_existing_table_columns(tmp_path):
    """老表（无新列）必须执行幂等 ALTER TABLE 迁移。"""
    conn = FakeConn()
    with mock.patch.object(vectorize_chunks, "db_utils") as mock_db, \
         mock.patch.object(vectorize_chunks, "call_embedding", _fake_embedding):
        mock_db.connect.return_value.__enter__.return_value = conn
        mock_db.postgres_params.return_value = {}
        mock_db.embedding_params.return_value = {"url": "http://e", "model": "m", "dim": 768}
        tmp = tmp_path / "data" / "knowledge-assets" / "test_ds"
        _build_assets_dir(tmp_path, dataset="test_ds")
        vectorize_chunks.vectorize("test_ds", argparse.Namespace(
            assets_dir=str(tmp), dim=768, embed_url="http://e",
            model="m", database=None, host=None, port=None,
            user=None, password=None, maintenance_db=None))
    alter_sql = [c for c in conn.cursor_.calls if c[0] == "execute"
                 and "ALTER TABLE" in c[1]]
    assert alter_sql, "必须执行 ALTER TABLE 迁移"
    assert "ADD COLUMN IF NOT EXISTS answer_sql TEXT" in alter_sql[0][1]
    assert "ADD COLUMN IF NOT EXISTS raw JSONB" in alter_sql[0][1]


def test_vectorize_is_active_column_and_deactivate_same_name(monkeypatch, tmp_path):
    """同名失效：建表/迁移含 is_active 列；入库成功后把相同 source_file 的旧数据集
    chunk 标记无效（最新上传生效，检索只命中最新副本）。"""
    base = _build_assets_dir(tmp_path, "new_ds",
                             chunks_data={"主题A": {"topic": "主题A", "标题": "A", "内容": "测试内容A"}},
                             source_excel="网络设备经营.xlsx")
    conn = FakeConn()
    monkeypatch.setattr(vectorize_chunks.db_utils, "connect", lambda params: conn)
    monkeypatch.setattr(vectorize_chunks, "call_embedding",
                        lambda text, url, model: _fake_embedding(text))

    args = mock.Mock()
    args.assets_dir = str(base)
    args.dataset = "new_ds"
    args.embed_url = "http://localhost:8006"
    args.model = "gemma3:4b"
    args.dim = 768
    args.database = "excel_qa"
    args.host = "localhost"
    args.port = "5432"
    args.user = "postgres"
    args.password = ""
    vectorize_chunks.vectorize("new_ds", args)

    sqls = [s for kind, s, _ in conn.cursor_.calls if kind == "execute"]
    create = [s for s in sqls if "CREATE TABLE" in s][0]
    assert "is_active BOOLEAN DEFAULT TRUE" in create
    migrate = [s for s in sqls if "ALTER TABLE" in s][0]
    assert "is_active" in migrate
    deact = [s for s in sqls if "is_active = FALSE" in s]
    assert deact, "同名旧数据集应被标记无效"
    assert "source_file = %s" in deact[0] and "dataset_id <> %s" in deact[0]
