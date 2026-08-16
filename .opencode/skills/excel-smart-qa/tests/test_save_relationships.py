# -*- coding: utf-8 -*-
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import save_relationships


def _inputs(tmp_path):
    schema = {
        "tables": [{"表名": "管道里程明细", "表说明": "省级明细"}],
        "索引语句": [],
    }
    stats = {"数据集": "pipeline_mileage",
             "tables": {"管道里程明细": {"inserted": 32, "counted": 32}}}
    assets_index = {"数据集": "pipeline_mileage", "chunks": [
        {"topic": "总览", "文件": "chunks/总览/chunk.json"},
    ]}
    objects = {"数据集": "pipeline_mileage", "objects": {
        "database_schema.json": "s3://excel-assets/pipeline_mileage/database_schema.json",
    }}
    paths = {}
    for name, obj in [("database_schema.json", schema), ("load-stats.json", stats),
                      ("assets-index.json", assets_index), ("minio-objects.json", objects)]:
        p = tmp_path / name
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        paths[name] = str(p)
    return paths


class FakeCur:
    def __init__(self):
        self.executed = []
        self.deleted = []
        self.insert_rows = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if sql.strip().upper().startswith("DELETE FROM"):
            self.deleted.append(sql)

    def executemany(self, sql, seq):
        self.executed.append((sql, len(seq)))
        self.insert_rows.append((sql, list(seq)))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    def __init__(self):
        self.cursor_ = FakeCur()

    def cursor(self):
        return self.cursor_

    def commit(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_save_creates_tables_and_inserts(tmp_path, monkeypatch):
    paths = _inputs(tmp_path)
    conn = FakeConn()
    monkeypatch.setattr(save_relationships.db_utils, "connect", lambda params: conn)

    counts = save_relationships.save(
        paths["database_schema.json"], paths["load-stats.json"],
        paths["assets-index.json"], paths["minio-objects.json"],
        "5e6f7a8b9c0d1e2f", {"database": "excel_qa", "host": "h"})

    assert counts == {"asset_datasets": 1, "asset_tables": 1, "asset_files": 1, "asset_chunks": 1}

    # 建表语句包含四张表
    creates = " ".join(s for s, _ in conn.cursor_.executed if "CREATE TABLE" in s)
    for t in ["asset_datasets", "asset_tables", "asset_files", "asset_chunks"]:
        assert t in creates

    # 先删后插：DELETE 使用 dataset_id 过滤
    assert len(conn.cursor_.deleted) == 4
    assert all("dataset_id = %s" in s for s in conn.cursor_.deleted)

    # DELETE 参数必须是原始 uuid（数字开头 uuid 不得 normalize 成 ds_ 前缀）
    delete_params = [p for s, p in conn.cursor_.executed
                     if s.strip().upper().startswith("DELETE FROM")]
    assert delete_params and all(p == ("5e6f7a8b9c0d1e2f",) for p in delete_params)

    # 行数来自 load-stats
    inserts = [s for s, n in conn.cursor_.executed if s.startswith("INSERT")]
    assert len(inserts) == 4


def test_save_duplicate_run_no_duplicates(tmp_path, monkeypatch):
    """重跑仍为单事务先删后插，记录数不变。"""
    paths = _inputs(tmp_path)
    conn = FakeConn()
    monkeypatch.setattr(save_relationships.db_utils, "connect", lambda params: conn)
    for _ in range(2):
        save_relationships.save(
            paths["database_schema.json"], paths["load-stats.json"],
            paths["assets-index.json"], paths["minio-objects.json"],
            "5e6f7a8b9c0d1e2f", {"database": "excel_qa", "host": "h"})
    deletes = conn.cursor_.deleted
    assert len(deletes) == 8  # 每轮 4 次 DELETE


def test_save_writes_uuid_dataset_id_and_chinese_name(tmp_path, monkeypatch):
    """asset_datasets 写入 dataset_id=uuid + dataset_name=中文名 + source_file=文件名。"""
    paths = _inputs(tmp_path)
    conn = FakeConn()
    monkeypatch.setattr(save_relationships.db_utils, "connect", lambda params: conn)

    save_relationships.save(
        paths["database_schema.json"], paths["load-stats.json"],
        paths["assets-index.json"], paths["minio-objects.json"],
        "5e6f7a8b9c0d1e2f", {"database": "excel_qa", "host": "h"},
        dataset_name="管道里程")

    ds_rows = [(sql, rows) for sql, rows in conn.cursor_.insert_rows
               if "asset_datasets" in sql]
    assert len(ds_rows) == 1
    # (dataset_id=uuid, dataset_name=中文名, source_file=assets-index 来源Excel)
    assert ds_rows[0][1] == [("5e6f7a8b9c0d1e2f", "管道里程", "", "")]


def test_asset_datasets_has_is_active_and_md5_columns():
    """同名版本管理：asset_datasets 建表含 file_md5/is_active/inactive_reason（老表幂等迁移）。"""
    import hashlib
    from scripts import save_relationships
    ddl = save_relationships.DDL
    ds_ddl = next(d for d in ddl if "asset_datasets" in d)
    assert "file_md5 TEXT DEFAULT ''" in ds_ddl
    assert "is_active BOOLEAN DEFAULT TRUE" in ds_ddl
    assert "inactive_reason TEXT DEFAULT ''" in ds_ddl
    assert "ADD COLUMN IF NOT EXISTS file_md5" in "\n".join(ddl), "老表需幂等迁移"
