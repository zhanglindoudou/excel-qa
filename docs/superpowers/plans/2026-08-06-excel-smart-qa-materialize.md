---
change: excel-smart-qa-materialize
design-doc: docs/superpowers/specs/2026-08-06-excel-smart-qa-materialize-design.md
base-ref: 175354eb24fbed0c3614f8272e5b05b49bd734e7
archived-with: 2026-08-08-excel-smart-qa-materialize
---

# excel-smart-qa 数据资产落地（materialize）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 excel-smart-qa 知识资产落地：结构化数据导入 PostgreSQL 独立库 excel_qa（每数据集独立 schema），资产文件上传 MinIO，并保存数据集→表→文件→Chunk 关联关系，供后续向量检索回溯。

**Architecture:** 新增 4 个脚本（db_utils / upload_assets / save_relationships / materialize 编排）+ 扩展 load_to_db.py 增加 `--engine postgres` 分支；SQLite 路径保持现状不动；渲染层零改动。幂等语义：DROP→CREATE→重插（表）、先删后插（元数据）、覆盖（MinIO 对象）。

**Tech Stack:** Python 3.12、psycopg 3（已装 3.3.4）、minio-py（已装 7.2.20）、openpyxl、pytest（已装 9.1.1）。

## Global Constraints

- SQLite 路径完全兼容：`load_to_db.py` 默认 `--engine sqlite`，现有行为（单表、删库重建、同目录输出）不变
- 不动五阶段流水线解析逻辑（parse_excel / merge_analysis2 / render_assets / validate_* 均不修改）
- 渲染层零改动：不向 database-spec.md / database_schema.json / render_assets.py 写入目标库/schema 名
- 幂等：表 `DROP TABLE IF EXISTS → CREATE → 重插`；元数据表 `DELETE WHERE dataset_id → INSERT`；MinIO 对象覆盖上传
- 失败语义：任一表/步骤失败 → 非零退出，已成功数据保留（重跑即修复）
- 连接凭据：CLI 参数优先，环境变量回退（PGHOST/PGPORT/PGUSER/PGPASSWORD、MINIO_ENDPOINT/MINIO_ACCESS_KEY/MINIO_SECRET_KEY）；不做凭据管理平台
- 目标库 `excel_qa`（维护库 `postgres` 自动创建，幂等）；bucket 默认 `excel-assets`（自动创建，幂等）
- dataset_id 规范化：小写、非字母数字转 `_`、截断 63 字节、非法开头前缀 `ds_`
- 测试：新测试放 `.opencode/skills/excel-smart-qa/tests/`，pytest 从 skill 目录运行；mock 连接类测试为主，集成测试默认 skip（`EXCELQA_INTEGRATION=1` 启用）
- 已安装依赖：psycopg 3.3.4、minio 7.2.20（requirements.txt 声明即可，无需新安装）

---

### Task 1: 依赖声明与 db_utils 纯函数（normalize_dataset_id / SQL 重写 / 连接参数解析）✅ 2026-08-07 commit 273a45e review APPROVE

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/requirements.txt`
- Create: `.opencode/skills/excel-smart-qa/scripts/db_utils.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_db_utils.py`

**Interfaces:**
- Produces:
  - `db_utils.normalize_dataset_id(name: str) -> str` — 规范化数据集名为 PostgreSQL schema 标识符
  - `db_utils.qualify_create_sql(create_sql: str, schema: str) -> str` — 将 `CREATE TABLE IF NOT EXISTS <表名>` 重写为 `<schema>.<表名>`（中文表名不加引号会失败，见下方实现处理）
  - `db_utils.qualify_index_sql(stmt: str, schema: str) -> str` — 将 `ON <表名>` 重写为 `ON <schema>.<表名>`
  - `db_utils.postgres_params(args, env=None) -> dict` — 解析连接参数，返回 `{database, maintenance_db, host, port, user, password}`
  - `db_utils.minio_params(args, env=None) -> dict` — 返回 `{endpoint, access_key, secret_key}`

- [x] **Step 1: 写失败测试**

```python
# tests/test_db_utils.py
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
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_db_utils.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'scripts.db_utils'`

- [x] **Step 3: 最小实现**

```python
# scripts/db_utils.py
# -*- coding: utf-8 -*-
"""PostgreSQL/MinIO 落地公共工具：dataset_id 规范化、SQL schema 限定、连接参数解析。"""

import os
import re

import psycopg

MAX_IDENTIFIER_BYTES = 63


def normalize_dataset_id(name):
    """数据集名 → PostgreSQL schema 标识符。

    小写；非字母数字字符转下划线；UTF-8 截断到 63 字节；
    以数字或下划线开头时加 ds_ 前缀。
    """
    s = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]", "_", name.lower())
    # 中文按 UTF-8 字节数截断，避免截断半个字符
    while len(s.encode("utf-8")) > MAX_IDENTIFIER_BYTES:
        s = s[:-1]
    if s[:1].isdigit() or s[:1] == "_":
        s = "ds_" + s
    return s


def _quoted(parts):
    """将 schema.table 各部分用双引号包裹（中文/大写标识符必需）。"""
    return ".".join('"%s"' % p for p in parts)


