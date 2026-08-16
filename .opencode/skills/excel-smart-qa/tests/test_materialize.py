# -*- coding: utf-8 -*-
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import materialize


def test_only_load_runs_load_only(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(materialize.load_to_db, "load_postgres",
                        lambda *a, **k: calls.append("load"))
    monkeypatch.setattr(materialize.upload_assets, "upload",
                        lambda *a, **k: calls.append("upload"))
    monkeypatch.setattr(materialize.save_relationships, "save",
                        lambda *a, **k: calls.append("relations"))

    rc = materialize.materialize(
        dataset="pipeline_mileage", excel=str(tmp_path / "d.xlsx"),
        assets_dir=str(tmp_path), bucket="excel-assets",
        pg_params={"database": "excel_qa", "host": "h"},
        minio_params={"endpoint": "e"}, only=["load"])
    assert rc == 0 and calls == ["load"]


def test_all_steps_serial(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(materialize.load_to_db, "load_postgres",
                        lambda *a, **k: calls.append("load"))
    monkeypatch.setattr(materialize.upload_assets, "upload",
                        lambda *a, **k: calls.append("upload"))
    monkeypatch.setattr(materialize.save_relationships, "save",
                        lambda *a, **k: calls.append("relations"))

    rc = materialize.materialize(
        dataset="pipeline_mileage", excel=str(tmp_path / "d.xlsx"),
        assets_dir=str(tmp_path), bucket="excel-assets",
        pg_params={"database": "excel_qa", "host": "h"},
        minio_params={"endpoint": "e"}, only=None)
    assert rc == 0 and calls == ["load", "upload", "relations"]


def test_failure_stops_and_returns_nonzero(tmp_path, monkeypatch):
    monkeypatch.setattr(materialize.load_to_db, "load_postgres",
                        mock.Mock(side_effect=Exception("db down")))
    rc = materialize.materialize(
        dataset="pipeline_mileage", excel=str(tmp_path / "d.xlsx"),
        assets_dir=str(tmp_path), bucket="excel-assets",
        pg_params={"database": "excel_qa", "host": "h"},
        minio_params={"endpoint": "e"}, only=None)
    assert rc != 0


def test_materialize_passes_uuid_verbatim_and_display_name(tmp_path, monkeypatch):
    """--dataset 传 uuid 必须原样透传（不得 normalize 成 ds_ 前缀）；
    --dataset-name 中文名透传给 load_postgres 与 save_relationships。"""
    calls = []
    monkeypatch.setattr(materialize.load_to_db, "load_postgres",
                        lambda *a, **k: calls.append(("load", a, k)))
    monkeypatch.setattr(materialize.upload_assets, "upload",
                        lambda *a, **k: calls.append(("upload", a, k)))
    monkeypatch.setattr(materialize.save_relationships, "save",
                        lambda *a, **k: calls.append(("relations", a, k)))

    rc = materialize.materialize(
        dataset="5e6f7a8b9c0d1e2f", excel=str(tmp_path / "d.xlsx"),
        assets_dir=str(tmp_path), bucket="excel-assets",
        pg_params={"database": "excel_qa", "host": "h"},
        minio_params={"endpoint": "e"}, only=None,
        dataset_name="管道里程")
    assert rc == 0 and [c[0] for c in calls] == ["load", "upload", "relations"]

    load_call = next(c for c in calls if c[0] == "load")
    assert load_call[1][2] == "5e6f7a8b9c0d1e2f"            # uuid 原样（不 normalize）
    assert load_call[2] == {"dataset_name": "管道里程"}
    upload_call = next(c for c in calls if c[0] == "upload")
    assert upload_call[1][1] == "5e6f7a8b9c0d1e2f"          # uuid 原样
    rel_call = next(c for c in calls if c[0] == "relations")
    assert rel_call[1][4] == "5e6f7a8b9c0d1e2f"             # uuid 原样
    assert rel_call[2] == {"dataset_name": "管道里程", "excel_path": str(tmp_path / "d.xlsx")}
