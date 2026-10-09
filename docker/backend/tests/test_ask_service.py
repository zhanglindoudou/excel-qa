# docker/backend/tests/test_ask_service.py
import os
import sys

# Ensure the search skill scripts are importable in the local test environment.
_workspace = "/opt/excel-smart-qa"
_skill_search = os.path.join(_workspace, ".opencode", "skills", "excel-smart-qa-search")
if os.path.isdir(_skill_search):
    os.environ.setdefault("SKILL_SEARCH", _skill_search)
    sys.path.insert(0, _skill_search)

from unittest import mock

from app.ask_service import resolve_schema, run_ask


def test_resolve_schema_auto_route():
    best = {"dataset_id": "pipeline_mileage", "topic": "t"}
    assert resolve_schema(None, best) == "pipeline_mileage"


def test_resolve_schema_explicit():
    best = {"dataset_id": "pipeline_mileage"}
    assert resolve_schema("demo", best) == "demo"


def test_resolve_schema_no_dataset_no_best():
    assert resolve_schema(None, None) is None


def _cand_outcome(sql="SELECT 1", columns=None, rows=None):
    """generate_candidates 的返回结构（v9 多候选，生成+执行合并）。"""
    return {"sql": sql,
            "columns": columns if columns is not None else ["col1"],
            "rows": rows if rows is not None else [("v1",)],
            "difficulty": "easy", "candidates": 1, "groups": 1, "judge": False}


def _cand_patches(sql, columns, rows, execute_error):
    """generate_candidates 的 patch：
    execute_error 非空 → 抛 _CandidatesError(mode=exec, last_sql)，触发上游
    原有的执行失败重试链（regenerate_sql_with_error + execute_query）。"""
    if execute_error:
        from scripts import rag_pipeline
        msg = execute_error if isinstance(execute_error, str) else str(execute_error)
        err = rag_pipeline._CandidatesError(
            f"SQL 候选全部失败: A:exec:{msg}", "exec", sql)
        return [mock.patch("scripts.rag_pipeline.generate_candidates",
                           side_effect=err)]
    return [mock.patch("scripts.rag_pipeline.generate_candidates",
                       return_value=_cand_outcome(sql, columns, rows))]


def _patch_all(rewrite="rw", candidates=None, best=None, spec="# spec",
               sql="SELECT 1", columns=None, rows=None, execute_error=None,
               summarize_return="答案是42"):
    """Build a stack of mock.patches for all rag_pipeline stages."""
    mocks = [
        mock.patch("scripts.rag_pipeline.rewrite_query", return_value=rewrite),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   return_value=candidates or [{"dataset_id": "d", "tables": ["t"]}]),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   return_value=best or {"dataset_id": "d", "source_excel": "x.xlsx"}),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value=spec),
    ]
    mocks.extend(_cand_patches(sql, columns, rows, execute_error))
    if execute_error:
        mocks.append(mock.patch("scripts.rag_pipeline.execute_query",
                                side_effect=execute_error))
    else:
        mocks.append(mock.patch("scripts.rag_pipeline.execute_query",
                                return_value=(columns or ["col1"],
                                              rows if rows is not None else [("v1",)])))
    mocks.append(mock.patch("scripts.rag_pipeline.summarize_answer",
                            return_value=summarize_return))
    return mocks


def _patching(patches):
    """Context manager: 逐个 enter 所有 patch，退出时统一还原。"""
    from contextlib import ExitStack, contextmanager

    @contextmanager
    def _cm():
        with ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            yield

    return _cm()


def test_run_ask_auto_route():
    """mock rag_pipeline 各阶段：dataset=None 时自动路由到 best.dataset_id。"""
    patches = _patch_all(
        candidates=[{"dataset_id": "pipeline_mileage", "tables": ["mileage"]}],
        best={"dataset_id": "pipeline_mileage", "source_excel": "x.xlsx", "topic": "管道里程"},
    )
    # Enter all patches
    entered = [p.start() for p in patches]
    try:
        store = mock.Mock()
        run_ask("tid1", "问题", None, store)
        # summarize_answer should be called (last patch)
        entered[-1].assert_called_once()
        assert store.update.called
    finally:
        for p in patches:
            p.stop()