def qualify_create_sql(create_sql, schema):
    """把 CREATE TABLE IF NOT EXISTS <表名> 重写为 <schema>.<表名>。

    表名为第一个 CREATE TABLE 语句后的裸标识符（不跨行）。
    """
    m = re.search(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([^\s(]+)", create_sql, re.IGNORECASE)
    if not m:
        raise ValueError(f"无法解析 create_sql 表名: {create_sql[:80]}")
    table = m.group(1)
    qualified = _quoted([schema, table])
    return create_sql.replace(m.group(0), f"CREATE TABLE IF NOT EXISTS {qualified}", 1)


def qualify_index_sql(stmt, schema):
    """把索引语句中的 ON <表名> 重写为 ON <schema>.<表名>。"""
    m = re.search(r"\bON\s+([^\s(]+)", stmt, re.IGNORECASE)
    if not m:
        raise ValueError(f"无法解析索引语句表名: {stmt[:80]}")
    table = m.group(1)
    return stmt.replace(m.group(0), f"ON {_quoted([schema, table])}", 1)


def _get(args, name, default):
    """argparse.Namespace 与 dict 兼容读取（CLI 参数可能以任一种形态传入）。"""
    if isinstance(args, dict):
        return args.get(name) or default
    return getattr(args, name, None) or default


def postgres_params(args, env=None):
    """CLI 参数优先，环境变量回退。args 为 argparse.Namespace 或 dict。"""
    env = env or os.environ
    return {
        "database": _get(args, "database", None) or "excel_qa",
        "maintenance_db": _get(args, "maintenance_db", None) or "postgres",
        "host": _get(args, "host", None) or env.get("PGHOST", "localhost"),
        "port": _get(args, "port", None) or env.get("PGPORT", "5432"),
        "user": _get(args, "user", None) or env.get("PGUSER", "postgres"),
        "password": _get(args, "password", None) or env.get("PGPASSWORD", ""),
    }


def minio_params(args, env=None):
    env = env or os.environ
    return {
        "endpoint": _get(args, "endpoint", None) or env.get("MINIO_ENDPOINT", "localhost:9000"),
        "access_key": _get(args, "access_key", None) or env.get("MINIO_ACCESS_KEY", ""),
        "secret_key": _get(args, "secret_key", None) or env.get("MINIO_SECRET_KEY", ""),
    }


def connect(params):
    """连接目标库（excel_qa 或指定 database）。"""
    return psycopg.connect(
        dbname=params["database"], host=params["host"], port=params["port"],
        user=params["user"], password=params["password"], autocommit=False,
    )


def ensure_database(params):
    """连接维护库，目标库不存在则 CREATE DATABASE（autocommit）。幂等。"""
    with psycopg.connect(
        dbname=params["maintenance_db"], host=params["host"], port=params["port"],
        user=params["user"], password=params["password"], autocommit=True,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (params["database"],))
            if cur.fetchone() is None:
                cur.execute(f'CREATE DATABASE "{params["database"]}"')
```

- [x] **Step 4: 运行测试确认通过**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_db_utils.py -q`
Expected: PASS（8 passed）

- [x] **Step 5: 修改 requirements.txt 并提交**

`.opencode/skills/excel-smart-qa/requirements.txt` 追加两行：

```
psycopg
minio
```

```bash
git add .opencode/skills/excel-smart-qa/requirements.txt .opencode/skills/excel-smart-qa/scripts/db_utils.py .opencode/skills/excel-smart-qa/tests/test_db_utils.py
git commit -m "feat: add db_utils with dataset_id normalization and connection params"
```

---

### Task 2: load_to_db.py 增加 --engine postgres 多表入库分支（D1）✅ 2026-08-07 commit c7e4185 review APPROVE

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/load_to_db.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_load_to_db_postgres.py`

**Interfaces:**
- Consumes: `db_utils.normalize_dataset_id` / `qualify_create_sql` / `qualify_index_sql` / `postgres_params` / `connect` / `ensure_database`
- Produces:
  - `load_to_db.load_postgres(schema_path, excel_path, dataset, params) -> dict` — 多表入库，返回 `{表名: {"inserted": int, "counted": int}}`，并把统计写入 `<schema 所在目录>/load-stats.json`（供 Task 4 消费）
  - 输出格式：`{"数据集": dataset, "tables": {表名: {"inserted": N, "counted": N}}}`

- [x] **Step 1: 写失败测试**

```python
# tests/test_load_to_db_postgres.py
# -*- coding: utf-8 -*-
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import db_utils, load_to_db

TWO_TABLE_SCHEMA = {
    "tables": [
        {
            "表名": "管道里程明细",
            "create_sql": "CREATE TABLE IF NOT EXISTS 管道里程明细 (省份 VARCHAR(50) PRIMARY KEY, 里程 INT);",
            "columns": [
                {"字段名": "省份", "字段类型": "VARCHAR", "源列": "省份"},
                {"字段名": "里程", "字段类型": "INT", "源列": "里程"},
            ],
        },
        {
            "表名": "区域汇总",
            "create_sql": "CREATE TABLE IF NOT EXISTS 区域汇总 (区域 VARCHAR(20) PRIMARY KEY, 合计 INT);",
            "columns": [
                {"字段名": "区域", "字段类型": "VARCHAR", "源列": "区域"},
                {"字段名": "合计", "字段类型": "INT", "源列": "合计"},
            ],
        },
    ],
    "索引语句": ["CREATE INDEX IF NOT EXISTS idx_里程 ON 管道里程明细 (里程);"],
}


class FakeCursor:
    def __init__(self):
        self.calls = []
        self.count_result = 4

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def executemany(self, sql, seq_of_params):
        self.calls.append(("executemany", sql, len(seq_of_params)))

    def fetchone(self):
        return (self.count_result,)


class FakeConn:
    def __init__(self):
        self.cursor_ = FakeCursor()
        self.committed = False

    def cursor(self):
        return self.cursor_

    def commit(self):
        self.committed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_openpyxl_rows():
    rows = [
        ["北京", "10"],
        ["上海", "20"],
        ["北京", "5"],
        ["华东", "30"],
    ]
    import openpyxl
    wb = mock.Mock()
    ws = mock.Mock()
    ws.iter_rows.return_value = rows
    wb.active = ws
    openpyxl.load_workbook = mock.Mock(return_value=wb)
    return ws


def test_load_postgres_multi_table(monkeypatch, tmp_path):
    schema_path = tmp_path / "database_schema.json"
    schema_path.write_text(json.dumps(TWO_TABLE_SCHEMA, ensure_ascii=False), encoding="utf-8")
    excel_path = tmp_path / "data.xlsx"
    excel_path.write_bytes(b"fake")

    _fake_openpyxl_rows()
    conn = FakeConn()

    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)

    stats = load_to_db.load_postgres(str(schema_path), str(excel_path), "pipeline_mileage",
                                     {"database": "excel_qa", "host": "h"})

    assert set(stats["tables"]) == {"管道里程明细", "区域汇总"}
    assert stats["tables"]["管道里程明细"]["inserted"] == stats["tables"]["管道里程明细"]["counted"] == 4
    assert stats["tables"]["区域汇总"]["inserted"] == 4

    # 建表语句必须 schema 限定
    create_sqls = [c[0] for c in conn.cursor_.calls if "CREATE TABLE" in c[0]]
    assert any('"pipeline_mileage"' in s for s in create_sqls)

    # 幂等：每个表 DROP 先于 CREATE（首个执行语句是 CREATE SCHEMA，不是 DROP）
    sqls = [c[0] for c in conn.cursor_.calls]
    drops = [i for i, s in enumerate(sqls) if s.strip().upper().startswith("DROP TABLE IF EXISTS")]
    creates = [i for i, s in enumerate(sqls) if "CREATE TABLE" in s]
    assert len(drops) == 2 and len(creates) == 2
    assert all(d < c for d, c in zip(drops, creates))

    # load-stats.json 落盘
    stats_path = tmp_path / "load-stats.json"
    assert stats_path.exists()


def test_load_postgres_sqlite_unchanged(monkeypatch, tmp_path):
    """sqlite 分支必须保持原有调用形状（load 函数存在、单表限制保留）。"""
    assert hasattr(load_to_db, "load")
    assert hasattr(load_to_db, "DATA_START_ROW") and load_to_db.DATA_START_ROW == 5
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_load_to_db_postgres.py -q`
Expected: FAIL — `AttributeError: module 'scripts.load_to_db' has no attribute 'load_postgres'`

- [x] **Step 3: 实现 load_postgres 并接入 argparse**

在 `scripts/load_to_db.py` 中追加：

```python
from scripts import db_utils


def _read_excel_rows(excel_path):
    """读 Excel 数据行（表头在第 4 行，数据从第 5 行起）。"""
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    ws = wb.active
    return [r for r in ws.iter_rows(min_row=DATA_START_ROW, values_only=True)
            if any(v is not None for v in r)]


def load_postgres(schema_path, excel_path, dataset, params):
    """多表入库 PostgreSQL：DROP→CREATE→索引→INSERT→回读统计。返回统计 dict。"""
    schema = common.load_json(schema_path)
    schema_name = db_utils.normalize_dataset_id(dataset)
    db_utils.ensure_database(params)

    rows = _read_excel_rows(excel_path)
    stats = {"数据集": dataset, "tables": {}}

    with db_utils.connect(params) as conn, conn.cursor() as cur:
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"')
        for table in schema["tables"]:
            table_name = table["表名"]
            create_sql = db_utils.qualify_create_sql(table["create_sql"], schema_name)
            cur.execute(f'DROP TABLE IF EXISTS "{schema_name}"."{table_name}"')
            cur.execute(create_sql)
            for stmt in schema.get("索引语句", []):
                cur.execute(db_utils.qualify_index_sql(stmt, schema_name))

            field_order = [c["字段名"] for c in table["columns"]]
            excel_cols = [c["源列"] for c in table["columns"]]
            field_map = {c["源列"]: (c["字段名"], c["字段类型"]) for c in table["columns"]}
            batches = []
            for r in rows:
                adapted = []
                for src, field in zip(excel_cols, field_order):
                    fname, ftype = field_map[src]
                    adapted.append(_adapt_value(r[excel_cols.index(src)], fname, ftype))
                batches.append(adapted)
            if batches:
                placeholders = ",".join(["%s"] * len(batches[0]))
                cur.executemany(
                    f'INSERT INTO "{schema_name}"."{table_name}" ({",".join(field_order)}) VALUES ({placeholders})',
                    batches,
                )
            cur.execute(f'SELECT COUNT(*) FROM "{schema_name}"."{table_name}"')
            counted = cur.fetchone()[0]
            stats["tables"][table_name] = {"inserted": len(batches), "counted": counted}
            print(f"  表: {table_name}  写入 {len(batches)} 行 / 回读 {counted} 行")
        conn.commit()

    stats_path = os.path.join(os.path.dirname(schema_path), "load-stats.json")
    common.save_json(stats, stats_path)
    print(f"入库完成: {params['database']}.{schema_name}  {len(schema['tables'])} 张表")
    return stats
```

修改 `main()` 增加参数与分支：

```python
def main(argv=None):
    ap = argparse.ArgumentParser(description="Excel 按 database_schema.json 入库 SQLite/PostgreSQL")
    ap.add_argument("--schema", required=True, help="database_schema.json 路径")
    ap.add_argument("--excel", required=True, help="Excel 文件路径")
    ap.add_argument("--db", help="SQLite 输出文件路径（--engine sqlite 时必填）")
    ap.add_argument("--engine", choices=["sqlite", "postgres"], default="sqlite")
    ap.add_argument("--dataset", help="数据集名（--engine postgres 时必填）")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--maintenance-db", help="PostgreSQL 维护库（默认 postgres）")
    ap.add_argument("--host", help="PostgreSQL host（默认 PGHOST 或 localhost）")
    ap.add_argument("--port", help="PostgreSQL port（默认 PGPORT 或 5432）")
    ap.add_argument("--user", help="PostgreSQL user（默认 PGUSER 或 postgres）")
    ap.add_argument("--password", help="PostgreSQL password（默认 PGPASSWORD）")
    args = ap.parse_args(argv)
    if args.engine == "postgres":
        if not args.dataset:
            ap.error("--engine postgres 需要 --dataset")
        params = db_utils.postgres_params(args)
        load_postgres(args.schema, args.excel, args.dataset, params)
    else:
        if not args.db:
            ap.error("--engine sqlite 需要 --db")
        load(args.schema, args.excel, args.db)
    return 0
```

- [x] **Step 4: 运行测试确认通过 + 既有 SQLite 测试无回归**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_load_to_db_postgres.py tests/test_load_to_db.py -q`
Expected: PASS（新测试 2 passed + 既有 test_load_to_db.py 全过）

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/load_to_db.py .opencode/skills/excel-smart-qa/tests/test_load_to_db_postgres.py
git commit -m "feat: add postgres engine to load_to_db with multi-table idempotent load"
```

---

### Task 3: MinIO 上传 upload_assets.py（D2）✅ 2026-08-07 commit fdb0836 review APPROVE

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/upload_assets.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_upload_assets.py`

**Interfaces:**
- Consumes: `db_utils.minio_params`
- Produces:
  - `upload_assets.upload(dataset_dir, dataset, bucket, params) -> dict` — 返回 `{相对路径: "s3://<bucket>/<数据集>/<相对路径>"}`，写入 `<dataset_dir>/minio-objects.json`
  - `upload_assets.main(argv=None) -> int`

- [x] **Step 1: 写失败测试**

```python
# tests/test_upload_assets.py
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
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_upload_assets.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'scripts.upload_assets'`

- [x] **Step 3: 最小实现**

```python
# scripts/upload_assets.py
# -*- coding: utf-8 -*-
"""上传数据集资产目录到 MinIO，输出对象映射到 minio-objects.json。"""

import argparse
import os
import sys

from minio import Minio

from scripts import common
from scripts.db_utils import minio_params


def upload(dataset_dir, dataset, bucket, params, client=None):
    """递归上传 dataset_dir 下全部文件到 bucket/<数据集>/<相对路径>。返回映射。"""
    if client is None:
        client = Minio(params["endpoint"], access_key=params["access_key"],
                       secret_key=params["secret_key"], secure=False)
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)

    mapping = {}
    for root, _dirs, files in os.walk(dataset_dir):
        for fname in sorted(files):
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, dataset_dir).replace(os.sep, "/")
            object_name = f"{dataset}/{rel}"
            client.fput_object(bucket, object_name, full)
            mapping[rel] = f"s3://{bucket}/{object_name}"
            print(f"  [上传] {rel}")

    out = {"数据集": dataset, "bucket": bucket, "objects": mapping}
    common.save_json(out, os.path.join(dataset_dir, "minio-objects.json"))
    print(f"上传完成: {len(mapping)} 个对象 → s3://{bucket}/{dataset}/")
    return mapping


def main(argv=None):
    ap = argparse.ArgumentParser(description="上传数据集资产到 MinIO")
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--assets-dir", help="资产目录（默认 data/knowledge-assets/<数据集名>）")
    ap.add_argument("--bucket", default="excel-assets")
    ap.add_argument("--endpoint")
    ap.add_argument("--access-key")
    ap.add_argument("--secret-key")
    args = ap.parse_args(argv)
    assets_dir = args.assets_dir or os.path.join("data", "knowledge-assets", args.dataset)
    if not os.path.isdir(assets_dir):
        print(f"错误: 资产目录不存在: {assets_dir}", file=sys.stderr)
        return 1
    try:
        upload(assets_dir, args.dataset, args.bucket, minio_params(args))
    except Exception as exc:  # 连接/上传失败 → 非零退出
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [x] **Step 4: 运行测试确认通过**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_upload_assets.py -q`
Expected: PASS（3 passed）

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/upload_assets.py .opencode/skills/excel-smart-qa/tests/test_upload_assets.py
git commit -m "feat: add upload_assets script with idempotent MinIO upload"
```

---

### Task 4: 关联关系元数据表 save_relationships.py（D3）✅ 2026-08-07 commit 935324f review APPROVE

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/save_relationships.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_save_relationships.py`

**Interfaces:**
- Consumes: `db_utils.connect` / `postgres_params`；输入文件 `database_schema.json`、`load-stats.json`（Task 2 产出）、`assets-index.json`、`minio-objects.json`（Task 3 产出）
- Produces:
  - `save_relationships.save(schema_path, stats_path, assets_index_path, objects_path, dataset, params) -> dict` — 单事务先删后插四张元数据表，返回每表写入数
  - 建表（CREATE TABLE IF NOT EXISTS，public schema）：`asset_datasets(dataset_id TEXT PK, dataset_name TEXT, source_file TEXT, created_at TIMESTAMPTZ DEFAULT now())`、`asset_tables(dataset_id TEXT, table_name TEXT, row_count INT, PRIMARY KEY(dataset_id, table_name))`、`asset_files(dataset_id TEXT, rel_path TEXT, object_key TEXT, file_type TEXT, PRIMARY KEY(dataset_id, rel_path))`、`asset_chunks(dataset_id TEXT, topic TEXT, chunk_file TEXT, chunk_count INT, PRIMARY KEY(dataset_id, topic))`

- [x] **Step 1: 写失败测试**

```python
# tests/test_save_relationships.py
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

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if sql.strip().upper().startswith("DELETE FROM"):
            self.deleted.append(sql)

    def executemany(self, sql, seq):
        self.executed.append((sql, len(seq)))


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
        "pipeline_mileage", {"database": "excel_qa", "host": "h"})

    assert counts == {"asset_datasets": 1, "asset_tables": 1, "asset_files": 1, "asset_chunks": 1}

    # 建表语句包含四张表
    creates = " ".join(s for s, _ in conn.cursor_.executed if "CREATE TABLE" in s)
    for t in ["asset_datasets", "asset_tables", "asset_files", "asset_chunks"]:
        assert t in creates

    # 先删后插：DELETE 使用 dataset_id 过滤
    assert len(conn.cursor_.deleted) == 4
    assert all("dataset_id = %s" in s for s in conn.cursor_.deleted)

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
            "pipeline_mileage", {"database": "excel_qa", "host": "h"})
    deletes = conn.cursor_.deleted
    assert len(deletes) == 8  # 每轮 4 次 DELETE
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_save_relationships.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'scripts.save_relationships'`

- [x] **Step 3: 最小实现**

```python
# scripts/save_relationships.py
# -*- coding: utf-8 -*-
"""保存 数据集→表→文件→Chunk 关联关系到 excel_qa 公共 schema 元数据表。"""

import argparse
import os
import sys

from scripts import common, db_utils

DDL = [
    """CREATE TABLE IF NOT EXISTS public.asset_datasets (
        dataset_id TEXT PRIMARY KEY,
        dataset_name TEXT NOT NULL,
        source_file TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    """CREATE TABLE IF NOT EXISTS public.asset_tables (
        dataset_id TEXT NOT NULL,
        table_name TEXT NOT NULL,
        row_count INT NOT NULL,
        PRIMARY KEY (dataset_id, table_name)
    )""",
    """CREATE TABLE IF NOT EXISTS public.asset_files (
        dataset_id TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        object_key TEXT,
        file_type TEXT,
        PRIMARY KEY (dataset_id, rel_path)
    )""",
    """CREATE TABLE IF NOT EXISTS public.asset_chunks (
        dataset_id TEXT NOT NULL,
        topic TEXT NOT NULL,
        chunk_file TEXT NOT NULL,
        chunk_count INT NOT NULL DEFAULT 1,
        PRIMARY KEY (dataset_id, topic)
    )""",
]


def save(schema_path, stats_path, assets_index_path, objects_path, dataset, params):
    """单事务先删后插四张元数据表，返回每表写入数。"""
    schema = common.load_json(schema_path)
    stats = common.load_json(stats_path)
    assets_index = common.load_json(assets_index_path)
    objects = common.load_json(objects_path)
    dataset_id = db_utils.normalize_dataset_id(dataset)

    tables = []
    for t in schema["tables"]:
        name = t["表名"]
        row_count = stats.get("tables", {}).get(name, {}).get("counted", 0)
        tables.append((dataset_id, name, row_count))

    files = []
    for rel, obj in objects.get("objects", {}).items():
        ftype = "chunk" if rel.startswith("chunks/") else os.path.splitext(rel)[1].lstrip(".") or "asset"
        files.append((dataset_id, rel, obj, ftype))

    chunks = [(dataset_id, c["topic"], c.get("文件", ""), 1)
              for c in assets_index.get("chunks", [])]

    source_file = assets_index.get("来源Excel", "")
    rows = {
        "asset_datasets": [(dataset_id, dataset, source_file)],
        "asset_tables": tables,
        "asset_files": files,
        "asset_chunks": chunks,
    }
    columns = {
        "asset_datasets": ("dataset_id", "dataset_name", "source_file"),
        "asset_tables": ("dataset_id", "table_name", "row_count"),
        "asset_files": ("dataset_id", "rel_path", "object_key", "file_type"),
        "asset_chunks": ("dataset_id", "topic", "chunk_file", "chunk_count"),
    }

    with db_utils.connect(params) as conn, conn.cursor() as cur:
        for ddl in DDL:
            cur.execute(ddl)
        counts = {}
        for table, vals in rows.items():
            cur.execute(
                f"DELETE FROM public.{table} WHERE dataset_id = %s", (dataset_id,))
            if vals:
                cols = ",".join(columns[table])
                ph = ",".join(["%s"] * len(columns[table]))
                cur.executemany(
                    f"INSERT INTO public.{table} ({cols}) VALUES ({ph})", vals)
            counts[table] = len(vals)
        conn.commit()
    print(f"关联关系已保存: excel_qa 公共 schema  dataset_id={dataset_id}  {counts}")
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description="保存数据集→表→文件→Chunk 关联关系到 excel_qa")
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--assets-dir", help="资产目录（默认 data/knowledge-assets/<数据集名>）")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--maintenance-db")
    ap.add_argument("--host")
    ap.add_argument("--port")
    ap.add_argument("--user")
    ap.add_argument("--password")
    args = ap.parse_args(argv)
    assets_dir = args.assets_dir or os.path.join("data", "knowledge-assets", args.dataset)
    try:
        save(
            os.path.join(assets_dir, "database_schema.json"),
            os.path.join(assets_dir, "load-stats.json"),
            os.path.join(assets_dir, "assets-index.json"),
            os.path.join(assets_dir, "minio-objects.json"),
            args.dataset, db_utils.postgres_params(args))
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [x] **Step 4: 运行测试确认通过**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_save_relationships.py -q`
Expected: PASS（2 passed）

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/save_relationships.py .opencode/skills/excel-smart-qa/tests/test_save_relationships.py
git commit -m "feat: add save_relationships metadata tables with delete-then-insert idempotency"
```

---

### Task 5: 落地入口 materialize.py 编排（D4）✅ 2026-08-07 commit efd0c58 review APPROVE

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/materialize.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_materialize.py`

**Interfaces:**
- Consumes: `load_to_db.load_postgres` / `upload_assets.upload` / `save_relationships.save`
- Produces:
  - `materialize.materialize(dataset, excel, assets_dir, bucket, pg_params, minio_params, only) -> int` — 串行执行所选步骤，任一失败返回非零
  - `materialize.main(argv=None) -> int` — `--only <load|upload|relations>`（可重复或逗号分隔，默认全部）

- [x] **Step 1: 写失败测试**

```python
# tests/test_materialize.py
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
```

- [x] **Step 2: 运行测试确认失败**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_materialize.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'scripts.materialize'`

- [x] **Step 3: 最小实现**

```python
# scripts/materialize.py
# -*- coding: utf-8 -*-
"""落地入口：串行执行 入库→上传→关联关系保存，任一失败非零退出。

用法：
  python -m scripts.materialize --dataset <数据集名> --excel <xlsx>
      [--only load|upload|relations] [连接参数...]
"""

import argparse
import os
import sys

from scripts import common, db_utils, load_to_db, save_relationships, upload_assets


def materialize(dataset, excel, assets_dir, bucket, pg_params, minio_params, only):
    """串行执行所选步骤。only=None 表示全部。返回进程退出码。"""
    steps = ["load", "upload", "relations"] if only is None else only
    schema_path = os.path.join(assets_dir, "database_schema.json")
    try:
        if "load" in steps:
            print("=== 步骤 1/3：PostgreSQL 入库 ===")
            load_to_db.load_postgres(schema_path, excel, dataset, pg_params)
        if "upload" in steps:
            print("=== 步骤 2/3：MinIO 上传 ===")
            upload_assets.upload(assets_dir, dataset, bucket, minio_params)
        if "relations" in steps:
            print("=== 步骤 3/3：关联关系保存 ===")
            save_relationships.save(
                schema_path,
                os.path.join(assets_dir, "load-stats.json"),
                os.path.join(assets_dir, "assets-index.json"),
                os.path.join(assets_dir, "minio-objects.json"),
                dataset, pg_params)
    except Exception as exc:
        print(f"落地失败: {exc}", file=sys.stderr)
        return 1
    print("落地完成。")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="excel-smart-qa 数据资产落地（入库/上传/关联）")
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--excel", required=True)
    ap.add_argument("--assets-dir", help="资产目录（默认 data/knowledge-assets/<数据集名>）")
    ap.add_argument("--bucket", default="excel-assets")
    ap.add_argument("--only", action="append", choices=["load", "upload", "relations"],
                    help="只运行指定步骤（可重复指定，默认全部）")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--maintenance-db")
    ap.add_argument("--host")
    ap.add_argument("--port")
    ap.add_argument("--user")
    ap.add_argument("--password")
    ap.add_argument("--endpoint")
    ap.add_argument("--access-key")
    ap.add_argument("--secret-key")
    args = ap.parse_args(argv)
    assets_dir = args.assets_dir or os.path.join("data", "knowledge-assets", args.dataset)
    only = args.only if args.only else None
    return materialize(args.dataset, args.excel, assets_dir, args.bucket,
                       db_utils.postgres_params(args), db_utils.minio_params(args), only)


