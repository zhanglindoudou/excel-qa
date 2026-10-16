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


# ─────────────────────────────────────────────────────────────────────────────
# T2/T3：SQL 问题文本来源（rewrite-lexical-normalization）
#
# 背景：改写阶段新增 normalized_query artifact（词汇归一，见
# docs/superpowers/specs/2026-10-16-rewrite-lexical-normalization-design.md §4-5）。
# ask_service._sql_question_text 是 SQL 生成侧唯一消费入口：开关
# QA_REWRITE_LEXICAL_SQL（默认 "0"，消融无正信号后裁定关闭合入，见
# docs/superpowers/reports/2026-10-16-rewrite-lexical-ablation.md）显式开启且
# artifacts.normalized_query 有效时返回归一文，否则回退原始问题。护栏防「模型跑飞」：
# 空白 / 长度超 max(3×原长, 200) 一律回退。对应 delta spec R3、R4。
# ─────────────────────────────────────────────────────────────────────────────

_QUESTION = "最多卖了多少个"


class TestSqlQuestionText:
    """直接测 _sql_question_text 的开关/护栏/回退分支。

    mock scripts.rag_task_store.get_task 控制 artifacts；用 monkeypatch.setenv /
    delenv 控制开关（函数内部读 os.environ，与既有局部 import 风格一致）。
    """

    def _call(self, question=_QUESTION, task_id="t1"):
        from app.ask_service import _sql_question_text
        return _sql_question_text(question, task_id)

    def test_default_switch_off_with_valid_normalized(self, monkeypatch):
        """开关缺省（env 无该变量）→ 默认关闭，即使有归一文也用原文。"""
        monkeypatch.delenv("QA_REWRITE_LEXICAL_SQL", raising=False)
        rec = {"artifacts": {"normalized_query": "不超过 5 个（含 5）"}}
        with mock.patch("scripts.rag_task_store.get_task", return_value=rec):
            text, src = self._call()
        assert text == _QUESTION
        assert src == "original_switch_off"

    def test_explicit_on_with_valid_normalized(self, monkeypatch):
        """开关显式 ="1" + artifacts 有有效值 → 用归一文。"""
        monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", "1")
        rec = {"artifacts": {"normalized_query": "不超过 5 个（含 5）"}}
        with mock.patch("scripts.rag_task_store.get_task", return_value=rec):
            text, src = self._call()
        assert text == "不超过 5 个（含 5）"
        assert src == "normalized"

    def test_switch_explicit_1_with_valid_normalized(self, monkeypatch):
        """开关显式 "1" + artifacts 有有效值 → 用归一文。"""
        monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", "1")
        rec = {"artifacts": {"normalized_query": "不超过 5 个（含 5）"}}
        with mock.patch("scripts.rag_task_store.get_task", return_value=rec):
            text, src = self._call()
        assert text == "不超过 5 个（含 5）"
        assert src == "normalized"

    def test_switch_off_returns_original_despite_artifact(self, monkeypatch):
        """开关 "0"：即使 artifacts 有值也恒回退原文（R4 消融/回滚语义）。"""
        monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", "0")
        rec = {"artifacts": {"normalized_query": "不超过 5 个（含 5）"}}
        with mock.patch("scripts.rag_task_store.get_task", return_value=rec):
            text, src = self._call()
        assert text == _QUESTION
        assert src == "original_switch_off"

    def test_missing_normalized_key_falls_back(self, monkeypatch):
        """artifacts 缺 normalized_query → 回退原文。"""
        monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", "1")
        rec = {"artifacts": {"rewritten_query": "rw"}}
        with mock.patch("scripts.rag_task_store.get_task", return_value=rec):
            text, src = self._call()
        assert text == _QUESTION
        assert src == "original_fallback"

    def test_blank_normalized_falls_back(self, monkeypatch):
        """normalized 为空白串 → 视为不可信，回退原文。"""
        monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", "1")
        rec = {"artifacts": {"normalized_query": "   \t  "}}
        with mock.patch("scripts.rag_task_store.get_task", return_value=rec):
            text, src = self._call()
        assert text == _QUESTION
        assert src == "original_fallback"

    def test_overlong_normalized_falls_back(self, monkeypatch):
        """normalized 超长（len > max(3×原问题长, 200)）→ 护栏回退。"""
        monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", "1")
        long_q = "q" * 100  # 阈值 = max(300, 200) = 300
        rec = {"artifacts": {"normalized_query": "x" * 301}}
        with mock.patch("scripts.rag_task_store.get_task", return_value=rec):
            text, src = self._call(question=long_q)
        assert text == long_q
        assert src == "original_fallback"

    def test_get_task_none_falls_back(self, monkeypatch):
        """任务记录丢失（get_task 返回 None）→ 回退原文。"""
        monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", "1")
        with mock.patch("scripts.rag_task_store.get_task", return_value=None):
            text, src = self._call()
        assert text == _QUESTION
        assert src == "original_fallback"

    def test_get_task_raises_does_not_crash(self, monkeypatch):
        """get_task 抛异常 → 不许崩，回退原文。"""
        monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", "1")
        with mock.patch("scripts.rag_task_store.get_task",
                       side_effect=RuntimeError("redis down")):
            text, src = self._call()
        assert text == _QUESTION
        assert src == "original_fallback"


