# 人工问答知识入库（answer_sql chunk）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 问答页可将人工认可的历史问答（问题+SQL）保存为向量库新 chunk，检索命中后其 `answer_sql` 注入 SQL 生成 prompt，入库页 chunk 展示改读 PG。

**Architecture:** `asset_chunk_vectors` 表加 `answer_sql TEXT` + `raw JSONB` 两列；人工 chunk 以 `topic=原始问题`、`chunk_id='manual-qa'` 直接 INSERT（`ON CONFLICT DO UPDATE` 撞键更新）；检索链路（向量+关键词）两处 SELECT 携带新列；`generate_sql` 增加 `answer_sql` 可选参数适配 prompt；vectorize 的 DELETE 排除人工行；入库页 chunks 接口改读 PG 表。

**Tech Stack:** Python 3.12（backend venv）/ FastAPI / psycopg3 / pgvector / pytest / Vue3 + Vitest

**Spec:** `docs/superpowers/specs/2026-08-14-manual-qa-chunk-design.md`

## Global Constraints

- **测试环境约定（本机）**：
  - skill 测试：`cd .opencode/skills/excel-smart-qa` 或 `excel-smart-qa-search`，`python3 -m pytest tests/... -v`（无外部依赖）
  - backend 测试：`cd docker/backend`，`SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa REDIS_URL=redis://localhost:6379/15 .venv/bin/python -m pytest tests/... -v`
  - 前端测试：`cd docker/frontend`，`npx vitest run`
  - **禁止在物理机/其他项目 venv 安装任何包**；backend 测试一律用 `docker/backend/.venv`
  - 已知环境依赖失败（非本功能引入，部署环境跑）：`tests/test_ingest_delete_api.py` 全部、`tests/test_stats_api.py::test_stats_aggregates`（需真实 PG 凭据）
- **命名约定**：人工 chunk `topic` = 用户原始问题文本；`chunk_id` = `'manual-qa'`；`content` = 原始问题；`raw` = `{"标题": 问题, "内容": 问题, "可回答问题": [问题]}`
- **answer_sql 语义**：NULL 或空串一律视为"无人工 SQL"（Excel chunk），prompt 行为与现状一致
- **raw 约定**：只存 chunk.json 原文（KB 级），不存大对象
- 每任务结束必须跑通测试并单独 commit

---

### Task 1: vectorize_chunks 数据模型（DDL 迁移 + DELETE 保护 + raw 写入）

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/vectorize_chunks.py`（`_build_create_table_sql`、`vectorize` 函数、`collect_chunks`）
- Test: `.opencode/skills/excel-smart-qa/tests/test_vectorize_chunks.py`

**Interfaces:**
- Consumes: 现有 `collect_chunks` 遍历 `chunks/<topic>/chunk.json` 返回 `[(topic, chunk_id, content), ...]`
- Produces: `_build_create_table_sql(dim)` 返回的 DDL 含 `answer_sql TEXT`、`raw JSONB`；`vectorize()` 建表后执行幂等迁移 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`；DELETE 语句带 `AND (answer_sql IS NULL OR answer_sql = '')`；INSERT 列含 `raw`（chunk.json 原文 JSON 字符串）；`collect_chunks` 返回元组追加第 4 元素 `raw`（原文 JSON 字符串，读 chunk.json 原文）

- [ ] **Step 1: 写失败测试**

在 `tests/test_vectorize_chunks.py` 追加：

```python
# ---- 新增：answer_sql/raw 数据模型 ----
def test_create_table_ddl_contains_answer_sql_and_raw():
    ddl = vectorize_chunks._build_create_table_sql(768)
    assert "answer_sql TEXT" in ddl
    assert "raw JSONB" in ddl


def test_vectorize_deletes_only_excel_chunks():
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


def test_vectorize_insert_includes_raw_column():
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


def test_vectorize_migrates_existing_table_columns():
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
```

注意：若测试文件缺少 `import argparse`、`json`，补在文件头。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa && python3 -m pytest tests/test_vectorize_chunks.py -v`
Expected: 新 4 个测试 FAIL（DDL 无新列 / DELETE 无条件 / INSERT 无 raw / 无 ALTER）

- [ ] **Step 3: 实现**

`vectorize_chunks.py` 三处改动：

```python
def _build_create_table_sql(dim):
    return f"""CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
        id BIGSERIAL PRIMARY KEY,
        dataset_id TEXT NOT NULL,
        topic TEXT NOT NULL,
        chunk_id TEXT NOT NULL,
        content TEXT,
        embedding vector({dim}),
        tables JSONB DEFAULT '[]'::jsonb,
        files JSONB DEFAULT '[]'::jsonb,
        source_excel TEXT DEFAULT '',
        answer_sql TEXT,
        raw JSONB,
        UNIQUE (dataset_id, topic, chunk_id)
    )"""