if __name__ == "__main__":
    sys.exit(main())
```

- [x] **Step 4: 运行测试确认通过**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_materialize.py -q`
Expected: PASS（3 passed）

- [x] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/materialize.py .opencode/skills/excel-smart-qa/tests/test_materialize.py
git commit -m "feat: add materialize orchestration entry with --only partial rerun"
```

---

### Task 6: 文档更新（SKILL.md 落地阶段 + setup-guide.md 第 3 章）（D4）✅ 2026-08-07 commit 86cd4b7 文档任务轻量核验通过

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/SKILL.md`（"入库"小节后追加"落地阶段"说明）
- Modify: `docs/excel-smart-qa-setup-guide.md`（第 3 章补充实际落地用法）

**Interfaces:**
- Consumes: Task 1-5 的 CLI 用法（load_to_db --engine postgres / upload_assets / save_relationships / materialize）

- [x] **Step 1: SKILL.md 追加落地阶段说明**

在 `.opencode/skills/excel-smart-qa/SKILL.md` 的"入库"小节（约 105-111 行）后追加：

```markdown
### 落地（可选，程序确定性执行，无 LLM）

将知识资产落地到本地环境（PostgreSQL 独立库 excel_qa + MinIO）：

    # 一键落地：入库 → MinIO 上传 → 关联关系保存
    python -m scripts.materialize --dataset <数据集名> --excel <xlsx>

    # 部分重跑
    python -m scripts.materialize --dataset <数据集名> --excel <xlsx> --only load --only upload

    # 单步执行
    python -m scripts.load_to_db --schema data/knowledge-assets/<数据集名>/database_schema.json \
        --excel <xlsx> --engine postgres --dataset <数据集名>
    python -m scripts.upload_assets --dataset <数据集名>
    python -m scripts.save_relationships --dataset <数据集名>

前置条件：PostgreSQL（目标库 excel_qa 自动创建，每数据集独立 schema）与 MinIO（bucket excel-assets 自动创建）。
连接凭据：CLI 参数优先，环境变量回退（PGHOST/PGPORT/PGUSER/PGPASSWORD、MINIO_ENDPOINT/MINIO_ACCESS_KEY/MINIO_SECRET_KEY）。
幂等语义：表 DROP→CREATE→重插，元数据先删后插，MinIO 对象覆盖；重复执行结果一致。
清理：`DROP SCHEMA <dataset_id> CASCADE`（仅显式执行，会级联删除该数据集全部表）。
```