class TestCallSiteIntegration:
    """初次 generate_candidates 调用点接入 _sql_question_text 的行为级验证。

    走既有 _patch_all 风格的 run_ask 成功链路（自动路由单数据集路径），捕获
    generate_candidates 收到的首参。artifacts 注入方式：与既有测试一致地 patch
    scripts.rag_task_store.get_task（ask_service 在 L202/L232 附近对该模块做
    函数内局部 import，patch 模块属性即生效），返回含 normalized_query 的记录。
    """

    @staticmethod
    def _run_and_capture(monkeypatch, env_val, normalized="不超过 5 个（含 5）"):
        """跑一次 run_ask，返回 (captured_question_to_generate, patches_ok)。"""
        import app.ask_service as svc

        monkeypatch.setattr(svc, "patch_skill_llm", lambda: None)
        if env_val is None:
            monkeypatch.delenv("QA_REWRITE_LEXICAL_SQL", raising=False)
        else:
            monkeypatch.setenv("QA_REWRITE_LEXICAL_SQL", env_val)

        captured = {}

        def _fake_gen(question, spec, task_id, llm_cfg, **kw):
            captured["question"] = question
            return _cand_outcome("SELECT 1", ["c"], [("v",)])

        norm_rec = {"artifacts": {"normalized_query": normalized}, "meta": {}}
        patches = _patch_all(
            candidates=[{"dataset_id": "d1", "tables": ["t"]}],
            best={"dataset_id": "d1", "source_excel": "x.xlsx", "topic": "主题"},
        )
        # 替换 generate_candidates 为捕获版（其余沿用 _patch_all）
        patches = [p for p in patches if p.attribute != "generate_candidates"]
        patches.append(mock.patch("scripts.rag_pipeline.generate_candidates",
                                  side_effect=_fake_gen))
        patches.append(mock.patch("scripts.rag_task_store.get_task",
                                  return_value=norm_rec))
        store = mock.Mock()
        with _patching(patches):
            run_ask("t-int", _QUESTION, None, store)
        return captured.get("question")

    def test_injects_normalized_text(self, monkeypatch):
        """开关开 + artifacts 有效 → generate_candidates 收到归一文而非原问题。"""
        got = self._run_and_capture(monkeypatch, "1")
        assert got == "不超过 5 个（含 5）"

    def test_switch_off_passes_original_question(self, monkeypatch):
        """开关关 → generate_candidates 收到原始问题（现行为）。"""
        got = self._run_and_capture(monkeypatch, "0")
        assert got == _QUESTION

    def test_every_initial_call_site_wired_structurally(self):
        """结构断言：源码中初次 generate_candidates 前均先取 _sql_question_text。

        说明：run_ask 全链路 mock 难以在一次调用中同时进入多数据集与直连两条
        分支并各自捕获首参（多数据集分支受预存 KeyError:'content' 环境问题影响，
        本任务不许修），故对「每处调用点均接入」以 inspect.getsource 做结构校验：
        每个 generate_candidates( 调用块之前必须存在 _sql_question_text( 取值，
        且送进去的首参是 sql_q 而不是 question。逻辑正确性由上面两组行为测试 +
        TestSqlQuestionText 覆盖。
        """
        import inspect
        import re

        src = inspect.getsource(__import__("app.ask_service", fromlist=["run_ask"]))
        n_calls = len(re.findall(r"rag_pipeline\.generate_candidates\(", src))
        assert n_calls >= 2, "初次 generate_candidates 调用点数与预期不符"
        n_wired = len(re.findall(r"_sql_question_text\(", src))
        # 1 处定义 + 每处调用点各 1 次调用
        assert n_wired == n_calls + 1, (
            f"_sql_question_text 调用次数({n_wired}) 应等于 定义1 + 调用点{n_calls}")
        # 每个调用块（从上一调用点到本调用点之间）都出现 sql_q 传参
        for m in re.finditer(r"rag_pipeline\.generate_candidates\(\s*\n?\s*(\w+)", src):
            assert m.group(1) == "sql_q", (
                f"generate_candidates 首参应为 sql_q，实为 {m.group(1)}")
        # 重试链 regenerate_* 仍用 rewritten（未被误改）
        regen_src = re.findall(r"regenerate_sql_\w+\(\s*(\w+)", src)
        for arg in regen_src:
            assert arg in ("rewritten",), f"重试链首参不应被改动: {arg}"