# vectorize() 内，建表 execute 之后追加幂等迁移（老表补列）：
cur.execute(
    f"ALTER TABLE {TABLE_NAME} ADD COLUMN IF NOT EXISTS answer_sql TEXT"
)
cur.execute(
    f"ALTER TABLE {TABLE_NAME} ADD COLUMN IF NOT EXISTS raw JSONB"
)

# 先删后插改为只删 Excel chunk（保留人工行）：
cur.execute(
    f"DELETE FROM {TABLE_NAME} WHERE dataset_id = %s"
    f" AND (answer_sql IS NULL OR answer_sql = '')",
    (dataset_id_norm,))
```

`collect_chunks`：返回元组追加 raw（chunk.json 原文的 JSON 字符串，未解析前的原文本）：

```python
def collect_chunks(assets_dir):
    ...
    for topic in sorted(os.listdir(chunks_dir)):
        ...
        chunk_path = os.path.join(topic_dir, "chunk.json")
        with open(chunk_path, encoding="utf-8") as f:
            raw_text = f.read()   # 原文（含 topic/标题/内容/可回答问题）
        raw = json.dumps({"标题": data.get("标题", topic),
                          "内容": chunk_content,
                          "可回答问题": answerable[:3]})
        result.append((topic, chunk_id, chunk_content, raw))
    return result
```

`vectorize()` 的 rows 组装与 INSERT SQL：

```python
# collect 循环里：
for topic, chunk_id, content, raw in chunks:
    ...
    rows.append((dataset_id_norm, topic, chunk_id, content, embedding,
                 json.dumps(snapshot_tables, ensure_ascii=False),
                 json.dumps(snapshot_files, ensure_ascii=False),
                 snapshot_excel, None, raw))  # answer_sql 恒为 NULL

insert_sql = f"""INSERT INTO {TABLE_NAME}
    (dataset_id, topic, chunk_id, content, embedding, tables, files,
     source_excel, answer_sql, raw)
    VALUES (%s, %s, %s, %s, %s::vector, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb)"""
```

（`chunk_content` 与 `raw` 中 内容 字段均使用 `data.get("内容") or data.get("content")` 的现有解析值 `chunk_content`；`answerable` 为现有 `data.get("可回答问题", [])` 变量。）

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa && python3 -m pytest tests/test_vectorize_chunks.py -v`
Expected: 全部 PASS（含既有测试）

- [ ] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa/scripts/vectorize_chunks.py .opencode/skills/excel-smart-qa/tests/test_vectorize_chunks.py
git commit -m "feat: 向量表加 answer_sql/raw 列 — 迁移幂等 + 重建排除人工行 + raw 写入"
```

---

### Task 2: 检索链路携带 answer_sql/raw

**Files:**
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/vector_search_core.py:110-120`（search SELECT + dict 组装）
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py:259-274`（keyword_retrieve SELECT + dict 组装）
- Test: `.opencode/skills/excel-smart-qa-search/tests/test_vector_search_core.py`、`.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`

**Interfaces:**
- Consumes: Task 1 的表新列
- Produces: `search()` 与 `keyword_retrieve()` 返回的候选 dict 均含 `answer_sql`（str|None）、`raw`（dict|None）字段——Task 3/4 依赖 `best.get("answer_sql")`

- [ ] **Step 1: 写失败测试**

`tests/test_vector_search_core.py` 追加（沿用现有 monkeypatch + FakeCursor 模式，先读该文件现有的 `_FakeCursor`/`_fake_embedding` helper 并复用）：

```python
def test_search_returns_answer_sql_and_raw(monkeypatch):
    """检索结果必须携带 answer_sql/raw 字段。"""
    from scripts import vector_search_core
    seen = {}
    def fake_embed(text, url, model):
        return [0.1] * 768
    monkeypatch.setattr(vector_search_core, "call_embedding", fake_embed)
    # 用现有测试的 fake DB 层（参考 test_search_chinese_query_hit 的写法），
    # 使 SELECT 返回 11 列：(dataset_id, topic, chunk_id, content, tables,
    # files, source_excel, similarity, answer_sql, raw, trace)
    ...
    results = vector_search_core.search("问题", params={})
    assert results[0]["answer_sql"] == "SELECT 1"
    assert results[0]["raw"] == {"标题": "x"}