- [x] **Step 2: setup-guide.md 第 3 章更新**

在 `docs/excel-smart-qa-setup-guide.md` 第 3 章（环境适配：PostgreSQL + pgvector + MinIO，约 69 行起）中，将"向量化入库"示例区替换/补充为实际可用落地说明：独立库 excel_qa、抽屉式 schema、四张元数据表（asset_datasets/asset_tables/asset_files/asset_chunks）、凭据来源（CLI/env）、幂等语义、回滚方式（`DROP DATABASE excel_qa` 或 `DROP SCHEMA <dataset_id> CASCADE`）、materialize.py 三模式用法。

- [x] **Step 3: 提交**

```bash
git add .opencode/skills/excel-smart-qa/SKILL.md docs/excel-smart-qa-setup-guide.md
git commit -m "docs: add materialize landing-stage usage to SKILL and setup guide"
```

---

### Task 7: 端到端集成验证 + 回归（5.4 / 6.1 / 6.2）

**Files:**
- Verify only（不新增源码）：`data/knowledge-assets/pipeline_mileage/`（既有资产）、`scripts/*.py`、`tests/`

**Interfaces:**
- Consumes: Task 1-5 全部脚本；真实环境 wenshu-postgres（:5432）、wenshu-minio（:9000）

- [x] **Step 1: 运行全部单元测试确认新增全绿**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/ -q`
Expected: 新增测试全部 PASS。**已知基线**：`test_quality_regression.py` 有 4 个失败（样例资产 `LNG接收站-进口量-预测-年` 未生成，属流水线资产缺失，与本 change 无关）——记录为回归基线，不得归因于本 change。

- [x] **Step 2: 真实环境端到端验证（pipeline_mileage）**

Run:
```bash
cd .opencode/skills/excel-smart-qa
# 1) 入库（真实 wenshu-postgres，独立库 excel_qa 自动创建）
python -m scripts.load_to_db --schema ../../data/knowledge-assets/pipeline_mileage/database_schema.json \
    --excel <pipeline_mileage.xlsx 路径> --engine postgres --dataset pipeline_mileage
