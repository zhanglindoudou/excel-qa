# -*- coding: utf-8 -*-
"""人工问答知识保存测试（mock 全部外部依赖）"""
import json

import psycopg
import pytest

from app import ask_service


def _fake_task_record(answer_sql="SELECT SUM(gdp) FROM gdp_summary",
                      dataset_id="ds1"):
    return {
        "kind": "ask", "question": "北京GDP是多少", "dataset": None,
        "artifacts": {"sql": answer_sql, "dataset_id": dataset_id,
                      "tables": ["gdp_summary"], "source_excel": "x.xlsx",
                      "topic": "总览"},
    }


class _FakeCursor:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeConn:
    def __init__(self):
        self.cur = _FakeCursor()

    def cursor(self):
        return self.cur

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeStore:
    def __init__(self, rec):
        self.rec = rec

    def get(self, task_id):
        return self.rec


def _install_mocks(monkeypatch, conn=None):
    """patch db_utils 三件套 + psycopg.connect + TaskStore 无关。

    save_knowledge 内 `import psycopg` 取到 sys.modules 中的同一模块，
    直接 patch 模块属性即可生效。
    """
    from scripts import db_utils
    monkeypatch.setattr(db_utils, "postgres_params", lambda a={}: {})
    monkeypatch.setattr(db_utils, "embedding_params",
                        lambda a={}: {"url": "http://e", "model": "m", "dim": 768})
    monkeypatch.setattr(db_utils, "call_embedding",
                        lambda text, url, model: [0.1] * 768)
    monkeypatch.setattr(psycopg, "connect",
                        lambda **kw: conn or _FakeConn())


def test_save_knowledge_inserts_row_with_answer_sql(monkeypatch):
    """成功路径：INSERT 带 answer_sql/raw/topic，ON CONFLICT DO UPDATE。"""
    conn = _FakeConn()
    _install_mocks(monkeypatch, conn)
    store = _FakeStore(_fake_task_record())
    result = ask_service.save_knowledge("t1", store)
    assert result["saved"] is True
    assert result["topic"] == "北京GDP是多少"
    sql, params = conn.cur.calls[-1]
    assert "INSERT INTO public.asset_chunk_vectors" in sql
    assert "ON CONFLICT (dataset_id, topic, chunk_id) DO UPDATE" in sql
    assert "answer_sql = EXCLUDED.answer_sql" in sql
    # 参数顺序: dataset_id, topic, chunk_id, content, embedding,
    #          tables, files, source_excel, answer_sql, raw
    assert params[0] == "ds1" and params[1] == "北京GDP是多少"
    assert params[2] == "manual-qa"
    assert params[8] == "SELECT SUM(gdp) FROM gdp_summary"
    raw = json.loads(params[9])
    assert raw["标题"] == "北京GDP是多少"


def test_save_knowledge_missing_sql_raises(monkeypatch):
    """无 sql → ValueError。"""
    _install_mocks(monkeypatch)
    store = _FakeStore(_fake_task_record(answer_sql=""))
    with pytest.raises(ValueError):
        ask_service.save_knowledge("t1", store)


def test_save_knowledge_non_select_sql_rejected(monkeypatch):
    """SQL 含写操作（DROP）→ ValueError（校验拦截）。"""
    _install_mocks(monkeypatch)
    store = _FakeStore(_fake_task_record(answer_sql="DROP TABLE t"))
    with pytest.raises(ValueError):
        ask_service.save_knowledge("t1", store)


def test_save_knowledge_embedding_failure_raises(monkeypatch):
    """embedding 服务异常 → RuntimeError。"""
    from scripts import db_utils
    monkeypatch.setattr(db_utils, "postgres_params", lambda a={}: {})
    monkeypatch.setattr(db_utils, "embedding_params",
                        lambda a={}: {"url": "http://e", "model": "m", "dim": 768})
    monkeypatch.setattr(db_utils, "call_embedding",
                        lambda text, url, model: (_ for _ in ()).throw(
                            RuntimeError("embed 不可用")))
    with pytest.raises(RuntimeError):
        ask_service.save_knowledge("t1", _FakeStore(_fake_task_record()))


def test_knowledge_api_404_and_400(monkeypatch):
    """路由错误映射：任务不存在 404；无 sql 400。"""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.task_store import TaskStore
    monkeypatch.setattr(TaskStore, "get",
                        lambda self, tid: None)
    c = TestClient(app)
    assert c.post("/api/ask/not-exist/knowledge").status_code == 404

    monkeypatch.setattr(TaskStore, "get",
                        lambda self, tid: _fake_task_record(answer_sql=""))
    r = c.post("/api/ask/t1/knowledge")
    assert r.status_code == 400
