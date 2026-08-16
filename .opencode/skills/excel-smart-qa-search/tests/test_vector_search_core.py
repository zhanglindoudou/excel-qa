# -*- coding: utf-8 -*-
"""检索核心测试（mock 连接与 embedding 服务）"""
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import vector_search_core


FAKE_EMBEDDING = [0.1] * 768


class FakeCursor:
    def __init__(self, rows=None):
        self._rows = rows or []
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    def __init__(self, cursor=None):
        self.cursor_ = cursor or FakeCursor()

    def cursor(self):
        return self.cursor_

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _mock_search_flow(monkeypatch, vector_rows, join_tables=None, join_files=None,
                      join_source=None, join_error=False):
    """构造完整 mock：psycopg.connect、embedding 调用、DB 查询结果。

    vector_rows: list of tuples matching asset_chunk_vectors query columns
    join_tables: 模拟 asset_tables 查询返回 [(table_name,), ...]
    join_files: 模拟 asset_files 查询返回 [(object_key,), ...]
    join_source: 模拟 asset_datasets 查询返回的 source_file
    join_error: True 则 JOIN 查询抛异常
    """
    embedding_call_count = [0]
    def _fake_connect(*a, **kw):
        cursor = FakeCursor(rows=vector_rows)

        # 为 JOIN 回溯存储额外调用结果
        cursor._join_tables = join_tables or []
        cursor._join_files = join_files or []
        cursor._join_source = join_source
        cursor._join_error = join_error
        cursor._call_index = 0

        orig_execute = cursor.execute

        def _patched_execute(sql, params=None):
            orig_execute(sql, params)
            sql_upper = sql.strip().upper()
            if "ASSET_TABLES" in sql_upper:
                if cursor._join_error:
                    raise RuntimeError("relation not found")
                cursor._rows = cursor._join_tables
            elif "ASSET_FILES" in sql_upper:
                if cursor._join_error:
                    raise RuntimeError("relation not found")
                cursor._rows = cursor._join_files
            elif "ASSET_DATASETS" in sql_upper:
                if cursor._join_error:
                    raise RuntimeError("relation not found")
                cursor._rows = [(cursor._join_source,)] if cursor._join_source else []

        cursor.execute = _patched_execute
        return FakeConn(cursor=cursor)

    monkeypatch.setattr(vector_search_core.psycopg, "connect", _fake_connect)
    monkeypatch.setattr(vector_search_core, "call_embedding",
                        lambda text, url, model: FAKE_EMBEDDING)


def test_search_chinese_query_hit(monkeypatch):
    """中文查询命中：返回正确结构与相似度"""
    row = ("test_ds", "总览", "chunk_001", "管道总里程 15000 公里",
           ["管道里程明细"], ["chunks/总览/chunk.json"], "test.xlsx",
           0.85, None, None)  # answer_sql/raw：Excel chunk 恒为 NULL
    _mock_search_flow(monkeypatch, [row])

    results = vector_search_core.search(
        "管道总里程是多少", dataset="test_ds", top_k=5, threshold=0.6,
        params={"database": "excel_qa", "host": "localhost"})
    assert len(results) == 1
    r = results[0]
    assert r["dataset_id"] == "test_ds"
    assert r["topic"] == "总览"
    assert r["similarity"] == 0.85
    assert r["tables"] == ["管道里程明细"]
    assert "chunks/总览/chunk.json" in r["files"]
    assert r["source_excel"] == "test.xlsx"
    assert r["trace_available"] is True


def test_search_dataset_filter_uses_raw_uuid(monkeypatch):
    """查询侧不再 normalize：数字开头 uuid 原样作为 dataset_id 过滤参数（不加 ds_ 前缀）。"""
    uuid = "1a2b3c4d5e6f7890"
    row = (uuid, "总览", "chunk_001", "内容", [], [], "", 0.9, None, None)
    cursor_holder = {}

    def _fake_connect(*a, **kw):
        cur = FakeCursor(rows=[row])
        cursor_holder["cur"] = cur
        return FakeConn(cursor=cur)

    monkeypatch.setattr(vector_search_core.psycopg, "connect", _fake_connect)
    monkeypatch.setattr(vector_search_core, "call_embedding",
                        lambda text, url, model: FAKE_EMBEDDING)

    results = vector_search_core.search(
        "查询", dataset=uuid, top_k=5, threshold=0.6,
        params={"database": "excel_qa", "host": "localhost"})
    assert len(results) == 1
    assert results[0]["dataset_id"] == uuid
    # 主查询参数: (embedding, dataset, embedding, top_k) —— dataset 必须为原始 uuid
    main_params = cursor_holder["cur"].executed[0][1]
    assert main_params[1] == uuid
    assert "ds_" not in main_params[1]


def test_search_threshold_filter(monkeypatch):
    """相似度低于阈值被过滤"""
    rows = [
        ("ds1", "T1", "c1", "内容1", [], [], "", 0.85, None, None),
        ("ds1", "T2", "c2", "内容2", [], [], "", 0.35, None, None),  # below threshold
        ("ds1", "T3", "c3", "内容3", [], [], "", 0.55, None, None),  # below threshold
    ]
    _mock_search_flow(monkeypatch, rows)

    results = vector_search_core.search(
        "测试查询", top_k=5, threshold=0.6,
        params={"database": "excel_qa", "host": "localhost"})
    assert len(results) == 1
    assert results[0]["topic"] == "T1"


