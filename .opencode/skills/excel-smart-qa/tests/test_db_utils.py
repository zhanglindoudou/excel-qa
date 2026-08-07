# -*- coding: utf-8 -*-
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from scripts import db_utils


def test_normalize_lowercase_and_underscore():
    assert db_utils.normalize_dataset_id("Pipeline Mileage") == "pipeline_mileage"


def test_normalize_chinese_and_symbols():
    assert db_utils.normalize_dataset_id("LNG接收站-进口量-预测-年") == "lng_接收站_进口量_预测_年"


def test_normalize_leading_digit_prefix():
    assert db_utils.normalize_dataset_id("2023数据").startswith("ds_")


def test_normalize_length_truncation():
    long_name = "x" * 100
    result = db_utils.normalize_dataset_id(long_name)
    assert len(result) <= 63


def test_qualify_create_sql():
    sql = "CREATE TABLE IF NOT EXISTS 管道里程明细 (\n  省份 VARCHAR(50) NOT NULL PRIMARY KEY\n);"
    out = db_utils.qualify_create_sql(sql, "pipeline_mileage")
    assert '"pipeline_mileage"."管道里程明细"' in out
    assert "CREATE TABLE IF NOT EXISTS" in out


def test_qualify_index_sql():
    out = db_utils.qualify_index_sql(
        "CREATE INDEX IF NOT EXISTS idx_x ON 管道里程明细 (区域);", "pipeline_mileage"
    )
    assert '"pipeline_mileage"."管道里程明细"' in out


def test_postgres_params_cli_priority():
    args = {"database": "excel_qa", "host": "db1", "user": "u1", "password": "p1",
            "port": "5433", "maintenance_db": "postgres"}
    env = {"PGHOST": "envhost", "PGUSER": "envuser", "PGPASSWORD": "envpass"}
    p = db_utils.postgres_params(args, env)
    assert p["host"] == "db1" and p["user"] == "u1" and p["password"] == "p1"


def test_postgres_params_env_fallback():
    args = {}
    env = {"PGHOST": "envhost", "PGUSER": "envuser", "PGPASSWORD": "envpass"}
    p = db_utils.postgres_params(args, env)
    assert p["host"] == "envhost" and p["user"] == "envuser"
    assert p["database"] == "excel_qa" and p["maintenance_db"] == "postgres"


def test_minio_params_env_fallback():
    env = {"MINIO_ENDPOINT": "localhost:9000", "MINIO_ACCESS_KEY": "ak", "MINIO_SECRET_KEY": "sk"}
    m = db_utils.minio_params({}, env)
    assert m == {"endpoint": "localhost:9000", "access_key": "ak", "secret_key": "sk"}