# 2) 上传（真实 wenshu-minio）
python -m scripts.upload_assets --dataset pipeline_mileage
# 3) 关联关系
python -m scripts.save_relationships --dataset pipeline_mileage
```
Expected:
- `psql -h <host> -U postgres -d excel_qa -c "SELECT count(*) FROM public.asset_datasets"` → 1 行，无重复
- `SELECT schema_name FROM information_schema.schemata WHERE schema_name='pipeline_mileage'` → 存在
- 每表回读行数 = 写入行数（load 输出比对）
- MinIO：`python -c "from minio import Minio; c=Minio('localhost:9000',access_key=...,secret_key=...,secure=False); print([o.object_name for o in c.list_objects('excel-assets', prefix='pipeline_mileage/')])"` → 对象齐全

- [x] **Step 3: 幂等重跑验证**

Run: 再次执行 Step 2 的三条命令（完全相同）。
Expected: 退出码 0；asset_datasets 仍 1 行；表行数一致；MinIO 对象被覆盖后仍可 HEAD。

- [x] **Step 4: SQLite 路径回归验证**

Run: `cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/test_load_to_db.py tests/test_e2e.py -q`
Expected: 全部 PASS（SQLite 默认路径行为未变）。

- [x] **Step 5: 提交集成验证证据（如有脚本化产物）**

如验证中新增了验证脚本，一并提交；否则仅在工作记录中保存命令输出。无代码改动时跳过本步。

```bash
git add -A
git commit -m "test: materialize e2e verified against wenshu-postgres and wenshu-minio"
```

---

## Self-Review 记录

- **Spec 覆盖**：tasks.md 13 项全部映射（1.1→T1、1.2→T1、2.1-2.4→T2、3.1-3.3→T3、4.1-4.3→T4、5.1→T5、5.2-5.3→T6、5.4/6.1/6.2→T7）；设计文档 D1-D4 与 Spec Patch 两新场景（目标库/schema 不存在自动创建、同名表跨 schema 隔离）由 T2 的 `ensure_database` + `CREATE SCHEMA` + schema 限定实现覆盖。
- **占位符扫描**：无 TBD/TODO；每个任务含可运行测试与完整实现代码。
- **类型一致性**：`load_postgres` 返回 `{"tables": {表名: {"inserted","counted"}}}` 与 Task 4 消费的 `load-stats.json` 格式一致；`upload` 返回映射与 `minio-objects.json` 格式一致；`save` 返回 4 表计数；`materialize` 三步骤调用签名与各模块 Produces 一致。
- **已知基线**：`test_quality_regression.py` 4 个失败源于缺失样例资产（LNG 数据集未生成），非本 change 引入，Task 7 Step 1 记录。

### Task 8: vectorize_chunks.py 增加 --assets-dir 参数（增量，2026-08-08）

**Goal:** `scripts/vectorize_chunks.py` 增加 `--assets-dir` CLI 参数，默认 `data/knowledge-assets/<数据集名>`，与 `materialize.py` 一致；修复硬编码相对路径导致从任意工作目录运行时资产目录解析失败的问题。此修复为独立可用性改动，不影响既有默认行为（从仓库根运行时行为不变）。

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/vectorize_chunks.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_vectorize_chunks.py`