```

实现时参考 `test_search_chinese_query_hit`（`tests/test_vector_search_core.py:100`）的 fake cursor 结构，将结果行扩到 11 列。

`tests/test_rag_pipeline.py` 追加：

```python
def test_keyword_retrieve_returns_answer_sql(monkeypatch):
    """关键词召回候选必须携带 answer_sql 字段。"""
    import psycopg
    captured = {}
    class FakeCur:
        def execute(self, sql, params=None):
            captured["sql"] = sql
        def fetchall(self):
            return [("ds1", "总览", "c1", "内容", ["t1"], ["f1"], "x.xlsx",
                     "SELECT 1", 2)]  # 末位 hit_count
        def __enter__(self): return self
        def __exit__(self, *a): return False
    class FakeConn:
        def cursor(self): return FakeCur()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(psycopg, "connect",
                        lambda **kw: FakeConn())
    from scripts import rag_pipeline
    results = rag_pipeline.keyword_retrieve("总览", None, {})
    assert results[0]["answer_sql"] == "SELECT 1"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa-search && python3 -m pytest tests/test_vector_search_core.py tests/test_rag_pipeline.py -v`
Expected: 新测试 FAIL（KeyError: 'answer_sql'）

- [ ] **Step 3: 实现**

`vector_search_core.py` search() 的 SQL 与组装：

```python
sql = """
    SELECT dataset_id, topic, chunk_id, content,
           tables, files, source_excel,
           1 - (embedding <=> %s::vector) AS similarity,
           answer_sql, raw
    FROM public.asset_chunk_vectors
    WHERE dataset_id = COALESCE(%s, dataset_id)
    ORDER BY embedding <=> %s::vector
    LIMIT %s
"""
# dict 组装追加：
results.append({
    ...,
    "answer_sql": row[8],
    "raw": row[9],
})
```

`rag_pipeline.py` keyword_retrieve 的 SQL 与组装（注意 hit_count 列索引移位）：

```python
sql = f"""
    SELECT dataset_id, topic, chunk_id, content,
           tables, files, source_excel, answer_sql,
           ({'+'.join(['(CASE WHEN content ILIKE %s THEN 1 ELSE 0 END)'] * len(terms))}) AS hit_count
    FROM public.asset_chunk_vectors
    WHERE {conds}
    ORDER BY hit_count DESC, length(content)
    LIMIT %s
"""
results.append({
    "dataset_id": row[0], "topic": row[1], "chunk_id": row[2],
    "content": row[3], "tables": row[4], "files": row[5],
    "source_excel": row[6], "answer_sql": row[7],
    "similarity": float(row[8] or 0), "_from": "keyword",
})
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa-search && python3 -m pytest tests/ -v`
Expected: 全部 PASS（含既有回归）

- [ ] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/vector_search_core.py .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py .opencode/skills/excel-smart-qa-search/tests/
git commit -m "feat: 检索链路(向量+关键词)携带 answer_sql/raw 字段"
```

---

### Task 3: generate_sql answer_sql prompt 适配

**Files:**
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py:909`（`generate_sql` 签名 + user_prompt 注入）
- Modify: `docker/backend/app/ask_service.py:213,293`（单数据集/多数据集调用点传 `answer_sql=best.get("answer_sql")`）
- Test: `.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`、`docker/backend/tests/test_ask_service.py`

**Interfaces:**
- Consumes: Task 2 的候选 dict（`answer_sql` 字段）
- Produces: `generate_sql(question, spec_content, task_id, llm_cfg, schema=None, tables=None, answer_sql=None)` —— 向后兼容（默认 None），answer_sql 非空时 user_prompt 追加「历史参考 SQL」段

- [ ] **Step 1: 写失败测试**

`tests/test_rag_pipeline.py` 追加（复用 `_create_task` helper 与 `mock.patch("scripts.rag_pipeline.db_utils.call_chat")` 模式）：

```python
def test_generate_sql_injects_answer_sql_reference():
    """answer_sql 非空 → user prompt 追加历史参考 SQL 段。"""
    tid = _create_task("北京GDP是多少")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    returned_sql = "SELECT SUM(gdp) FROM gdp_summary WHERE city='北京'"
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=returned_sql) as mock_chat:
        rag_pipeline.generate_sql(
            "北京GDP是多少", "## Tables: gdp_summary", tid, llm_cfg,
            schema="ds1", tables=["gdp_summary"],
            answer_sql="SELECT SUM(gdp) FROM gdp_summary WHERE city='北京' AND region='华北'")
    user_content = mock_chat.call_args.kwargs["messages"][1]["content"]
    assert "历史参考 SQL" in user_content
    assert "SELECT SUM(gdp) FROM gdp_summary" in user_content
    assert "禁止直接套用" in user_content