def test_run_ask_explicit_dataset():
    """dataset 显式指定时使用指定值。"""
    patches = _patch_all(
        candidates=[{"dataset_id": "other", "tables": ["t"]}],
        best={"dataset_id": "pipeline_mileage", "source_excel": "x.xlsx"},
    )
    for p in patches:
        p.start()
    try:
        store = mock.Mock()
        run_ask("tid2", "问题", "demo", store)
        assert store.update.called
    finally:
        for p in patches:
            p.stop()


def test_run_ask_explicit_dataset_skips_retrieval():
    """dataset 指定走直连：跳过检索/精排，保留改写（实体提取），直接用说明书生成 SQL。

    背景：前端选数据集后不再需要 RAG 检索——候选/说明书/SQL 全部围绕
    指定数据集，杜绝跨数据集串扰且省时；改写保留是为了提取核心实体词
    （供 SQL 生成注入「必须过滤」要求）。
    """
    from app import ask_service

    patches = [
        mock.patch("scripts.rag_pipeline.rewrite_query",
                   return_value="网络设备经营情况"),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   side_effect=AssertionError("直连不应检索")),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   side_effect=AssertionError("直连不应精排")),
        mock.patch("app.ask_service._fetch_dataset_meta",
                   return_value={"dataset_id": "demo", "topic": "测试数据集",
                                 "source_excel": "demo.xlsx"}),
        mock.patch("app.ask_service._tables_from_schema_json",
                   return_value=["orders"]),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"),
        mock.patch("scripts.rag_pipeline.execute_query",
                   return_value=(["col"], [("v",)])),
        mock.patch("scripts.rag_pipeline.generate_candidates",
                   return_value=_cand_outcome("SELECT 1", ["col"], [("v",)])),
        mock.patch("scripts.rag_pipeline.summarize_answer",
                   return_value="直连回答"),
    ]
    for p in patches:
        p.start()
    try:
        store = mock.Mock()
        run_ask("tid_direct", "问题", "demo", store)
    finally:
        for p in patches:
            p.stop()

    # locate_spec 以空候选 + 指定 schema 直连调用
    locate_calls = [c for c in store.update.call_args_list
                    if c.kwargs.get("artifacts")]
    assert locate_calls, "应有 done artifacts"
    arts = locate_calls[-1].kwargs["artifacts"]
    assert arts["answer"] == "直连回答"
    assert arts["dataset_id"] == "demo"


def test_run_ask_failure_captures_error():
    """rag_pipeline 抛异常时 store.update 记录 error。"""
    with mock.patch("scripts.rag_pipeline.rewrite_query",
                    side_effect=RuntimeError("LLM 挂了")):
        store = mock.Mock()
        run_ask("tid3", "问题", None, store)
    # check store.update was called with stage="failed"
    update_calls = [c for c in store.update.call_args_list
                    if c.kwargs.get("stage") == "failed"]
    assert len(update_calls) >= 1


# ============================================================
# 空结果证据闸门接线（Task 5）：0 行 → 闸门 → LLM 重试
# ============================================================

def test_run_ask_empty_rows_with_evidence_retries():
    """0 行 + 闸门有证据 → 重试一次并返回重试结果。"""
    from app.task_store import TaskStore
    from app import ask_service

    def fake_gate(sql, question, schema, tables, pg_params):
        return True, {"station_name": ["新天唐山LNG接收站"]}

    fake_sql2 = "SELECT 1 WHERE station_name ILIKE '%新天唐山%'"
    rows2 = [("新天唐山LNG接收站", 22.73)]

    patches = _patch_all(rows=[])  # 候选首查 0 行
    patches += [
        mock.patch("scripts.rag_pipeline.gate_empty_result", side_effect=fake_gate),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_values", return_value=fake_sql2),
        # v9: 候选已内含首查，execute_query 仅剩在剩余试链用（1 次）
        mock.patch("scripts.rag_pipeline.execute_query",
                   side_effect=[(["col1"], rows2)]),
    ]
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with _patching(patches):
            ask_service.run_ask(tid, "新天唐山接收站进口量", None, store)
    rec = store.get(tid)
    assert rec["status"] == "success"
    assert rec["artifacts"]["rows"] == [["新天唐山LNG接收站", 22.73]]
    assert rec["meta"].get("sql_retried_empty") is True


