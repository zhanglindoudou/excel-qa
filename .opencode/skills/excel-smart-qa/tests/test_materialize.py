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