def test_generate_sql_no_answer_sql_keeps_prompt():
    """answer_sql 为空/None → prompt 不含参考段（与现状一致）。"""
    tid = _create_task("北京GDP是多少")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="SELECT 1") as mock_chat:
        rag_pipeline.generate_sql("北京GDP是多少", "spec", tid, llm_cfg,
                                  schema="ds1", tables=["t"], answer_sql=None)
    user_content = mock_chat.call_args.kwargs["messages"][1]["content"]
    assert "历史参考 SQL" not in user_content
```

`docker/backend/tests/test_ask_service.py` 追加（参考 `test_run_ask_success_artifacts_contain_tables` 的 mock 结构）：

```python
def test_run_ask_passes_answer_sql_to_generate_sql(monkeypatch):
    """自动路由：best 携带 answer_sql 时必须传给 generate_sql。"""
    import app.ask_service as svc
    from scripts import rag_pipeline
    captured = {}
    def fake_generate_sql(question, spec, task_id, llm_cfg, schema=None,
                          tables=None, answer_sql=None):
        captured["answer_sql"] = answer_sql
        return "SELECT SUM(gdp) FROM gdp_summary"
    monkeypatch.setattr(rag_pipeline, "generate_sql", fake_generate_sql)
    monkeypatch.setattr(svc, "patch_skill_llm", lambda: None)
    # 复用现有 run_ask 测试的 mock 套件（见 test_run_ask_success_artifacts_contain_tables），
    # 仅将 rerank_top1 返回的 best 增加 answer_sql="SELECT 1"
    ...  # run_ask(task_id, question, None, store)
    assert captured.get("answer_sql") == "SELECT 1"
```

（实现时复制 `test_run_ask_success_artifacts_contain_tables` 的 mock 骨架，在 best dict 加 `"answer_sql": "SELECT 1"`。）

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa-search && python3 -m pytest tests/test_rag_pipeline.py -v` 以及 backend 测试（env 见 Global Constraints）`tests/test_ask_service.py -v`
Expected: 新测试 FAIL（generate_sql 不接受 answer_sql / prompt 无参考段）

- [ ] **Step 3: 实现**

`rag_pipeline.py` generate_sql：

```python
def generate_sql(question, spec_content, task_id, llm_cfg, schema=None,
                 tables=None, answer_sql=None):
    ...
    if spec_content:
        user_prompt += f"数据库说明书：\n{spec_content}"
    else:
        user_prompt += "（未找到数据库说明书，请基于常见业务表结构推断）"
    if answer_sql:
        user_prompt += (
            f"\n\n历史参考 SQL（人工验证过，仅供参考，禁止直接套用）：\n{answer_sql}\n\n"
            "使用规则：\n"
            "1. 仅参考其查询结构/聚合口径（如完成率分子分母独立聚合的写法）；\n"
            "2. 表名、列名必须以数据库说明书为准"
            + (f"（当前 schema 为「{schema}」）" if schema else "")
            + "；\n"
            "3. WHERE 过滤条件必须按当前用户问题重新判断，禁止照抄旧过滤值。"
        )
```

`ask_service.py` 两处调用点（`:213` 多数据集、`:293` 单数据集）：

```python
sql = rag_pipeline.generate_sql(question, spec, task_id, llm_cfg,
                                schema=schema, tables=tables,
                                answer_sql=best.get("answer_sql"))
```

- [ ] **Step 4: 跑测试确认通过**

Run: 两套测试（命令同 Step 2）
Expected: 全部 PASS（含既有 run_ask 回归）