def test_run_ask_empty_rows_no_evidence_no_retry():
    """0 行 + 闸门无证据 → 直接未找到,不调重试。"""
    from contextlib import ExitStack
    from app.task_store import TaskStore
    from app import ask_service

    def fake_gate(sql, question, schema, tables, pg_params):
        return False, {}

    regen = mock.Mock()
    patches = _patch_all(rows=[]) + [
        mock.patch("scripts.rag_pipeline.gate_empty_result", side_effect=fake_gate),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_values", regen),
    ]
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            ask_service.run_ask(tid, "2025年数据", None, store)
    rec = store.get(tid)
    assert rec["artifacts"]["answer"].startswith("未找到相关数据")
    regen.assert_not_called()


def test_run_ask_empty_rows_retry_still_empty_keeps_markers():
    """重试后仍 0 行 → meta 同时保留 no_data 与 sql_retried_empty（不被整体替换覆盖）。"""
    from app.task_store import TaskStore
    from app import ask_service

    def fake_gate(sql, question, schema, tables, pg_params):
        return True, {"station_name": ["新天唐山LNG接收站"]}

    fake_sql2 = "SELECT 1 WHERE station_name ILIKE '%新天唐山%'"
    patches = _patch_all(rows=[]) + [
        mock.patch("scripts.rag_pipeline.gate_empty_result", side_effect=fake_gate),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_values", return_value=fake_sql2),
        # v9: 候选已内含首查（空），execute_query 仅剩在剩余试链用（重试仍空）
        mock.patch("scripts.rag_pipeline.execute_query",
                   return_value=(["col1"], [])),
    ]
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with _patching(patches):
            ask_service.run_ask(tid, "新天唐山接收站进口量", None, store)
    rec = store.get(tid)
    assert rec["artifacts"]["answer"].startswith("未找到相关数据")
    assert rec["meta"].get("no_data") is True
    assert rec["meta"].get("sql_retried_empty") is True


# ============================================================
# 多数据集路径：最终 meta.sql_retried_empty 落地（Part D）
# ============================================================

def _multi_patches(candidates, sql="SELECT 1"):
    """多数据集路径的 mock 栈：detect_datasets 返回两个 schema。"""
    return [
        mock.patch("scripts.rag_pipeline.rewrite_query", return_value="rw"),
        mock.patch("scripts.rag_pipeline.retrieve_top5", return_value=candidates),
        mock.patch("scripts.rag_pipeline.detect_datasets", return_value=["d1", "d2"]),
        mock.patch("scripts.rag_pipeline.get_best_for_schema",
                   side_effect=lambda cands, schema: {
                       "dataset_id": schema, "source_excel": f"{schema}.xlsx",
                       "topic": schema}),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"),
        mock.patch("scripts.rag_pipeline.filter_tables_for_schema", return_value=["t"]),
        mock.patch("scripts.rag_pipeline.generate_candidates",
                   return_value=_cand_outcome(sql)),
        mock.patch("scripts.rag_pipeline.summarize_multi", return_value="汇总答案"),
    ]


def test_run_ask_multi_schema_retry_sets_meta():
    """多数据集路径：d1 空结果重试成功 → 最终 meta.sql_retried_empty=True。"""
    from app.task_store import TaskStore
    from app import ask_service

    candidates = [
        {"dataset_id": "d1", "tables": ["t"], "source_excel": "a.xlsx", "topic": "t1"},
        {"dataset_id": "d2", "tables": ["t"], "source_excel": "b.xlsx", "topic": "t2"},
    ]

    def fake_gate(sql, question, schema, tables, pg_params):
        # 仅 d1 触发证据闸门重试
        return schema == "d1", {"station_name": ["新天唐山LNG接收站"]}

    fake_sql2 = "SELECT 1 WHERE station_name ILIKE '%新天唐山%'"
    def _fake_gen(question, spec, task_id, llm_cfg, **kw):
        # d1 首查 0 行（触发闸门重试）；d2 首查有结果
        rows = [] if kw.get("schema") == "d1" else [("v", 1)]
        return _cand_outcome("SELECT 1", ["col1"], rows)

    patches = [p for p in _multi_patches(candidates)
               if p.attribute != "generate_candidates"] + [
        mock.patch("scripts.rag_pipeline.generate_candidates",
                   side_effect=_fake_gen),
        # v9: 候选已内含首查，execute_query 仅剩在剩余试链用（d1 重试 1 次）
        mock.patch("scripts.rag_pipeline.execute_query",
                   return_value=(["col1"], [("v", 1)])),
        mock.patch("scripts.rag_pipeline.gate_empty_result", side_effect=fake_gate),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_values",
                   return_value=fake_sql2),
    ]
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with _patching(patches):
            ask_service.run_ask(tid, "酒店和网络设备各是多少？", None, store)
    rec = store.get(tid)
    assert rec["status"] == "success"
    assert rec["meta"].get("sql_retried_empty") is True