**Constraints:**
- 默认值必须与现状一致：`os.path.join("data", "knowledge-assets", dataset)`（从仓库根运行不回归）
- CLI 参数优先，覆盖默认值；参数名 `--assets-dir`，与 materialize.py 完全一致
- 错误语义不变：目录不存在时仍以非零退出并输出可读错误
- 不修改 vectorize_chunks 的其他行为（embedding、维度、入库逻辑）
- TDD：先写失败测试（显式 --assets-dir 指向真实临时目录可解析），再实现

**Test command:** `python3 -m pytest tests/test_vectorize_chunks.py -q`（从 `.opencode/skills/excel-smart-qa` 运行）

**Steps:**
- [x] **Step 1: 写失败测试**（mock 连接与 embedding；验证 main() 解析 --assets-dir 并传给 vectorize；默认值仍为 data/knowledge-assets/<dataset>）
- [x] **Step 2: 运行测试确认失败**（当前无 --assets-dir 参数 → argparse 报错/解析失败）
- [x] **Step 3: 最小实现**（argparse 增加 --assets-dir，main 传入，assets_dir 解析处优先用参数）
- [x] **Step 4: 运行测试确认通过 + 全量测试无回归**（`python3 -m pytest tests/ -q --ignore=tests/test_e2e.py`，test_quality_regression 4 个预存失败除外）
- [x] **Step 5: 提交**