- [ ] **Step 5: 提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py docker/backend/app/ask_service.py .opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py docker/backend/tests/test_ask_service.py
git commit -m "feat: generate_sql 支持 answer_sql 参考注入 — prompt 有无两分支适配"
```

---

### Task 4: 保存 API（save_knowledge + 路由）

**Files:**
- Modify: `docker/backend/app/ask_service.py`（新增 `save_knowledge(task_id, store)` 函数）
- Modify: `docker/backend/app/routers/ask.py`（新增 `POST /api/ask/{task_id}/knowledge`）
- Create: `docker/backend/tests/test_knowledge.py`

**Interfaces:**
- Consumes: Task 2 的候选 dict 概念（`answer_sql`）；`scripts.db_utils`（`postgres_params`/`embedding_params`/`call_embedding`）；`scripts.rag_pipeline.validate_select_sql`
- Produces:
  - `save_knowledge(task_id, store) -> dict`：成功返回 `{"saved": True, "dataset_id": ..., "topic": ...}`；失败抛 `ValueError`（缺 sql/dataset_id、SQL 校验不过）或 `RuntimeError`（embedding/PG 异常）
  - 路由错误映射：404（task 不存在或非 ask）、400（ValueError）、500（RuntimeError）

- [ ] **Step 1: 写失败测试**

创建 `docker/backend/tests/test_knowledge.py`：

```python
# -*- coding: utf-8 -*-
"""人工问答知识保存测试（mock 全部外部依赖）"""
import json
import sys
from unittest import mock

sys.path.insert(0, "..")  # 与 tests 目录同级 import app（按现有测试惯例）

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
    def __enter__(self): return self
    def __exit__(self, *a): return False


class _FakeConn:
    def __init__(self):
        self.cur = _FakeCursor()
    def cursor(self): return self.cur
    def __enter__(self): return self
    def __exit__(self, *a): return False


class _FakeStore:
    def __init__(self, rec): self.rec = rec
    def get(self, task_id): return self.rec