def test_run_ask_multi_schema_no_retry_meta_false():
    """多数据集路径：两个 schema 都未重试 → 最终 meta.sql_retried_empty=False。"""
    from app.task_store import TaskStore
    from app import ask_service

    candidates = [
        {"dataset_id": "d1", "tables": ["t"], "source_excel": "a.xlsx", "topic": "t1"},
        {"dataset_id": "d2", "tables": ["t"], "source_excel": "b.xlsx", "topic": "t2"},
    ]
    regen = mock.Mock()
    patches = _multi_patches(candidates) + [
        mock.patch("scripts.rag_pipeline.execute_query",
                   return_value=(["col1"], [("v", 1)])),
        mock.patch("scripts.rag_pipeline.gate_empty_result", return_value=(False, {})),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_values", regen),
    ]
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with _patching(patches):
            ask_service.run_ask(tid, "酒店和网络设备各是多少？", None, store)
    rec = store.get(tid)
    assert rec["status"] == "success"
    assert rec["meta"].get("sql_retried_empty") is False
    regen.assert_not_called()


# ============================================================
# artifacts.tables — SQL 执行后表名写入最终 artifacts（来源区 Task 1）
# ============================================================

def test_run_ask_success_artifacts_contain_tables():
    """单数据集成功路径: 最终 artifacts.tables = extract_table_names(最终 sql)。"""
    from app.task_store import TaskStore
    from app import ask_service

    patches = _patch_all(
        candidates=[{"dataset_id": "pipeline_mileage", "tables": ["mileage"]}],
        best={"dataset_id": "pipeline_mileage", "source_excel": "x.xlsx", "topic": "管道里程"},
        sql='SELECT * FROM "pipeline_mileage"."mileage"',
        columns=["col1"], rows=[("v1",)],
    )
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with _patching(patches):
            ask_service.run_ask(tid, "管道里程是多少？", None, store)
    rec = store.get(tid)
    assert rec["status"] == "success"
    assert rec["artifacts"]["tables"] == ["mileage"]


def test_run_ask_empty_rows_artifacts_contain_tables():
    """0 行路径: artifacts.tables 也记录（用最终 sql，便于前端展示）。"""
    from app.task_store import TaskStore
    from app import ask_service

    patches = _patch_all(
        rows=[], sql='SELECT * FROM "d"."t" WHERE 1=0', columns=["col1"],
    ) + [
        mock.patch("scripts.rag_pipeline.gate_empty_result", return_value=(False, {})),
    ]
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with _patching(patches):
            ask_service.run_ask(tid, "不存在的数据", None, store)
    rec = store.get(tid)
    assert rec["status"] == "success"
    assert rec["artifacts"]["rows"] == []
    assert rec["artifacts"]["tables"] == ["t"]


def test_run_ask_multi_schema_artifacts_contain_main_sql_tables():
    """多数据集路径: 每个 schema result 记 tables, 最终 artifacts 用主 SQL 的 tables。"""
    from app.task_store import TaskStore
    from app import ask_service

    candidates = [
        {"dataset_id": "d1", "tables": ["t"], "source_excel": "a.xlsx", "topic": "t1"},
        {"dataset_id": "d2", "tables": ["t"], "source_excel": "b.xlsx", "topic": "t2"},
    ]
    patches = _multi_patches(candidates, sql='SELECT * FROM "d1"."t"') + [
        mock.patch("scripts.rag_pipeline.execute_query",
                   return_value=(["col1"], [("v", 1)])),
        mock.patch("scripts.rag_pipeline.gate_empty_result", return_value=(False, {})),
    ]
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with _patching(patches):
            ask_service.run_ask(tid, "酒店和网络设备各是多少？", None, store)
    rec = store.get(tid)
    assert rec["status"] == "success"
    assert rec["artifacts"]["tables"] == ["t"]


