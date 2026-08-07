# -*- coding: utf-8 -*-
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import upload_assets


def _make_tree(tmp_path):
    d = tmp_path / "pipeline_mileage"
    (d / "chunks" / "总览").mkdir(parents=True)
    (d / "database_schema.json").write_text("{}", encoding="utf-8")
    (d / "chunks" / "总览" / "chunk.json").write_text("{}", encoding="utf-8")
    return d


def test_upload_creates_bucket_and_maps(tmp_path):
    d = _make_tree(tmp_path)
    client = mock.Mock()
    client.bucket_exists.return_value = False

    mapping = upload_assets.upload(str(d), "pipeline_mileage", "excel-assets",
                                   {"endpoint": "localhost:9000", "access_key": "a", "secret_key": "b"},
                                   client=client)

    client.make_bucket.assert_called_once_with("excel-assets")
    assert client.fput_object.call_count == 2
    # 对象键：<数据集>/<相对路径>（fput_object(bucket, object_name, file)，s3:// 前缀见映射值断言）
    keys = [c.args[1] for c in client.fput_object.call_args_list]
    assert all(k.startswith("pipeline_mileage/") for k in keys)

    assert "database_schema.json" in mapping
    assert mapping["database_schema.json"] == "s3://excel-assets/pipeline_mileage/database_schema.json"
    assert "chunks/总览/chunk.json" in mapping

    objects_path = d / "minio-objects.json"
    assert objects_path.exists()
    assert json.loads(objects_path.read_text(encoding="utf-8"))["数据集"] == "pipeline_mileage"


def test_upload_existing_bucket_skips_create(tmp_path):
    d = _make_tree(tmp_path)
    client = mock.Mock()
    client.bucket_exists.return_value = True
    upload_assets.upload(str(d), "pipeline_mileage", "excel-assets",
                         {"endpoint": "e", "access_key": "a", "secret_key": "b"}, client=client)
    client.make_bucket.assert_not_called()


def test_upload_connection_failure_exits_nonzero(tmp_path, monkeypatch):
    d = _make_tree(tmp_path)
    client = mock.Mock()
    client.bucket_exists.side_effect = Exception("connection refused")
    monkeypatch.setattr(upload_assets, "Minio", lambda *a, **k: client)
    rc = upload_assets.main(["--dataset", "pipeline_mileage", "--assets-dir", str(d),
                             "--endpoint", "localhost:9000"])
    assert rc != 0