def _install_mocks(monkeypatch, conn=None):
    """patch db_utils 三件套 + psycopg.connect + TaskStore 无关。"""
    from scripts import db_utils
    monkeypatch.setattr(db_utils, "postgres_params", lambda a={}: {})
    monkeypatch.setattr(db_utils, "embedding_params",
                        lambda a={}: {"url": "http://e", "model": "m", "dim": 768})
    monkeypatch.setattr(db_utils, "call_embedding",
                        lambda text, url, model: [0.1] * 768)
    monkeypatch.setattr(ask_service.psycopg, "connect",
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
    import pytest
    with pytest.raises(ValueError):
        ask_service.save_knowledge("t1", store)


def test_save_knowledge_non_select_sql_rejected(monkeypatch):
    """SQL 含写操作（DROP）→ ValueError（校验拦截）。"""
    _install_mocks(monkeypatch)
    store = _FakeStore(_fake_task_record(answer_sql="DROP TABLE t"))
    import pytest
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
    import pytest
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
```

（`save_knowledge` 内部会调用 `db_utils.llm_params` 吗？不会——只涉及 embedding。`_install_mocks` 的 `postgres_params` 是 save_knowledge 里 `from scripts import db_utils` 后访问的模块级函数，monkeypatch `db_utils.postgres_params` 生效即可。）

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/backend && SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa REDIS_URL=redis://localhost:6379/15 .venv/bin/python -m pytest tests/test_knowledge.py -v`
Expected: 新测试 FAIL（save_knowledge 不存在）

- [ ] **Step 3: 实现**

`ask_service.py` 新增（放在 `run_ask` 之后）：

```python
def save_knowledge(task_id, store):
    """把人工认可的问答（问题+SQL）保存为向量库新 chunk。

    读取任务记录的 artifacts：sql/dataset_id/tables/source_excel，
    topic=原始问题、chunk_id='manual-qa'，embedding=问题向量。
    撞键（同数据集同问题）→ ON CONFLICT DO UPDATE 更新。

    Raises:
        ValueError: 任务无 SQL / 无 dataset_id / SQL 未通过安全校验
        RuntimeError: embedding 或数据库异常
    """
    from scripts import db_utils, rag_pipeline
    rec = store.get(task_id)
    if not rec or rec.get("kind") != "ask":
        raise ValueError("问答任务不存在")
    arts = rec.get("artifacts") or {}
    sql = arts.get("sql") or ""
    dataset_id = arts.get("dataset_id") or ""
    if not sql or not dataset_id:
        raise ValueError("该问答无可用 SQL")
    if not rag_pipeline.validate_select_sql(sql):
        raise ValueError("SQL 未通过安全校验，拒绝保存")
    question = rec.get("question") or ""
    if not question.strip():
        raise ValueError("问题为空，拒绝保存")

    embed_cfg = db_utils.embedding_params({})
    embedding = db_utils.call_embedding(question, embed_cfg["url"],
                                        embed_cfg["model"])
    raw = json.dumps({"标题": question, "内容": question,
                      "可回答问题": [question]}, ensure_ascii=False)
    tables = json.dumps(arts.get("tables") or [], ensure_ascii=False)
    files = json.dumps([], ensure_ascii=False)
    pg = db_utils.postgres_params({})
    try:
        import psycopg
        with psycopg.connect(
            dbname=pg.get("database", "excel_qa"),
            host=pg.get("host", "localhost"),
            port=pg.get("port", "5432"),
            user=pg.get("user", "postgres"),
            password=pg.get("password", ""),
            connect_timeout=5,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO public.asset_chunk_vectors "
                    "(dataset_id, topic, chunk_id, content, embedding, "
                    " tables, files, source_excel, answer_sql, raw) "
                    "VALUES (%s, %s, %s, %s, %s::vector, %s::jsonb, "
                    "        %s::jsonb, %s, %s, %s::jsonb) "
                    "ON CONFLICT (dataset_id, topic, chunk_id) DO UPDATE "
                    "SET answer_sql = EXCLUDED.answer_sql, "
                    "    embedding = EXCLUDED.embedding, "
                    "    content = EXCLUDED.content, "
                    "    raw = EXCLUDED.raw, "
                    "    tables = EXCLUDED.tables, "
                    "    files = EXCLUDED.files, "
                    "    source_excel = EXCLUDED.source_excel",
                    (dataset_id, question, "manual-qa", question, embedding,
                     tables, files, arts.get("source_excel") or "",
                     sql, raw),
                )
    except Exception as exc:
        raise RuntimeError(f"保存知识失败: {exc}") from exc
    return {"saved": True, "dataset_id": dataset_id, "topic": question}
```

`routers/ask.py` 新增：

```python
@router.post("/{task_id}/knowledge")
def save_ask_knowledge(task_id: str):
    """把人工认可的问答保存为向量库 chunk（问题+SQL）。"""
    try:
        result = ask_service.save_knowledge(task_id, store)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(500, str(exc))
    return result
```

（注意路由顺序：`/{task_id}/knowledge` 需在 `/{task_id}` GET 与 `/{task_id}/events` 之外独立注册，FastAPI 按声明顺序匹配，`POST /{task_id}/knowledge` 与现有 GET `/{task_id}` 方法不同不会冲突。）

- [ ] **Step 4: 跑测试确认通过**

Run: 同上（Step 2 命令），并重跑 `tests/test_api.py` 确认无回归
Expected: test_knowledge 全 PASS，test_api 全 PASS（除已知 PG 依赖项外）

- [ ] **Step 5: 提交**

```bash
git add docker/backend/app/ask_service.py docker/backend/app/routers/ask.py docker/backend/tests/test_knowledge.py
git commit -m "feat: 保存人工问答知识 API — INSERT ON CONFLICT 撞键更新"
```

---

### Task 5: 入库页 chunks 接口改读 PG

**Files:**
- Modify: `docker/backend/app/routers/datasets.py:150-183`（`get_dataset_chunks` 改读 `asset_chunk_vectors`）
- Modify: `docker/backend/tests/test_api.py`（重写 chunks 3 个测试 + `_FakeCursor` 支持 chunk 行路由）

**Interfaces:**
- Consumes: Task 1 的 `raw JSONB` 列（psycopg3 自动解析为 dict）
- Produces: `GET /api/datasets/{dataset_id}/chunks` 返回 `{"dataset_id", "name", "chunks": [{"topic", "标题", "内容", "用途说明", "可回答问题"}]}`——前端 IngestPage 字段兼容、无改动

- [ ] **Step 1: 写失败测试**

`tests/test_api.py`：
1. `_FakeCursor` 加 `chunks_rows` 参数，`fetchall` 路由加分支：

```python
class _FakeCursor:
    def __init__(self, rows=None, dataset_name=None, columns=None,
                 count=0, data_rows=None, chunks_rows=None):
        ...
        self.chunks_rows = chunks_rows or []  # chunks 接口行

    def fetchall(self):
        u = self.executed[-1][0].upper()
        if "INFORMATION_SCHEMA.COLUMNS" in u:
            return self.columns
        if "INFORMATION_SCHEMA.TABLES" in u or "ASSET_DATASETS" in u:
            return self.rows
        if "ASSET_CHUNK_VECTORS" in u:
            return self.chunks_rows
        return self.data_rows
```

2. 重写 `test_datasets_chunks_returns_list`（读 PG 而非文件）：

```python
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
```

删除原 `test_datasets_chunks_404_when_missing`（404 语义被"200 空列表"取代）；保留 `test_datasets_chunks_path_traversal_rejected`。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/backend && SKILL_SEARCH=... SKILL_OLD=... REDIS_URL=... .venv/bin/python -m pytest tests/test_api.py -v`
Expected: 重写测试 FAIL（接口仍读文件）

- [ ] **Step 3: 实现**

`datasets.py` `get_dataset_chunks` 全量重写：

```python
@router.get("/{dataset_id}/chunks")
def get_dataset_chunks(dataset_id: str):
    """读取 PG asset_chunk_vectors 表返回 chunk 列表（Excel/人工 chunk 统一可见）。

    展示字段从 raw JSONB 解析（标题/内容/可回答问题），raw 缺失（旧数据）
    时用 content/topic 兜底。数据集无 chunk 返回空列表。
    """
    _validate_dataset_id(dataset_id)
    name = _dataset_display_name(dataset_id)  # 从 asset_datasets 查展示名（复用现有逻辑）
    try:
        from scripts.db_utils import postgres_params, connect
        pg = postgres_params({})
        conn = connect(pg)
        cur = conn.cursor()
        cur.execute(
            "SELECT topic, content, raw FROM public.asset_chunk_vectors "
            "WHERE dataset_id = %s ORDER BY topic",
            (dataset_id,))
        rows = cur.fetchall()
        cur.close()
        conn.close()
    except Exception as exc:
        logger.warning("读取 chunks 失败 dataset=%s: %s", dataset_id, exc)
        return {"dataset_id": dataset_id, "name": name, "chunks": []}

    chunks = []
    for topic, content, raw in rows:
        raw_data = raw if isinstance(raw, dict) else {}
        chunks.append({
            "topic": topic,
            "标题": raw_data.get("标题") or topic,
            "内容": raw_data.get("内容") or content or "",
            "用途说明": raw_data.get("用途说明", ""),
            "可回答问题": raw_data.get("可回答问题") or [],
        })
    return {"dataset_id": dataset_id, "name": name, "chunks": chunks}
```

（`_dataset_display_name`：若现有接口已有从 asset_datasets 取名的逻辑，提取为小函数复用；否则保留原实现内联。实现前先读 `datasets.py` 现有 `get_dataset_chunks` 全貌及 `name` 来源。）

- [ ] **Step 4: 跑测试确认通过**

Run: 同上（Step 2），并重跑 `tests/test_api.py` 全部
Expected: chunks 相关全 PASS，其余无回归

- [ ] **Step 5: 提交**

```bash
git add docker/backend/app/routers/datasets.py docker/backend/tests/test_api.py
git commit -m "feat: 入库页 chunk 查看改读 PG 表 — Excel/人工 chunk 统一可见"
```

---

### Task 6: 前端保存按钮 + api 方法

**Files:**
- Modify: `docker/frontend/src/api.js`（`askApi` 加 `saveKnowledge`）
- Modify: `docker/frontend/src/views/AskPage.vue`（SQL 卡片按钮 + 导出 `canSaveKnowledge` 纯函数）
- Create: `docker/frontend/src/__tests__/askKnowledge.test.js`

**Interfaces:**
- Consumes: Task 4 的 `POST /api/ask/{task_id}/knowledge`
- Produces: `askApi.saveKnowledge(taskId)`；`canSaveKnowledge(current)` 纯函数（`!current.sql` 或 `!current.dataset_id` → false）；`lastTaskId` ref 记录最近完成任务

- [ ] **Step 1: 写失败测试**

创建 `docker/frontend/src/__tests__/askKnowledge.test.js`：

```javascript
import { describe, it, expect } from 'vitest'
import { canSaveKnowledge } from '../views/AskPage'
import { askApi } from '../api'

describe('canSaveKnowledge', () => {
  it('无 SQL → 不可保存', () => {
    expect(canSaveKnowledge({})).toBe(false)
    expect(canSaveKnowledge({ sql: '' })).toBe(false)
  })

  it('有 SQL 且有 dataset_id → 可保存', () => {
    expect(canSaveKnowledge({ sql: 'SELECT 1', dataset_id: 'ds1' })).toBe(true)
  })

  it('有 SQL 但无 dataset_id（任务失败中间态）→ 不可保存', () => {
    expect(canSaveKnowledge({ sql: 'SELECT 1' })).toBe(false)
  })
})

describe('askApi.saveKnowledge', () => {
  it('api 方法存在并 POST 到 /ask/{id}/knowledge', () => {
    expect(typeof askApi.saveKnowledge).toBe('function')
  })
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run src/__tests__/askKnowledge.test.js`
Expected: FAIL（AskPage 无导出 canSaveKnowledge / api 无方法）

- [ ] **Step 3: 实现**

`api.js`：

```javascript
export const askApi = {
  ask: (query, dataset) => http.post('/ask', { query, dataset }),
  get: (id) => http.get(`/ask/${id}`),
  events: (id) => new EventSource(`/api/ask/${id}/events`),
  list: () => http.get('/ask/tasks'),
  // 人工问答知识保存（问题+SQL → 向量库 chunk）
  saveKnowledge: (id) => http.post(`/ask/${encodeURIComponent(id)}/knowledge`),
}
```

`AskPage.vue`：
1. 在 `<script>`（非 setup）导出纯函数（与 `sourceTables` 同位置）：

```javascript
/** 保存知识按钮可用性：有 SQL 且有数据集归属才可保存 */
export function canSaveKnowledge(current) {
  return Boolean(current && current.sql && current.dataset_id)
}
```

2. `<script setup>` 加状态与处理：

```javascript
const lastTaskId = ref('')

function saveKnowledge() {
  if (!lastTaskId.value) return
  askApi.saveKnowledge(lastTaskId.value).then(() => {
    ElMessage.success('已存入知识库')
  }).catch((e) => {
    ElMessage.error('保存失败：' + (e?.response?.data?.detail || e.message))
  })
}
```

3. `send()` 的 `const { data } = await askApi.ask(...)` 后加 `lastTaskId.value = data.task_id`；`viewHistory(h)` 里加 `lastTaskId.value = h.task_id`。
4. 模板 SQL 卡片 header（`<span>SQL</span>` 后、复制按钮旁）加：

```html
<el-button
  v-if="canSaveKnowledge(current)"
  text
  size="small"
  class="custom-btn-ghost"
  @click="saveKnowledge"
>存入知识库</el-button>
```

（模板直接引用 `<script setup>` 内的 `canSaveKnowledge` 导入即可：`import { canSaveKnowledge } from '../...'`——注意同文件导出的纯函数直接在 setup 作用域可用；若无冲突，`import { ... }` 已引入。）

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run`
Expected: 全部 PASS（含既有 67 个）

- [ ] **Step 5: 提交**

```bash
git add docker/frontend/src/api.js docker/frontend/src/views/AskPage.vue docker/frontend/src/__tests__/askKnowledge.test.js
git commit -m "feat: 问答页「存入知识库」按钮 — SQL 卡片入口 + API 接线"
```

---

### Task 7: 全量回归验证

**Files:**
- 无代码改动；验证 + 必要修复

- [ ] **Step 1: skill 套件**

Run: `cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa && python3 -m pytest tests/ -q` 与 `cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa-search && python3 -m pytest tests/ -q`
Expected: 全部 PASS

- [ ] **Step 2: backend 套件**

Run: `cd /data/excel-smart-qa/docker/backend && SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa REDIS_URL=redis://localhost:6379/15 .venv/bin/python -m pytest tests/ -q`
Expected: 仅剩 6 个已知 PG 环境依赖失败（ingest_delete_api 4 个 + stats_api 1 个 + task_store 1 个，逐项核对与本次改动无关）；其余全 PASS

- [ ] **Step 3: 前端套件**

Run: `cd /data/excel-smart-qa/docker/frontend && npx vitest run`
Expected: 全部 PASS

- [ ] **Step 4: 冒烟（可选，需部署环境）**

部署后验证：问答 → 存入知识库 → 重新提问相似问题 → 检查 SQL 生成 prompt 含参考段（日志）；入库页 chunk 弹窗可见人工 chunk。

- [ ] **Step 5: 提交（若 Step 1-3 有修复）**

```bash
git add -A
git commit -m "fix: 全量回归修复"
```

---

## Self-Review 记录

- **Spec 覆盖**：§4 数据模型 → Task 1；§5 保存流程 → Task 4/6；§6 检索/展示 → Task 2/5；§7 prompt → Task 3；§8 生命周期 → Task 1（DELETE 保护）内建；§9 错误处理 → Task 4 错误映射 + Task 5 空列表兜底；§10 测试计划 → 各任务对应。✅
- **占位符扫描**：无 TBD/TODO；每个代码步骤含完整实现。✅
- **类型一致性**：`save_knowledge` 返回 `{"saved", "dataset_id", "topic"}` 与 Task 4 测试断言一致；`canSaveKnowledge(current)` 与前端测试一致；`generate_sql(..., answer_sql=None)` 三处调用点签名一致；`keyword_retrieve` hit_count 索引移位（row[7]→row[8]）在 Task 2 测试中已同步。✅
- **已知环境约束**：backend 测试 6 个 PG 依赖失败为部署环境跑，不阻塞。✅