def test_run_ask_generate_sql_uses_original_question():
    """generate_sql 必须使用用户原始问题（而非改写扩写文本）。

    背景：rewrite 为检索做同义词扩写（网络设备→通信设备/数据通信产品），
    扩写文本污染 SQL 生成导致 LLM 用不存在的枚举值过滤。
    """
    from app import ask_service

    captured = {}
    patches = [
        mock.patch("scripts.rag_pipeline.rewrite_query",
                   return_value="2026年上半年网络设备通信设备经营情况分析收入毛利地区目标完成率"),
        mock.patch("scripts.rag_pipeline.retrieve_top5",
                   side_effect=AssertionError("直连不应检索")),
        mock.patch("scripts.rag_pipeline.rerank_top1",
                   side_effect=AssertionError("直连不应精排")),
        mock.patch("app.ask_service._fetch_dataset_meta",
                   return_value={"dataset_id": "demo", "topic": "t", "source_excel": "x.xlsx"}),
        mock.patch("app.ask_service._tables_from_schema_json", return_value=["orders"]),
        mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"),
    ]
    def _fake_generate_candidates(question, spec, task_id, llm_cfg, **kw):
        captured["question"] = question
        return _cand_outcome("SELECT 1", ["c"], [("v",)])
    patches.append(mock.patch("scripts.rag_pipeline.generate_candidates",
                              side_effect=_fake_generate_candidates))
    patches.append(mock.patch("scripts.rag_pipeline.execute_query",
                              return_value=(["c"], [("v",)])))
    patches.append(mock.patch("scripts.rag_pipeline.summarize_answer", return_value="答"))
    for p in patches:
        p.start()
    try:
        store = mock.Mock()
        run_ask("tid_q", "请分析2026年上半年网络设备经营情况", "demo", store)
    finally:
        for p in patches:
            p.stop()

    assert captured["question"] == "请分析2026年上半年网络设备经营情况"


def test_run_ask_passes_answer_sql_to_generate_sql():
    """自动路由：best 携带 answer_sql 时必须传给 generate_candidates。"""
    from app.task_store import TaskStore
    from app import ask_service

    captured = {}
    def fake_generate_candidates(question, spec, task_id, llm_cfg, schema=None,
                                 tables=None, answer_sql=None, **kw):
        captured["answer_sql"] = answer_sql
        return _cand_outcome("SELECT SUM(gdp) FROM gdp_summary")

    patches = _patch_all(
        candidates=[{"dataset_id": "pipeline_mileage", "tables": ["mileage"]}],
        best={"dataset_id": "pipeline_mileage", "source_excel": "x.xlsx",
              "topic": "管道里程", "answer_sql": "SELECT 1"},
    )
    patches = [p for p in patches if p.attribute != "generate_candidates"]
    patches.append(mock.patch("scripts.rag_pipeline.generate_candidates",
                              side_effect=fake_generate_candidates))
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        tid = store.create("ask")
        with _patching(patches):
            ask_service.run_ask(tid, "管道里程是多少？", None, store)
    assert captured.get("answer_sql") == "SELECT 1"


def test_run_ask_logs_manual_chunk_hit(monkeypatch, caplog):
    """best 带 answer_sql → info 日志标识「命中人工知识 chunk」（可观测性）。"""
    import logging

    import app.ask_service as svc
    from app.task_store import TaskStore

    monkeypatch.setattr(svc, "patch_skill_llm", lambda: None)
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    best = {"dataset_id": "d", "source_excel": "x.xlsx", "topic": "问题？",
            "answer_sql": "SELECT 1"}
    with _patching(_patch_all(best=best, sql="SELECT 1")) as _:
        with caplog.at_level(logging.INFO):
            run_ask("t-log-hit", "问题？", None, store)
    assert any("命中人工知识 chunk" in r.message for r in caplog.records)


def test_run_ask_no_manual_chunk_no_log(monkeypatch, caplog):
    """best 无 answer_sql → 不出现命中日志。"""
    import logging

    import app.ask_service as svc
    from app.task_store import TaskStore

    monkeypatch.setattr(svc, "patch_skill_llm", lambda: None)
    store = TaskStore(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    best = {"dataset_id": "d", "source_excel": "x.xlsx", "topic": "主题"}
    with _patching(_patch_all(best=best, sql="SELECT 1")) as _:
        with caplog.at_level(logging.INFO):
            run_ask("t-log-miss", "问题？", None, store)
    assert not any("命中人工知识 chunk" in r.message for r in caplog.records)