def test_search_no_hit_empty_snapshots(monkeypatch):
    """无命中：返回空列表"""
    _mock_search_flow(monkeypatch, [])

    results = vector_search_core.search(
        "不存在的查询", top_k=5, threshold=0.6,
        params={"database": "excel_qa", "host": "localhost"})
    assert results == []


def test_search_snapshot_priority(monkeypatch):
    """行内快照非空直接使用，不触发 JOIN"""
    row = ("ds1", "T1", "c1", "内容",
           ["表A", "表B"], ["path/to/file.json"], "src.xlsx",
           0.9, None, None)
    _mock_search_flow(monkeypatch, [row])

    results = vector_search_core.search(
        "查询", top_k=5, threshold=0.6,
        params={"database": "excel_qa", "host": "localhost"})
    assert len(results) == 1
    assert results[0]["tables"] == ["表A", "表B"]
    assert results[0]["files"] == ["path/to/file.json"]
    assert results[0]["source_excel"] == "src.xlsx"
    assert results[0]["trace_available"] is True


def test_search_fallback_to_join(monkeypatch):
    """快照全空 → 回退 JOIN asset_* 元数据表"""
    row = ("ds1", "T1", "c1", "内容", [], [], "", 0.9, None, None)
    _mock_search_flow(
        monkeypatch, [row],
        join_tables=[("业务表1",), ("业务表2",)],
        join_files=[("s3://bucket/chunks/T1/chunk.json",)],
        join_source="source.xlsx",
    )

    results = vector_search_core.search(
        "查询", top_k=5, threshold=0.6,
        params={"database": "excel_qa", "host": "localhost"})
    assert len(results) == 1
    assert results[0]["tables"] == ["业务表1", "业务表2"]
    assert results[0]["files"] == ["s3://bucket/chunks/T1/chunk.json"]
    assert results[0]["source_excel"] == "source.xlsx"
    assert results[0]["trace_available"] is True


def test_search_trace_unavailable(monkeypatch):
    """JOIN 表不存在 → trace_available: false"""
    row = ("ds1", "T1", "c1", "内容", [], [], "", 0.9, None, None)
    _mock_search_flow(
        monkeypatch, [row],
        join_error=True,
    )

    results = vector_search_core.search(
        "查询", top_k=5, threshold=0.6,
        params={"database": "excel_qa", "host": "localhost"})
    assert len(results) == 1
    assert results[0]["tables"] == []
    assert results[0]["files"] == []
    assert results[0]["source_excel"] == ""
    assert results[0]["trace_available"] is False


def test_search_db_unavailable(monkeypatch):
    """数据库连接失败 → RuntimeError"""
    def _fail_connect(*a, **kw):
        import psycopg
        raise psycopg.Error("connection refused")

    monkeypatch.setattr(vector_search_core.psycopg, "connect", _fail_connect)
    monkeypatch.setattr(vector_search_core, "call_embedding",
                        lambda text, url, model: FAKE_EMBEDDING)

    with pytest.raises(RuntimeError, match="数据库查询失败"):
        vector_search_core.search(
            "查询", top_k=5, threshold=0.6,
            params={"database": "excel_qa", "host": "localhost"})


def test_search_returns_answer_sql_and_raw(monkeypatch):
    """检索结果必须携带 answer_sql/raw 字段（供 SQL 生成参考注入）。"""
    row = ("test_ds", "总览", "chunk_001", "管道总里程 15000 公里",
           ["管道里程明细"], ["chunks/总览/chunk.json"], "test.xlsx",
           0.85, "SELECT 1", {"标题": "x"})
    _mock_search_flow(monkeypatch, [row])

    results = vector_search_core.search(
        "管道总里程是多少", dataset="test_ds", top_k=5, threshold=0.6,
        params={"database": "excel_qa", "host": "localhost"})
    assert len(results) == 1
    assert results[0]["answer_sql"] == "SELECT 1"
    assert results[0]["raw"] == {"标题": "x"}


def test_search_filters_inactive_chunks(monkeypatch):
    """同名失效：检索 SQL 必须过滤 is_active——旧副本被标记无效后不再命中。"""
    row = ("ds1", "总览", "chunk1", "网络设备销售数据", ["t"], ["f"], "网络设备经营.xlsx",
           0.9, None, None)
    executed = []
    orig_connect = vector_search_core.psycopg.connect

    def _fake_connect(*a, **kw):
        cursor = FakeCursor(rows=[row])
        orig_execute = cursor.execute

        def _patched(sql, params=None):
            executed.append(sql)
            return orig_execute(sql, params)

        cursor.execute = _patched
        return FakeConn(cursor=cursor)

    monkeypatch.setattr(vector_search_core.psycopg, "connect", _fake_connect)
    monkeypatch.setattr(vector_search_core, "call_embedding",
                        lambda text, url, model: FAKE_EMBEDDING)

    results = vector_search_core.search("网络设备", None, top_k=5, threshold=0.5)
    assert results, "mock 数据应命中"
    assert executed, f"应捕获检索 SQL: {executed}"
    search_sql = [s for s in executed if "ASSET_CHUNK_VECTORS" in s.upper()]
    assert search_sql, f"未找到 asset_chunk_vectors SQL: {executed}"
    assert "is_active = TRUE" in search_sql[0], search_sql[0]
