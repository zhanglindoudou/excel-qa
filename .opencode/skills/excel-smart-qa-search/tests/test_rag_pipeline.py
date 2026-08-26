# -*- coding: utf-8 -*-
"""rag_pipeline 测试：rewrite_query 阶段 1 + retrieve_top5 阶段 2"""
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import rag_pipeline
from scripts import rag_task_store


# ============================================================
# fixtures
# ============================================================

@pytest.fixture(autouse=True)
def _clean_store():
    """每个测试前后清空 store，避免状态泄漏。"""
    rag_task_store._clear_all()
    yield
    rag_task_store._clear_all()


def _create_task(query="北京今年GDP是多少？", dataset=None):
    """快捷创建 task 并返回 task_id。"""
    return rag_task_store.create_task(query, dataset)


# ============================================================
# REWRITE_SYSTEM_PROMPT
# ============================================================

def test_rewrite_system_prompt_is_string():
    """REWRITE_SYSTEM_PROMPT 为非空字符串"""
    assert isinstance(rag_pipeline.REWRITE_SYSTEM_PROMPT, str)
    assert len(rag_pipeline.REWRITE_SYSTEM_PROMPT) > 0


def test_sql_system_prompt_join_key_rule():
    """SQL 生成 prompt 必须指导 JOIN 键取自说明书「表关系」章节的关联键（P0-1）。"""
    assert "关联键" in rag_pipeline.SQL_SYSTEM_PROMPT
    assert "表关系" in rag_pipeline.SQL_SYSTEM_PROMPT


# ============================================================
# P0-2: validate_sql_columns / load_table_columns
# ============================================================

_BBALL_COLS = {
    "basketball_players": ["词条id", "中文名", "年龄", "场上位置"],
    "match_records": ["球员id", "赛季", "出场次数"],
}


def test_validate_sql_columns_unknown_column_rejected():
    """裸列引用不在任何已引用表 → 校验失败（P0-2）。"""
    sql = 'SELECT 中文名, 幽灵列 FROM "s"."basketball_players"'
    ok, reason = rag_pipeline.validate_sql_columns(sql, _BBALL_COLS)
    assert not ok
    assert "幽灵列" in reason


def test_validate_sql_columns_alias_qualified_unknown_rejected():
    """别名限定列（bp.player_id）不在该表 → 校验失败（P0-2，对应测评 join 错键）。"""
    sql = ('SELECT bp.中文名 FROM "s"."basketball_players" bp '
           'JOIN "s"."match_records" mr ON bp.player_id = mr.球员id')
    ok, reason = rag_pipeline.validate_sql_columns(sql, _BBALL_COLS)
    assert not ok
    assert "player_id" in reason


def test_validate_sql_columns_valid_sql_passes():
    """正确列引用（含中文列、别名限定、聚合函数）→ 校验通过。"""
    sql = """SELECT bp.中文名, bp.年龄, COUNT(*) AS cnt
             FROM "s"."basketball_players" bp
             JOIN "s"."match_records" mr ON bp.词条id = mr.球员id
             WHERE mr.赛季 = '2024'
             GROUP BY bp.中文名, bp.年龄"""
    ok, reason = rag_pipeline.validate_sql_columns(sql, _BBALL_COLS)
    assert ok, reason


def test_validate_sql_columns_string_literal_not_flagged():
    """字符串字面量内容不得被当作列名（P0-2）。"""
    sql = """SELECT 中文名 FROM "s"."basketball_players" WHERE 中文名 = 'player_id'"""
    ok, reason = rag_pipeline.validate_sql_columns(sql, _BBALL_COLS)
    assert ok, reason


def test_validate_sql_columns_select_alias_ok():
    """SELECT 别名（AS total / ORDER BY total）不得被误判为列（P0-2）。"""
    sql = ('SELECT 赛季, SUM(出场次数) AS total FROM "s"."match_records" '
           'GROUP BY 赛季 ORDER BY total DESC')
    ok, reason = rag_pipeline.validate_sql_columns(sql, _BBALL_COLS)
    assert ok, reason


def test_validate_sql_columns_no_schema_map_skips():
    """table_columns 为空/缺失 → 跳过校验（降级，不阻断）。"""
    ok, _ = rag_pipeline.validate_sql_columns("SELECT 幽灵列 FROM t", None)
    assert ok
    ok, _ = rag_pipeline.validate_sql_columns("SELECT 幽灵列 FROM t", {})
    assert ok


def test_load_table_columns_assets_dir(tmp_path):
    """assets_dir 下有 database_schema.json → {表: [列]} 映射。"""
    d = tmp_path / "testds"
    d.mkdir(parents=True)
    (d / "database_schema.json").write_text(
        '{"tables": [{"表名": "t1", "columns": [{"字段名": "a"}, {"字段名": "b"}]}]}',
        encoding="utf-8")
    cols = rag_pipeline.load_table_columns("testds", assets_dir=str(tmp_path))
    assert cols == {"t1": ["a", "b"]}


def test_load_table_columns_missing_returns_none(tmp_path):
    """文件缺失 → None（调用方降级跳过列校验）。"""
    assert rag_pipeline.load_table_columns("nope", assets_dir=str(tmp_path)) is None


def test_load_table_columns_minio(tmp_path):
    """MinIO 优先：mock Minio.get_object 返回 schema json。"""
    class _FakeResp:
        def read(self):
            return '{"tables": [{"表名": "t", "columns": [{"字段名": "x"}]}]}'.encode("utf-8")

        def close(self):
            pass

        def release_conn(self):
            pass

    class _FakeMinio:
        def __init__(self, *a, **kw):
            pass

        def get_object(self, bucket, key):
            assert key == "testds/database_schema.json"
            return _FakeResp()

    import sys as _sys
    with mock.patch.dict(_sys.modules, {"minio": mock.Mock(Minio=_FakeMinio)}):
        cols = rag_pipeline.load_table_columns(
            "testds",
            minio_cfg={"endpoint": "x", "access_key": "k",
                       "secret_key": "s", "bucket": "b"})
    assert cols == {"t": ["x"]}


# ============================================================
# rewrite_query — 成功路径
# ============================================================

def test_rewrite_query_success():
    """LLM 正常返回改写文本 → 返回改写结果，task 状态被写入"""
    tid = _create_task("北京今年GDP是多少？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}

    rewritten_text = "北京市 2025 年 GDP 总量"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=rewritten_text) as mock_chat, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rewrite_query("北京今年GDP是多少？", tid, llm_cfg)

    assert result == rewritten_text

    # 验证 call_chat 被正确调用
    mock_chat.assert_called_once()
    call_args = mock_chat.call_args
    assert call_args.kwargs["url"] == "http://llm:8000"
    assert call_args.kwargs["model"] == "test-model"

    # 验证 update_task 被调用了 2 次：stage="rewriting" + artifacts/meta 写入
    assert mock_update.call_count >= 2
    # 第一次调用：stage="rewriting"
    mock_update.assert_any_call(tid, stage="rewriting")
    # 第二次调用：artifacts__rewritten_query + artifacts__rewrite_entities + meta__rewrite_ok
    mock_update.assert_any_call(tid, artifacts__rewritten_query=rewritten_text,
                                artifacts__rewrite_entities=[],
                                meta__rewrite_ok=True)

    # 验证 task store 中实际状态
    task = rag_task_store.get_task(tid)
    assert task["stage"] == "rewriting"
    assert task["artifacts"]["rewritten_query"] == rewritten_text
    assert task["artifacts"].get("rewrite_entities", []) == []
    assert task["meta"]["rewrite_ok"] is True


# ============================================================
# rewrite_query — 异常降级
# ============================================================

def test_rewrite_query_fallback_on_exception():
    """LLM 调用抛出异常 → 降级返回原始 query，记录 meta__rewrite_ok=False"""
    tid = _create_task("北京今年GDP是多少？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    original_query = "北京今年GDP是多少？"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    side_effect=RuntimeError("LLM timeout")) as mock_chat, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rewrite_query(original_query, tid, llm_cfg)

    # 返回原始 query
    assert result == original_query

    # 验证 update_task 被调用：stage + 降级写入
    mock_update.assert_any_call(tid, stage="rewriting")
    # 至少有一次调用写了 meta__rewrite_ok=False
    calls_with_fallback = [
        c for c in mock_update.call_args_list
        if c.kwargs.get("meta__rewrite_ok") is False
    ]
    assert len(calls_with_fallback) >= 1

    # 验证 task store 中实际状态
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["rewritten_query"] == original_query
    assert task["meta"]["rewrite_ok"] is False
    assert "改写失败" in (task["meta"]["error"] or "")


# ============================================================
# rewrite_query — 空输出降级
# ============================================================

def test_rewrite_query_fallback_on_empty_output():
    """LLM 返回空字符串或纯空白 → 降级返回原始 query"""
    tid = _create_task("北京今年GDP是多少？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    original_query = "北京今年GDP是多少？"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="   \n  ") as mock_chat, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rewrite_query(original_query, tid, llm_cfg)

    assert result == original_query

    # 验证降级写入
    calls_with_fallback = [
        c for c in mock_update.call_args_list
        if c.kwargs.get("meta__rewrite_ok") is False
    ]
    assert len(calls_with_fallback) >= 1

    task = rag_task_store.get_task(tid)
    assert task["meta"]["rewrite_ok"] is False


# ============================================================
# retrieve_top5 — 成功路径
# ============================================================

SAMPLE_CANDIDATES = [
    {
        "dataset_id": "ds1",
        "topic": "GDP统计",
        "chunk_id": "c001",
        "content": "2025年北京市GDP达到...",
        "similarity": 0.85,
        "tables": ["gdp_summary"],
        "files": ["report_2025.xlsx"],
        "source_excel": "report_2025.xlsx",
        "trace_available": True,
    },
    {
        "dataset_id": "ds2",
        "topic": "经济指标",
        "chunk_id": "c002",
        "content": "全市地区生产总值...",
        "similarity": 0.72,
        "tables": ["economic_index"],
        "files": ["economic_2025.xlsx"],
        "source_excel": "economic_2025.xlsx",
        "trace_available": False,
    },
]


def test_retrieve_top5_success():
    """混合召回：向量 2 条 + 关键词 0 条 → RRF 融合返回向量候选。"""
    tid = _create_task("北京今年GDP")
    pg_params = {"host": "localhost", "dbname": "testdb"}
    embed_cfg = {"url": "http://embed:9000", "model": "test-embed"}

    with mock.patch("scripts.vector_search_core.search",
                    return_value=SAMPLE_CANDIDATES) as mock_search, \
         mock.patch("scripts.rag_pipeline.keyword_retrieve",
                    return_value=[]) as mock_kw, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.retrieve_top5(
            "北京市 2025 年 GDP 总量", "my_dataset", tid, pg_params, embed_cfg
        )

    assert result == SAMPLE_CANDIDATES
    assert len(result) == 2

    # 验证 search 被正确调用（混合召回：向量路扩大 top_k、无阈值）
    mock_search.assert_called_once()
    call_kwargs = mock_search.call_args.kwargs
    assert call_kwargs["query"] == "北京市 2025 年 GDP 总量"
    assert call_kwargs["dataset"] == "my_dataset"
    assert call_kwargs["top_k"] == 10   # 向量路扩大召回
    assert call_kwargs["threshold"] == 0.45  # 低相似度噪声过滤（串扰靠实体闸门）
    assert call_kwargs["params"] == pg_params
    assert call_kwargs["embed_url"] == "http://embed:9000"
    assert call_kwargs["model"] == "test-embed"
    # 关键词路也被调用
    mock_kw.assert_called_once()

    # 验证 update_task（含 meta__retrieval 统计）
    mock_update.assert_any_call(tid, stage="retrieving")
    mock_update.assert_any_call(tid, artifacts__candidates=SAMPLE_CANDIDATES,
                                meta__retrieval=mock.ANY)

    # 验证 task store
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["candidates"] == SAMPLE_CANDIDATES


# ============================================================
# retrieve_top5 — 零命中
# ============================================================

def test_retrieve_top5_zero_hits_raises():
    """向量检索返回空列表 → 抛出 RuntimeError，stage="failed" + error"""
    tid = _create_task("不存在的查询")
    pg_params = {"host": "localhost", "dbname": "testdb"}
    embed_cfg = {"url": "http://embed:9000", "model": "test-embed"}

    with mock.patch("scripts.vector_search_core.search",
                    return_value=[]) as mock_search, \
         mock.patch("scripts.rag_pipeline.keyword_retrieve",
                    return_value=[]) as mock_kw, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        with pytest.raises(RuntimeError, match="无相关命中"):
            rag_pipeline.retrieve_top5(
                "不存在的查询", None, tid, pg_params, embed_cfg
            )
    mock_kw.assert_called_once()

    # 验证 update_task 写出了失败状态
    mock_update.assert_any_call(tid, stage="retrieving")
    mock_update.assert_any_call(tid, stage="failed",
                                 meta__error="无可匹配的检索结果")

    # 验证 task store
    task = rag_task_store.get_task(tid)
    assert task["stage"] == "failed"
    assert "无可匹配" in (task["meta"]["error"] or "")


# ============================================================
# retrieve_top5 — 函数内 sys.path 操作
# ============================================================

def test_retrieve_top5_does_not_crash_on_reimport():
    """retrieve_top5 内部 import 在重复调用时不应崩溃（幂等性）"""
    tid = _create_task("重复调用测试")
    pg_params = {"host": "localhost", "dbname": "testdb"}
    embed_cfg = {"url": "http://embed:9000", "model": "test-embed"}

    with mock.patch("scripts.vector_search_core.search",
                    return_value=SAMPLE_CANDIDATES):
        result1 = rag_pipeline.retrieve_top5("q1", None, tid, pg_params, embed_cfg)
        result2 = rag_pipeline.retrieve_top5("q2", None, tid, pg_params, embed_cfg)

    assert result1 == SAMPLE_CANDIDATES
    assert result2 == SAMPLE_CANDIDATES


# ============================================================
# rerank_top1 — 成功路径
# ============================================================

def test_rerank_top1_success():
    """Rerank 返回 scored list → 选择最高分候选，标记 meta__rerank_used=True"""
    from scripts.rerank_client import RerankError  # noqa: F401 — needed for clarity
    tid = _create_task("北京今年GDP")
    rerank_cfg = {"url": "http://rerank:7000", "model": "test-rerank"}
    query = "北京市 2025 年 GDP 总量"

    # Rerank returns: index 1 has highest score (0.95), index 0 has 0.72
    scored = [
        {"index": 1, "score": 0.95},
        {"index": 0, "score": 0.72},
    ]

    with mock.patch("scripts.rerank_client.rerank", return_value=scored), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rerank_top1(SAMPLE_CANDIDATES, query, tid, rerank_cfg)

    assert result == SAMPLE_CANDIDATES[1]

    mock_update.assert_any_call(tid, stage="reranking")
    mock_update.assert_any_call(tid, artifacts__best=SAMPLE_CANDIDATES[1],
                                meta__rerank_used=True)

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["best"] == SAMPLE_CANDIDATES[1]
    assert task["meta"]["rerank_used"] is True


# ============================================================
# rerank_top1 — RerankError 降级
# ============================================================

def test_rerank_top1_degrade_on_rerank_error():
    """Rerank 抛出 RerankError → 降级使用 candidates[0]，meta__rerank_used=False"""
    from scripts.rerank_client import RerankError
    tid = _create_task("北京今年GDP")
    rerank_cfg = {"url": "http://rerank:7000", "model": "test-rerank"}
    query = "北京市 2025 年 GDP 总量"

    with mock.patch("scripts.rerank_client.rerank",
                    side_effect=RerankError("rerank service down")), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rerank_top1(SAMPLE_CANDIDATES, query, tid, rerank_cfg)

    assert result == SAMPLE_CANDIDATES[0]

    mock_update.assert_any_call(tid, stage="reranking")
    mock_update.assert_any_call(tid, artifacts__best=SAMPLE_CANDIDATES[0],
                                meta__rerank_used=False)

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["best"] == SAMPLE_CANDIDATES[0]
    assert task["meta"]["rerank_used"] is False


# ============================================================
# rerank_top1 — 通用异常降级
# ============================================================

def test_rerank_top1_degrade_on_generic_exception():
    """Rerank 抛出通用 RuntimeError → 降级使用 candidates[0]，meta__rerank_used=False"""
    tid = _create_task("北京今年GDP")
    rerank_cfg = {"url": "http://rerank:7000", "model": "test-rerank"}
    query = "北京市 2025 年 GDP 总量"

    with mock.patch("scripts.rerank_client.rerank",
                    side_effect=RuntimeError("network timeout")), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.rerank_top1(SAMPLE_CANDIDATES, query, tid, rerank_cfg)

    assert result == SAMPLE_CANDIDATES[0]

    mock_update.assert_any_call(tid, stage="reranking")
    mock_update.assert_any_call(tid, artifacts__best=SAMPLE_CANDIDATES[0],
                                meta__rerank_used=False)

    task = rag_task_store.get_task(tid)
    assert task["meta"]["rerank_used"] is False


# ============================================================
# locate_spec — 辅助：计算 skill 根路径
# ============================================================

def _skill_root():
    """返回 skill 根目录，与 locate_spec 内部计算方式一致。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(rag_pipeline.__file__)))


# ============================================================
# locate_spec — 通过 dataset_id 路径找到
# ============================================================

def test_locate_spec_found_via_dataset_id():
    """第一个 candidate 的 dataset_id 路径存在 → 返回 spec 内容"""
    tid = _create_task("北京GDP")
    spec_content = "# Database Spec for ds1\n\n## Tables\n- gdp_summary\n"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")

    def mock_exists(p):
        return p == ds1_path

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", mock.mock_open(read_data=spec_content)), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == spec_content
    mock_update.assert_any_call(tid, stage="generating_sql")
    mock_update.assert_any_call(tid, artifacts__source_excel="report_2025.xlsx")

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["source_excel"] == "report_2025.xlsx"


# ============================================================
# locate_spec — 通过 source_excel stem 路径找到
# ============================================================

def test_locate_spec_found_via_source_excel_stem():
    """dataset_id 路径不存在，source_excel stem 路径存在 → 返回 spec 内容"""
    tid = _create_task("北京GDP")
    spec_content = "# Database Spec for report_2025\n"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")
    stem_path = os.path.join(root, "data", "report_2025", "database-spec.md")

    def mock_exists(p):
        return p == stem_path  # ds1_path 不存在，stem_path 存在

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", mock.mock_open(read_data=spec_content)), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == spec_content
    mock_update.assert_any_call(tid, artifacts__source_excel="report_2025.xlsx")


# ============================================================
# locate_spec — 未找到
# ============================================================

def test_locate_spec_not_found_returns_empty():
    """所有候选路径都不存在 → 返回空字符串"""
    tid = _create_task("北京GDP")

    with mock.patch("os.path.exists", return_value=False), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == ""
    mock_update.assert_any_call(tid, stage="generating_sql")


# ============================================================
# locate_spec — OSError 跳过
# ============================================================

def test_locate_spec_oserror_skipped():
    """读取 spec 文件时抛出 OSError → 跳过该路径，继续尝试下一个"""
    tid = _create_task("北京GDP")
    spec_content = "# Spec from ds2 candidate\n"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")
    ds2_path = os.path.join(root, "data", "ds2", "database-spec.md")

    def mock_exists(p):
        return p in (ds1_path, ds2_path)

    m_open = mock.mock_open(read_data=spec_content)

    def mock_open_side_effect(path, *args, **kwargs):
        if path == ds1_path:
            raise OSError("Permission denied")
        return m_open()

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", side_effect=mock_open_side_effect), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == spec_content
    mock_update.assert_any_call(tid, stage="generating_sql")
    mock_update.assert_any_call(tid, artifacts__source_excel="economic_2025.xlsx")


# ============================================================
# locate_spec — MinIO 优先读取
# ============================================================

class _FakeMinioResponse:
    """模拟 minio get_object 响应：可 read/close/release_conn。"""

    def __init__(self, content):
        self._content = content

    def read(self, *a, **kw):
        return self._content

    def close(self):
        pass

    def release_conn(self):
        pass


MINIO_CFG = {
    "endpoint": "127.0.0.1:9000",
    "access_key": "admin",
    "secret_key": "secret",
    "bucket": "excel-assets",
}


def test_locate_spec_found_via_minio():
    """minio_cfg 提供且 MinIO 对象存在 → 返回 MinIO 中的 spec 内容，不读本地"""
    tid = _create_task("北京GDP")
    spec_content = "# Database Spec from MinIO\n\n## Tables\n- gdp_summary\n"

    fake_client = mock.Mock()
    fake_client.get_object.return_value = _FakeMinioResponse(spec_content.encode("utf-8"))

    with mock.patch("minio.Minio", return_value=fake_client) as mock_minio, \
         mock.patch("os.path.exists", return_value=False) as mock_exists, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid, MINIO_CFG)

    assert result == spec_content
    fake_client.get_object.assert_called_once_with("excel-assets", "ds1/database-spec.md")
    mock_minio.assert_called_once_with(
        "127.0.0.1:9000",
        access_key="admin",
        secret_key="secret",
        secure=False,
    )
    mock_exists.assert_not_called()
    mock_update.assert_any_call(tid, artifacts__source_excel="report_2025.xlsx")


def test_locate_spec_minio_fails_falls_back_local():
    """MinIO 读取抛异常 → 回退本地 data/ 路径"""
    tid = _create_task("北京GDP")
    spec_content = "# Database Spec from Local\n"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")

    fake_client = mock.Mock()
    fake_client.get_object.side_effect = RuntimeError("minio down")

    def mock_exists(p):
        return p == ds1_path

    with mock.patch("minio.Minio", return_value=fake_client), \
         mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", mock.mock_open(read_data=spec_content)), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid, MINIO_CFG)

    assert result == spec_content
    mock_update.assert_any_call(tid, artifacts__source_excel="report_2025.xlsx")


def test_locate_spec_minio_empty_content_falls_back_local():
    """MinIO 对象内容为空 → 回退本地 data/ 路径"""
    tid = _create_task("北京GDP")
    spec_content = "# Database Spec from Local\n"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")

    fake_client = mock.Mock()
    fake_client.get_object.return_value = _FakeMinioResponse(b"")

    def mock_exists(p):
        return p == ds1_path

    with mock.patch("minio.Minio", return_value=fake_client), \
         mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", mock.mock_open(read_data=spec_content)), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid, MINIO_CFG)

    assert result == spec_content


# ============================================================
# validate_select_sql — valid SELECT cases
# ============================================================

def test_validate_select_sql_valid_select():
    """合法的 SELECT 语句返回 True"""
    assert rag_pipeline.validate_select_sql("SELECT * FROM gdp_summary") is True


def test_validate_select_sql_trailing_semicolon_passes():
    """末尾分号允许"""
    assert rag_pipeline.validate_select_sql("SELECT * FROM t;") is True


def test_validate_select_sql_leading_comment_then_select_passes():
    """前导 -- 注释后跟 SELECT 通过（comment-stripping path）"""
    assert rag_pipeline.validate_select_sql("-- 这是注释\nSELECT * FROM t") is True


def test_validate_select_sql_multiline_select_passes():
    """多行 SELECT 合法"""
    assert rag_pipeline.validate_select_sql(
        "SELECT a, b\nFROM t\nWHERE c > 0"
    ) is True


# ============================================================
# validate_select_sql — None / empty / whitespace
# ============================================================

def test_validate_select_sql_none_fails():
    """None 返回 False"""
    assert rag_pipeline.validate_select_sql(None) is False


def test_validate_select_sql_empty_fails():
    """空字符串返回 False"""
    assert rag_pipeline.validate_select_sql("") is False


def test_validate_select_sql_whitespace_only_fails():
    """纯空白返回 False"""
    assert rag_pipeline.validate_select_sql("   \n  \t  ") is False


# ============================================================
# validate_select_sql — non-SELECT statements
# ============================================================

@pytest.mark.parametrize("bad_sql", [
    "UPDATE t SET a=1",
    "DELETE FROM t",
    "INSERT INTO t VALUES (1)",
    "DROP TABLE t",
    "ALTER TABLE t ADD COLUMN x INT",
    "TRUNCATE t",
    "CREATE TABLE t (id INT)",
    "GRANT SELECT ON t TO u",
    "COPY t FROM '/tmp/d.csv'",
    "VACUUM t",
    "BEGIN",
    "COMMIT",
])
def test_validate_select_sql_non_select_fails(bad_sql):
    """非 SELECT 语句返回 False"""
    assert rag_pipeline.validate_select_sql(bad_sql) is False


# ============================================================
# validate_select_sql — blacklist keyword inside valid prefix
# ============================================================

def test_validate_select_sql_blacklist_keyword_inside_fails():
    """SELECT 中包含黑名单关键字返回 False"""
    assert rag_pipeline.validate_select_sql(
        "SELECT * FROM t; DROP TABLE t"
    ) is False


# ============================================================
# validate_select_sql — multi-statement
# ============================================================

def test_validate_select_sql_mid_semicolon_fails():
    """中间有分号（多语句）返回 False"""
    assert rag_pipeline.validate_select_sql(
        "SELECT * FROM t; SELECT * FROM u"
    ) is False


def test_validate_select_sql_single_trailing_semicolon_only():
    """全程只有一个末尾分号 → 合法（已由 trailing_semicolon_passes 覆盖）"""
    assert rag_pipeline.validate_select_sql("SELECT 1;") is True


# ============================================================
# validate_select_sql — comments
# ============================================================

def test_validate_select_sql_dash_dash_comment_fails():
    """含 -- 注释返回 False"""
    assert rag_pipeline.validate_select_sql(
        "SELECT * -- comment\nFROM t"
    ) is False


def test_validate_select_sql_slash_star_comment_fails():
    """含 /* */ 注释返回 False"""
    assert rag_pipeline.validate_select_sql(
        "SELECT * FROM /* comment */ t"
    ) is False


# ============================================================
# validate_select_sql — injection patterns
# ============================================================

def test_validate_select_sql_pg_sleep_fails():
    """含 pg_sleep 返回 False"""
    assert rag_pipeline.validate_select_sql(
        "SELECT pg_sleep(10)"
    ) is False


def test_validate_select_sql_information_schema_fails():
    """含 information_schema 返回 False"""
    assert rag_pipeline.validate_select_sql(
        "SELECT * FROM information_schema.tables"
    ) is False


def test_validate_select_sql_into_outfile_fails():
    """含 INTO OUTFILE 返回 False"""
    assert rag_pipeline.validate_select_sql(
        "SELECT * INTO OUTFILE '/tmp/d.csv' FROM t"
    ) is False


# ============================================================
# validate_select_sql — blacklist identifier regression (Fix 2)
# negative-assertion form must NOT match identifiers containing keywords
# ============================================================

@pytest.mark.parametrize("valid_sql", [
    "SELECT * FROM update_record",
    "SELECT * FROM last_update",
    "SELECT * FROM updated_at",
    "SELECT * FROM delete_flag",
    "SELECT * FROM create_date",
    "SELECT * FROM drop_shipments",   # DROP as part of identifier
    "SELECT * FROM insert_log",
    "SELECT * FROM alter_ego",
    "SELECT * FROM truncate_history",
    "SELECT * FROM grant_info",
    "SELECT * FROM copy_queue",
    "SELECT * FROM vacuum_state",
])
def test_validate_select_sql_blacklist_not_match_identifiers(valid_sql):
    """黑名单关键字作为标识符子串时不应误匹配（负向断言）"""
    assert rag_pipeline.validate_select_sql(valid_sql) is True


# ============================================================
# validate_select_sql — WITH CTE support (Fix 1)
# ============================================================

def test_validate_select_sql_with_cte_select_passes():
    """WITH ... SELECT（只读 CTE）应通过"""
    assert rag_pipeline.validate_select_sql(
        "WITH regional_avg AS (SELECT region, AVG(gdp) FROM t GROUP BY region) SELECT * FROM regional_avg"
    ) is True


def test_validate_select_sql_with_cte_lowercase_passes():
    """小写 with ... select 应通过"""
    assert rag_pipeline.validate_select_sql(
        "with cte as (select 1) select * from cte"
    ) is True


def test_validate_select_sql_with_cte_trailing_semicolon_passes():
    """WITH ... SELECT 末尾分号应通过"""
    assert rag_pipeline.validate_select_sql(
        "WITH x AS (SELECT 1) SELECT * FROM x;"
    ) is True


def test_validate_select_sql_with_cte_delete_body_fails():
    """WITH 体内含 DELETE → 黑名单拒绝"""
    assert rag_pipeline.validate_select_sql(
        "WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x"
    ) is False


def test_validate_select_sql_with_cte_pg_sleep_fails():
    """WITH 体内含 pg_sleep → 注入拒绝"""
    assert rag_pipeline.validate_select_sql(
        "WITH x AS (SELECT pg_sleep(1)) SELECT * FROM x"
    ) is False


def test_validate_select_sql_with_cte_no_main_select_fails():
    """WITH 无主 SELECT → 拒绝"""
    assert rag_pipeline.validate_select_sql(
        "WITH x AS (SELECT 1)"
    ) is False


# ============================================================
# validate_sql_semantics — 多业务维度 GROUP BY 拦截（安全网）
# ============================================================

def test_validate_sql_semantics_empty_fails():
    """空 SQL → 拒绝"""
    ok, _ = rag_pipeline.validate_sql_semantics("", "问题")
    assert ok is False


def test_validate_sql_semantics_cross_join_fails():
    """CROSS JOIN → 拒绝（原有规则保持）"""
    ok, reason = rag_pipeline.validate_sql_semantics(
        "SELECT a FROM t1 CROSS JOIN t2", "问题"
    )
    assert ok is False
    assert "CROSS JOIN" in reason


def test_validate_sql_semantics_three_dim_group_by_passes():
    """3 个业务维度同时 GROUP BY（如 酒店×渠道×会员）→ 放行

    语义校验只拦 CROSS JOIN 等结构性问题；多维组合行的完整性由 SQL 生成
    prompt（规则 7）约束 + summarize 行窗口（rows[:50]）保障，此处不硬拦。
    """
    sql = (
        "SELECT hm.hotel_name, bt.booking_channel, gi.membership_level, "
        "ROUND(SUM(bt.confirmed_revenue), 2) AS total_revenue "
        "FROM booking_transactions bt "
        "JOIN hotel_master hm ON bt.hotel_id = hm.hotel_id "
        "JOIN guest_info gi ON bt.guest_id = gi.guest_id "
        "GROUP BY hm.hotel_name, bt.booking_channel, gi.membership_level "
        "ORDER BY total_revenue DESC"
    )
    ok, _ = rag_pipeline.validate_sql_semantics(sql, "主要渠道和会员等级分别是什么")
    assert ok is True


def test_validate_sql_semantics_two_dim_crosstab_passes():
    """合法的 2 维交叉表（渠道×会员）→ 放行"""
    ok, _ = rag_pipeline.validate_sql_semantics(
        "SELECT bt.booking_channel, gi.membership_level, SUM(x) "
        "FROM t bt JOIN g gi ON 1=1 GROUP BY bt.booking_channel, gi.membership_level",
        "问题"
    )
    assert ok is True


def test_validate_sql_semantics_dim_plus_time_passes():
    """维度 + 时间列（渠道×日期趋势）→ 时间列不计入，放行"""
    ok, _ = rag_pipeline.validate_sql_semantics(
        "SELECT bt.booking_channel, bt.check_in_date, SUM(x) "
        "FROM t bt GROUP BY bt.booking_channel, bt.check_in_date",
        "问题"
    )
    assert ok is True


def test_validate_sql_semantics_grouping_sets_passes():
    """GROUPING SETS 多维度汇总 → 括号内整体跳过，放行"""
    ok, _ = rag_pipeline.validate_sql_semantics(
        "SELECT hotel_id, booking_channel, membership_level, SUM(x) "
        "FROM t GROUP BY GROUPING SETS "
        "((hotel_id, booking_channel), (hotel_id, membership_level), ())",
        "问题"
    )
    assert ok is True


def test_validate_sql_semantics_ordinal_group_by_passes():
    """GROUP BY 1,2 序号列 → 不误判为维度，放行"""
    ok, _ = rag_pipeline.validate_sql_semantics(
        "SELECT a, b, c, SUM(x) FROM t GROUP BY 1, 2, 3", "问题"
    )
    assert ok is True


def test_validate_sql_semantics_no_group_by_passes():
    """无 GROUP BY → 放行"""
    ok, _ = rag_pipeline.validate_sql_semantics(
        "SELECT SUM(x) FROM t WHERE a > 0", "问题"
    )
    assert ok is True


def test_validate_sql_semantics_unbalanced_quotes_fails():
    """双引号数量为奇数（引号未闭合，如 "import_volume 丢右引号）→ 拒绝"""
    ok, reason = rag_pipeline.validate_sql_semantics(
        'SELECT "station_name", "year", "import_volume\nFROM t', "问题"
    )
    assert ok is False
    assert "引号" in reason


def test_validate_sql_semantics_balanced_quotes_passes():
    """双引号成对 → 放行"""
    ok, _ = rag_pipeline.validate_sql_semantics(
        'SELECT "station_name" FROM "schema"."tbl"', "问题"
    )
    assert ok is True


def test_regenerate_sql_with_error_success():
    """注入 PG 错误 → LLM 修复 SQL → 通过校验返回"""
    tid = _create_task("LNG排名")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.2, "max_tokens": 2000, "timeout": 120}
    fixed_sql = 'SELECT "station_name", "year", "import_volume" FROM "s"."lng_import_forecast"'
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=fixed_sql) as mock_chat:
        result = rag_pipeline.regenerate_sql_with_error(
            "排名问题", "说明书", 'SELECT "x" FROM "s"."t"',
            'trailing junk after numeric literal', tid, llm_cfg,
            schema="s", tables=["lng_import_forecast"])
    assert result == fixed_sql
    prompt = mock_chat.call_args.kwargs["messages"][1]["content"]
    assert "trailing junk" in prompt  # PG 错误信息已注入重试 prompt


def test_regenerate_sql_with_error_bad_sql_returns_none():
    """重试仍生成非法 SQL → None（调用方回退原错误信息）"""
    tid = _create_task("排名")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.2, "max_tokens": 2000, "timeout": 120}
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="DROP TABLE t"):
        result = rag_pipeline.regenerate_sql_with_error(
            "问题", "说明书", "SELECT 1", "err", tid, llm_cfg,
            schema="s", tables=["t"])
    assert result is None


# ============================================================
# generate_sql — success
# ============================================================

def test_generate_sql_success():
    """LLM 正常返回 SQL → 写入 artifacts__sql 并返回"""
    tid = _create_task("北京GDP是多少")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    returned_sql = "SELECT SUM(gdp) FROM gdp_summary WHERE city='北京'"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=returned_sql) as mock_chat, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.generate_sql(
            "北京GDP是多少", "## Tables: gdp_summary", tid, llm_cfg
        )

    assert result == returned_sql
    mock_chat.assert_called_once()
    mock_update.assert_any_call(tid, stage="generating_sql")
    mock_update.assert_any_call(tid, artifacts__sql=returned_sql)

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["sql"] == returned_sql


# ============================================================
# generate_sql — Markdown fence stripping
# ============================================================

def test_generate_sql_markdown_fence_stripping():
    """LLM 返回 ```sql ... ``` 包裹 → 去除 fence 后返回"""
    tid = _create_task("北京GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    raw = "```sql\nSELECT * FROM t\n```"
    expected = "SELECT * FROM t"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=raw), \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.generate_sql(
            "q", "spec", tid, llm_cfg
        )

    assert result == expected
    mock_update.assert_any_call(tid, artifacts__sql=expected)


# ============================================================
# generate_sql — call_chat exception
# ============================================================

def test_generate_sql_call_chat_exception_raises():
    """call_chat 异常 → RuntimeError + stage='failed'"""
    tid = _create_task("北京GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3}

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    side_effect=RuntimeError("LLM timeout")):
        with pytest.raises(RuntimeError, match="SQL 生成失败"):
            rag_pipeline.generate_sql("q", "spec", tid, llm_cfg)

    task = rag_task_store.get_task(tid)
    assert task["stage"] == "failed"
    assert "SQL 生成失败" in (task["meta"]["error"] or "")


# ============================================================
# generate_sql — empty LLM output
# ============================================================

def test_generate_sql_empty_output_raises():
    """LLM 返回空或空白 → RuntimeError + stage='failed'"""
    tid = _create_task("北京GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3}

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="   \n  "):
        with pytest.raises(RuntimeError, match="空内容"):
            rag_pipeline.generate_sql("q", "spec", tid, llm_cfg)

    task = rag_task_store.get_task(tid)
    assert task["stage"] == "failed"
    assert "空内容" in (task["meta"]["error"] or "")


# ============================================================
# generate_sql — invalid SQL (validation failure)
# ============================================================

def test_generate_sql_invalid_sql_raises():
    """LLM 返回 DELETE 等非法 SQL → validate 不通过 → RuntimeError"""
    tid = _create_task("北京GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3}

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="DELETE FROM t WHERE 1=1"):
        with pytest.raises(RuntimeError, match="校验"):
            rag_pipeline.generate_sql("q", "", tid, llm_cfg)

    task = rag_task_store.get_task(tid)
    assert task["stage"] == "failed"
    assert "校验" in (task["meta"]["error"] or "")


# ============================================================
# generate_sql — empty spec_content
# ============================================================

def test_generate_sql_with_empty_spec():
    """spec_content 为空字符串时不崩溃"""
    tid = _create_task("简单查询")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3}
    returned_sql = "SELECT 1"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=returned_sql):
        result = rag_pipeline.generate_sql("简单查询", "", tid, llm_cfg)

    assert result == returned_sql


# ============================================================
# execute_query — success with rows
# ============================================================

def test_execute_query_success_with_rows():
    """正常连接并返回行数据 → 返回 (columns, rows)，写入 artifacts"""
    tid = _create_task("北京GDP")
    pg_params = {"database": "excel_qa", "host": "localhost", "port": 5432,
                 "user": "user", "password": "pass"}
    fake_rows = [("北京", 5000), ("上海", 4500)]
    fake_columns = ["city", "gdp"]

    # 构建 context manager mock 链
    mock_cursor = mock.MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.__exit__.return_value = False
    mock_cursor.fetchmany.return_value = fake_rows
    mock_cursor.description = [("city",), ("gdp",)]

    mock_conn = mock.MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.__exit__.return_value = False
    mock_conn.cursor.return_value = mock_cursor

    mock_psycopg_connect = mock.MagicMock()
    mock_psycopg_connect.return_value = mock_conn

    with mock.patch("scripts.rag_pipeline.psycopg.connect",
                    mock_psycopg_connect):
        cols, rows = rag_pipeline.execute_query(
            "SELECT city, gdp FROM t", tid, pg_params
        )

    assert cols == fake_columns
    assert rows == fake_rows

    # 验证 connect 参数
    call_kwargs = mock_psycopg_connect.call_args.kwargs
    assert call_kwargs["dbname"] == "excel_qa"
    assert call_kwargs["host"] == "localhost"
    assert call_kwargs["autocommit"] is True

    # 验证 cursor 的操作
    mock_cursor.execute.assert_any_call("SET statement_timeout = '30s'")
    mock_cursor.execute.assert_any_call("SELECT city, gdp FROM t")
    mock_cursor.fetchmany.assert_called_with(500)

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["columns"] == fake_columns
    assert task["artifacts"]["rows"] == fake_rows


# ============================================================
# execute_query — success with empty rows
# ============================================================

def test_execute_query_success_empty_rows():
    """查询无结果 → columns 保留，rows=[]"""
    tid = _create_task("空查询")
    pg_params = {"database": "excel_qa", "host": "localhost", "port": 5432,
                 "user": "user", "password": "pass"}
    fake_columns = ["city", "gdp"]

    mock_cursor = mock.MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.__exit__.return_value = False
    mock_cursor.fetchmany.return_value = []
    mock_cursor.description = [("city",), ("gdp",)]

    mock_conn = mock.MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.__exit__.return_value = False
    mock_conn.cursor.return_value = mock_cursor

    mock_psycopg_connect = mock.MagicMock()
    mock_psycopg_connect.return_value = mock_conn

    with mock.patch("scripts.rag_pipeline.psycopg.connect",
                    mock_psycopg_connect):
        cols, rows = rag_pipeline.execute_query(
            "SELECT city, gdp FROM t WHERE 1=0", tid, pg_params
        )

    assert cols == fake_columns
    assert rows == []

    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["columns"] == fake_columns
    assert task["artifacts"]["rows"] == []


# ============================================================
# execute_query — psycopg.Error
# ============================================================

def test_execute_query_psycopg_error_raises():
    """psycopg.Error → RuntimeError + stage='failed'"""
    tid = _create_task("错误查询")
    pg_params = {"database": "excel_qa", "host": "localhost", "port": 5432,
                 "user": "user", "password": "pass"}

    import psycopg
    mock_psycopg_connect = mock.MagicMock(
        side_effect=psycopg.Error("connection refused")
    )

    with mock.patch("scripts.rag_pipeline.psycopg.connect",
                    mock_psycopg_connect):
        with pytest.raises(RuntimeError, match="查询执行失败"):
            rag_pipeline.execute_query("SELECT 1", tid, pg_params)

    task = rag_task_store.get_task(tid)
    assert task["stage"] == "failed"
    assert "查询执行失败" in (task["meta"]["error"] or "")


# ============================================================
# qualify_table_names — 裸表名 → schema 限定
# ============================================================

def test_qualify_table_names_qualifies_bare_tables():
    """SQL 中的裸表名 → 替换为 "schema"."表名" 完整限定"""
    sql = "SELECT 地区, SUM(确认收入) FROM 订单事实表 GROUP BY 地区"
    result = rag_pipeline.qualify_table_names(
        sql, ["订单事实表", "客户维度表"], "智能问数测试数据_随机"
    )
    assert result == (
        'SELECT 地区, SUM(确认收入) FROM "智能问数测试数据_随机"."订单事实表" '
        'GROUP BY 地区'
    )


def test_qualify_table_names_skips_already_qualified():
    """已带 schema 限定的表名 → 不重复替换"""
    sql = 'SELECT * FROM "智能问数测试数据_随机"."订单事实表"'
    result = rag_pipeline.qualify_table_names(
        sql, ["订单事实表"], "智能问数测试数据_随机"
    )
    assert result == sql


def test_qualify_table_names_skips_unrelated_tables():
    """表清单之外的标识符（列名/字符串）→ 不受影响"""
    sql = "SELECT 订单事实表说明 FROM 订单事实表 WHERE 备注 = '订单事实表'"
    result = rag_pipeline.qualify_table_names(
        sql, ["订单事实表"], "ds"
    )
    assert result == (
        'SELECT 订单事实表说明 FROM "ds"."订单事实表" WHERE 备注 = \'订单事实表\''
    )


def test_qualify_table_names_empty_tables_noop():
    """tables 为空 → SQL 原样返回"""
    sql = "SELECT 1 FROM 订单事实表"
    assert rag_pipeline.qualify_table_names(sql, [], "ds") == sql
    assert rag_pipeline.qualify_table_names(sql, None, "ds") == sql


# ============================================================
# execute_query — tables/schema 限定后执行
# ============================================================

def test_execute_query_qualifies_tables_before_execute():
    """传入 tables/schema → 执行前 SQL 已做 schema 限定"""
    tid = _create_task("限定查询")
    pg_params = {"database": "excel_qa", "host": "localhost", "port": 5432,
                 "user": "user", "password": "pass"}

    mock_cursor = mock.MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.__exit__.return_value = False
    mock_cursor.fetchmany.return_value = [["华东"]]
    mock_cursor.description = [("地区",)]

    mock_conn = mock.MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.__exit__.return_value = False
    mock_conn.cursor.return_value = mock_cursor

    with mock.patch("scripts.rag_pipeline.psycopg.connect",
                    return_value=mock_conn):
        rag_pipeline.execute_query(
            "SELECT 地区 FROM 订单事实表", tid, pg_params,
            tables=["订单事实表"], schema="智能问数测试数据_随机"
        )

    qualified_sql = 'SELECT 地区 FROM "智能问数测试数据_随机"."订单事实表"'
    mock_cursor.execute.assert_any_call(qualified_sql)# ============================================================
# summarize_answer — success
# ============================================================

def test_summarize_answer_success():
    """LLM 正常返回答案 → stage='done', meta__answer_ok=True"""
    tid = _create_task("北京GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    best = {"topic": "GDP统计", "source_excel": "report_2025.xlsx"}
    columns = ["city", "gdp"]
    rows = [["北京", 5000]]
    sql = "SELECT city, gdp FROM t"
    answer_text = "北京市2025年GDP总量为5000亿元。"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=answer_text) as mock_chat, \
         mock.patch("scripts.rag_pipeline.update_task",
                    wraps=rag_pipeline.update_task) as mock_update:
        result = rag_pipeline.summarize_answer(
            "北京GDP是多少", best, columns, rows, sql, tid, llm_cfg
        )

    assert result == answer_text
    mock_chat.assert_called_once()
    mock_update.assert_any_call(tid, stage="summarizing")
    mock_update.assert_any_call(tid, stage="done", artifacts__answer=answer_text,
                                 meta__answer_ok=True)

    task = rag_task_store.get_task(tid)
    assert task["stage"] == "done"
    assert task["artifacts"]["answer"] == answer_text
    assert task["meta"]["answer_ok"] is True


# ============================================================
# summarize_answer — empty LLM output → fallback JSON
# ============================================================

def test_summarize_answer_empty_output_fallback():
    """LLM 返回空 → 降级 JSON，stage='done', meta__answer_ok=False"""
    tid = _create_task("北京GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3}
    best = {"topic": "GDP统计", "source_excel": "report_2025.xlsx"}
    columns = ["city", "gdp"]
    rows = [["北京", 5000]]
    sql = "SELECT city, gdp FROM t"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="   \n  "):
        result = rag_pipeline.summarize_answer(
            "北京GDP是多少", best, columns, rows, sql, tid, llm_cfg
        )

    # 应为 JSON fallback
    assert isinstance(result, str)
    parsed = json.loads(result)
    assert parsed["question"] == "北京GDP是多少"
    assert parsed["topic"] == "GDP统计"

    task = rag_task_store.get_task(tid)
    assert task["stage"] == "done"
    assert task["meta"]["answer_ok"] is False
    assert "答案整理失败" in (task["meta"]["error"] or "")


# ============================================================
# summarize_answer — exception → fallback JSON
# ============================================================

def test_summarize_answer_exception_fallback():
    """call_chat 异常 → 降级 JSON，meta__answer_ok=False"""
    tid = _create_task("北京GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3}
    best = {"topic": "GDP统计", "source_excel": "report_2025.xlsx"}
    columns = ["city", "gdp"]
    rows = []
    sql = "SELECT city, gdp FROM t"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    side_effect=RuntimeError("LLM crash")):
        result = rag_pipeline.summarize_answer(
            "北京GDP是多少", best, columns, rows, sql, tid, llm_cfg
        )

    parsed = json.loads(result)
    assert parsed["question"] == "北京GDP是多少"

    task = rag_task_store.get_task(tid)
    assert task["meta"]["answer_ok"] is False
    assert task["meta"]["error"] is not None


# ============================================================
# summarize_answer — empty rows
# ============================================================

def test_summarize_answer_empty_rows():
    """rows 为空时 LLM 正常返回"""
    tid = _create_task("不存在的数据")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3}
    best = {"topic": "未知", "source_excel": "unknown.xlsx"}
    columns = ["city", "gdp"]
    rows = []
    sql = "SELECT city, gdp FROM t WHERE 1=0"
    answer_text = "未找到相关数据。"

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=answer_text):
        result = rag_pipeline.summarize_answer(
            "不存在的数据", best, columns, rows, sql, tid, llm_cfg
        )

    assert result == answer_text
    task = rag_task_store.get_task(tid)
    assert task["meta"]["answer_ok"] is True


# ============================================================
# validate_sql_semantics — 禁 CROSS JOIN
# ============================================================

def test_validate_sql_semantics_metric_alignment_pass():
    """问题含指标词且 SELECT 命中同指标 → 通过"""
    sql = 'SELECT "地区", SUM("确认收入") FROM "订单事实表" GROUP BY "地区" ORDER BY SUM("确认收入") DESC'
    assert rag_pipeline.validate_sql_semantics(sql, "哪个地区的确认收入最高？") == (True, "")


def test_validate_sql_semantics_cross_join_fails():
    """SQL 含 CROSS JOIN → 拒绝"""
    sql = 'SELECT a."渠道", b."会员" FROM t1 a CROSS JOIN t2 b'
    ok, reason = rag_pipeline.validate_sql_semantics(sql, "渠道和会员分布")
    assert ok is False
    assert "CROSS JOIN" in reason


def test_validate_sql_semantics_no_metric_word_passes():
    """问题无指标词（如清单查询）→ 通过"""
    sql = 'SELECT * FROM "客户维度表" LIMIT 5'
    assert rag_pipeline.validate_sql_semantics(sql, "有哪些客户？") == (True, "")


def test_validate_sql_semantics_empty_sql_fails():
    """空 SQL → 拒绝"""
    assert rag_pipeline.validate_sql_semantics("", "测试") == (False, "SQL 为空")


def test_generate_sql_retries_on_table_validation_fail():
    """首次表名校验失败时带原因重生成；重生成通过则采用新 SQL"""
    tid = _create_task("哪个区域的确认收入最高？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    bad_sql = 'SELECT "区域", SUM("确认收入") FROM "不存在的表" GROUP BY "区域"'
    good_sql = 'SELECT "区域", SUM("确认收入") FROM "预订事实表" GROUP BY "区域"'
    calls = {"n": 0}

    def fake_chat(messages, url=None, model=None, temperature=None,
                  max_tokens=None, timeout=None):
        calls["n"] += 1
        return good_sql if calls["n"] > 1 else bad_sql

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    side_effect=fake_chat):
        result = rag_pipeline.generate_sql(
            "哪个区域的确认收入最高？", "# spec", tid, llm_cfg,
            schema="test_schema", tables=["预订事实表"],
        )

    assert calls["n"] == 2, f"expected 2 LLM calls, got {calls['n']}"
    assert "不存在的表" not in result
    assert "预订事实表" in result


# ============================================================
# 混合召回：RRF 融合 + 关键词提取（Hybrid Search）
# ============================================================

def test_rrf_fusion_combines_rankings():
    """RRF 融合：两路排序合并，两路都命中的排前面。"""
    from scripts.rag_pipeline import rrf_fusion
    vector = ["a", "b", "c"]          # 向量召回顺序
    keyword = ["b", "d", "a"]         # 关键词召回顺序
    fused = rrf_fusion([vector, keyword], k=60)
    assert fused[0] == "b"  # 两路都出现且排名高 → 第一
    assert set(fused[:3]) == {"a", "b", "d"}  # 双路命中优先于单路


def test_rrf_fusion_single_list_keeps_order():
    """单路召回时 RRF 保持原顺序。"""
    from scripts.rag_pipeline import rrf_fusion
    assert rrf_fusion([["x", "y", "z"]], k=60) == ["x", "y", "z"]


def test_extract_keyword_terms_chinese():
    """中文查询拆词：去掉停用词后保留业务词。"""
    from scripts.rag_pipeline import extract_keyword_terms
    terms = extract_keyword_terms("2025年网络设备销售订单总数是多少？")
    assert terms, "应提取出关键词"
    # 停用词/标点/年份被过滤
    assert "是多少" not in terms and "？" not in terms


def test_extract_keyword_terms_prefers_real_entities():
    """传入真实实体词表时，优先匹配实体词（如 网络设备）。"""
    from scripts.rag_pipeline import extract_keyword_terms
    vocab = ["网络设备", "工业智能网关", "企业路由器", "华东", "战略客户"]
    terms = extract_keyword_terms("2025年网络设备销售订单总数是多少？", vocab_terms=vocab)
    assert "网络设备" in terms


# ============================================================
# SQL 生成温度（确定性任务应低温）+ 表清单按 schema 隔离
# ============================================================

def test_generate_sql_uses_low_sql_temperature():
    """SQL 生成使用专用低温（SQL_TEMPERATURE），而非统一 0.3。"""
    tid = _create_task("全国管道总里程是多少？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    sql_out = "SELECT SUM(total_mileage) FROM fact_pipeline_province;"
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value=sql_out) as mock_chat:
        rag_pipeline.generate_sql("全国管道总里程是多少？", "说明书内容", tid, llm_cfg,
                                  schema="pipeline_mileage", tables=["fact_pipeline_province"])
    assert mock_chat.call_count >= 1
    for call in mock_chat.call_args_list:
        kwargs = call.kwargs
        temp = kwargs.get("temperature", kwargs[1].get("temperature") if len(call.args) > 1 else None)
        if temp is None:
            temp = call.args[1].get("temperature") if len(call.args) > 1 else None
        assert temp == rag_pipeline.SQL_TEMPERATURE, \
            f"SQL 生成温度应为 {rag_pipeline.SQL_TEMPERATURE}，实际 {temp}"


def test_generate_sql_retry_uses_low_temperature():
    """SQL 语义校验失败重生成时同样使用低温。"""
    tid = _create_task("2026年上半年各地区销售目标完成率是多少？")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    def _side_effect(**kwargs):
        # 第一次：语义校验会失败（含 CROSS JOIN）；第二次：合法
        return "SELECT * FROM t1 CROSS JOIN t2;" if kwargs["temperature"] == 0.3 else \
            "SELECT COUNT(*) FROM t1;"
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    side_effect=_side_effect) as mock_chat:
        # 语义校验对 "SELECT * FROM t1 CROSS JOIN t2" 应失败触发重试
        try:
            rag_pipeline.generate_sql("2026年上半年各地区销售目标完成率是多少？",
                                      "说明书", tid, llm_cfg,
                                      schema="酒店经营数据", tables=["t1", "t2"])
        except Exception:
            pass
    temps = [c.kwargs.get("temperature") for c in mock_chat.call_args_list]
    assert temps, "应至少有一次 LLM 调用"
    assert all(t == rag_pipeline.SQL_TEMPERATURE for t in temps), \
        f"所有 SQL 生成调用（含重试）应使用 {rag_pipeline.SQL_TEMPERATURE}，实际 {temps}"


def test_filter_tables_for_schema_isolates_cross_dataset():
    """表清单按 schema 过滤：跨数据集候选的表不得混入。"""
    candidates = [
        {"dataset_id": "酒店经营数据", "topic": "预订记录", "tables": ["dim_hotel", "fact_reservation"]},
        {"dataset_id": "酒店经营数据", "topic": "月度目标", "tables": ["monthly_target"]},
        # 跨数据集污染源：网络设备销售的表
        {"dataset_id": "网络设备销售", "topic": "订单销售明细", "tables": ["fact_order", "dim_product"]},
    ]
    tables = rag_pipeline.filter_tables_for_schema(candidates, "酒店经营数据")
    assert "fact_order" not in tables, "跨数据集的 fact_order 不得混入酒店数据表清单"
    assert "dim_product" not in tables
    assert {"dim_hotel", "fact_reservation", "monthly_target"} <= set(tables)


def test_filter_tables_for_schema_none_keeps_all():
    """schema 未确定时保留全部候选表（自动路由场景）。"""
    candidates = [
        {"dataset_id": "酒店经营数据", "topic": "预订记录", "tables": ["dim_hotel"]},
        {"dataset_id": "网络设备销售", "topic": "订单明细", "tables": ["fact_order"]},
    ]
    tables = rag_pipeline.filter_tables_for_schema(candidates, None)
    assert "dim_hotel" in tables and "fact_order" in tables


def test_filter_tables_for_schema_dedups():
    """表清单去重：同一表多 chunk 重复出现只保留一次。"""
    candidates = [
        {"dataset_id": "酒店经营数据", "topic": "预订记录", "tables": ["dim_hotel", "fact_reservation"]},
        {"dataset_id": "酒店经营数据", "topic": "酒店基本信息", "tables": ["dim_hotel"]},
    ]
    tables = rag_pipeline.filter_tables_for_schema(candidates, "酒店经营数据")
    assert tables == sorted(set(tables)), "表清单应去重"


# ============================================================
# locate_spec — 按 schema 隔离（防跨数据集取错说明书）
# ============================================================

def test_locate_spec_schema_priority():
    """指定 schema 时优先取该数据集的说明书（candidates 顺序不同也取对）。"""
    tid = _create_task("2026上半年销售目标完成率")
    spec_hotel = "# 酒店经营数据说明书\nfact_reservation"
    spec_net = "# 网络设备销售说明书\nfact_order"

    root = _skill_root()
    hotel_path = os.path.join(root, "data", "酒店经营数据", "database-spec.md")
    net_path = os.path.join(root, "data", "网络设备销售", "database-spec.md")

    # 注意顺序：candidates[0] 是网络设备销售（错误候选），schema 指定酒店
    candidates = [
        {"dataset_id": "网络设备销售", "topic": "销售人员业绩分析",
         "source_excel": "net.xlsx", "tables": ["fact_order"]},
        {"dataset_id": "酒店经营数据", "topic": "月度目标",
         "source_excel": "hotel.xlsx", "tables": ["fact_reservation"]},
    ]

    def mock_exists(p):
        return p in (hotel_path, net_path)

    def mock_open_side_effect(path, *args, **kwargs):
        if path == hotel_path:
            return mock.mock_open(read_data=spec_hotel).return_value
        if path == net_path:
            return mock.mock_open(read_data=spec_net).return_value
        raise FileNotFoundError(path)

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", side_effect=mock_open_side_effect), \
         mock.patch("scripts.rag_pipeline.update_task", wraps=rag_pipeline.update_task):
        result = rag_pipeline.locate_spec(candidates, tid, schema="酒店经营数据")

    assert result == spec_hotel, f"应返回酒店说明书，实际: {result[:80]}"
    task = rag_task_store.get_task(tid)
    assert task["artifacts"]["source_excel"] == "hotel.xlsx"


def test_locate_spec_schema_not_found_falls_back():
    """schema 指定的数据集无说明书时，回退原逻辑（按顺序取第一个可读的）。"""
    tid = _create_task("测试")
    spec_net = "# 网络设备销售说明书"

    root = _skill_root()
    net_path = os.path.join(root, "data", "网络设备销售", "database-spec.md")

    candidates = [
        {"dataset_id": "网络设备销售", "topic": "订单",
         "source_excel": "net.xlsx", "tables": ["fact_order"]},
    ]

    def mock_exists(p):
        return p == net_path

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", mock.mock_open(read_data=spec_net)), \
         mock.patch("scripts.rag_pipeline.update_task", wraps=rag_pipeline.update_task):
        result = rag_pipeline.locate_spec(candidates, tid, schema="不存在的数据集")

    assert result == spec_net


def test_locate_spec_no_schema_keeps_old_behavior():
    """未指定 schema 时行为不变（按 candidates 顺序取第一个可读说明书）。"""
    tid = _create_task("测试")
    spec_ds1 = "# ds1 说明书"

    root = _skill_root()
    ds1_path = os.path.join(root, "data", "ds1", "database-spec.md")

    def mock_exists(p):
        return p == ds1_path

    with mock.patch("os.path.exists", side_effect=mock_exists), \
         mock.patch("builtins.open", mock.mock_open(read_data=spec_ds1)), \
         mock.patch("scripts.rag_pipeline.update_task", wraps=rag_pipeline.update_task):
        result = rag_pipeline.locate_spec(SAMPLE_CANDIDATES, tid)

    assert result == spec_ds1


# ============================================================
# SQL 表名存在性校验（防 LLM 引用不存在的表）
# ============================================================

def test_validate_sql_tables_unknown_table_rejected():
    """SQL 引用不在可用表清单中的表 → 校验失败。"""
    sql = 'SELECT * FROM "酒店经营数据".fact_order;'
    tables = ["fact_reservation", "monthly_target"]
    ok, reason = rag_pipeline.validate_sql_tables(sql, tables, schema="酒店经营数据")
    assert not ok
    assert "fact_order" in reason


def test_validate_sql_tables_known_tables_pass():
    """SQL 只引用可用表清单中的表 → 校验通过。"""
    sql = 'SELECT SUM(total_mileage) FROM "pipeline_mileage"."fact_pipeline_province";'
    tables = ["fact_pipeline_province", "dim_province"]
    ok, _ = rag_pipeline.validate_sql_tables(sql, tables, schema="pipeline_mileage")
    assert ok


def test_validate_sql_tables_bare_known_table_pass():
    """未加 schema 限定的裸表名也在清单中 → 通过。"""
    sql = "SELECT COUNT(*) FROM fact_reservation;"
    tables = ["fact_reservation"]
    ok, _ = rag_pipeline.validate_sql_tables(sql, tables, schema="酒店经营数据")
    assert ok


def test_validate_sql_tables_no_schema_bare_rejected():
    """schema 限定与裸表名都不在清单中 → 失败。"""
    sql = "SELECT COUNT(*) FROM fact_order;"
    tables = ["fact_reservation"]
    ok, reason = rag_pipeline.validate_sql_tables(sql, tables, schema=None)
    assert not ok
    assert "fact_order" in reason


# ============================================================
# SQL_SYSTEM_PROMPT — 文本实体词分层匹配规则
# ============================================================

def test_sql_prompt_has_fuzzy_match_rules():
    """SQL_SYSTEM_PROMPT 必须包含文本实体词的分层匹配规则。"""
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "口语化" in prompt
    assert "ILIKE" in prompt
    assert "核心关键词" in prompt
    assert "禁止直接用用户原话" in prompt
    assert "仅展示前" in prompt  # 截断标注 → ILIKE 规则


# ============================================================
# 空结果证据闸门（Task 4）
# ============================================================

class _FakeConn:
    def __init__(self, rows): self._rows = rows
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def cursor(self):
        return _FakeCur(self._rows)


class _FakeCur:
    def __init__(self, rows): self._rows = rows
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql): pass
    def fetchmany(self, n): return [(v,) for v in self._rows]


class TestEmptyResultGate:
    def test_extract_text_where_columns(self):
        sql = ('SELECT * FROM t WHERE station_name IN (\'新天唐山接收站\', \'曹妃甸站\') '
               'AND year = \'2026\' AND num > 5 AND area BETWEEN 1 AND 2')
        cols = rag_pipeline._extract_text_where_columns(sql)
        assert cols == ["station_name"]  # year 纯数字字符串、num/area 数字比较排除

    def test_extract_text_where_columns_qualified(self):
        sql = 'SELECT * FROM "s"."t" WHERE "s"."station_name" = \'x\''
        assert rag_pipeline._extract_text_where_columns(sql) == ["station_name"]

    def test_extract_no_where(self):
        assert rag_pipeline._extract_text_where_columns("SELECT * FROM t") == []

    def test_fetch_distinct_values(self, monkeypatch):
        calls = []

        class FakeCur:
            def __init__(self):
                self._rows = []
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql):
                calls.append(sql)
                if "station_name" in sql:
                    self._rows = [("新天唐山LNG接收站",), ("中石油唐山曹妃甸LNG接收站",)]
            def fetchmany(self, n): return self._rows

        class FakeConn:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def cursor(self): return FakeCur()

        monkeypatch.setattr(rag_pipeline, "psycopg",
                            mock.Mock(connect=lambda **kw: FakeConn()))
        values = rag_pipeline._fetch_distinct_values("station_name", ["t"], "s", {})
        assert values == ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]
        assert any("station_name" in c for c in calls)

    def test_fetch_distinct_values_skips_errors(self, monkeypatch):
        def boom(**kw): raise Exception("no such column")
        monkeypatch.setattr(rag_pipeline, "psycopg", mock.Mock(connect=boom))
        assert rag_pipeline._fetch_distinct_values("nope", ["t"], "s", {}) == []

    def test_has_entity_overlap_hit(self):
        values = ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]
        assert rag_pipeline._has_entity_overlap("新天唐山接收站", values) is True

    def test_has_entity_overlap_year_miss(self):
        assert rag_pipeline._has_entity_overlap("2025年进口量", ["2026", "2027"]) is False

    def test_has_entity_overlap_generic_word_miss(self):
        values = ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]
        assert rag_pipeline._has_entity_overlap("河北省接收站情况", values) is False

    def test_gate_no_text_cols(self, monkeypatch):
        monkeypatch.setattr(rag_pipeline, "psycopg", mock.Mock())
        ok, ev = rag_pipeline.gate_empty_result(
            "SELECT * FROM t WHERE year = '2026'", "2026年数据", "s", ["t"], {})
        assert ok is False and ev == {}

    def test_gate_overlap_triggers_retry(self, monkeypatch):
        monkeypatch.setattr(rag_pipeline, "psycopg",
                            mock.Mock(connect=lambda **kw: _FakeConn(["新天唐山LNG接收站"])))
        ok, ev = rag_pipeline.gate_empty_result(
            "SELECT * FROM t WHERE station_name = '新天唐山接收站'",
            "新天唐山接收站进口量", "s", ["t"], {})
        assert ok is True
        assert ev["station_name"] == ["新天唐山LNG接收站"]


# ============================================================
# 空结果证据闸门后的 LLM 重试（Task 5）
# ============================================================

class TestRegenerateWithValues:
    def test_regenerate_returns_ilike_sql(self, monkeypatch):
        evidence = {"station_name": ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]}
        fake_sql = ("SELECT station_name, import_volume FROM \"s\".t "
                    "WHERE station_name ILIKE '%新天唐山%' OR station_name ILIKE '%唐山曹妃甸%'")
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda **kw: fake_sql)
        out = rag_pipeline.regenerate_sql_with_values(
            "新天唐山接收站进口量", "# spec", "SELECT 1 WHERE station_name = 'x'",
            evidence, "t1", {}, schema="s", tables=["t"])
        assert out is not None
        assert "ILIKE" in out

    def test_regenerate_rejects_invalid_sql(self, monkeypatch):
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda **kw: "DELETE FROM t")
        out = rag_pipeline.regenerate_sql_with_values(
            "q", "", "SELECT 1", {"c": ["v"]}, "t1", {}, schema="s", tables=["t"])
        assert out is None

    def test_regenerate_prompt_contains_evidence(self, monkeypatch):
        captured = {}
        def fake_chat(**kw):
            captured["messages"] = kw["messages"]
            return "SELECT 1"
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat", fake_chat)
        rag_pipeline.regenerate_sql_with_values(
            "新天唐山接收站", "", "SELECT 1 WHERE station_name = 'x'",
            {"station_name": ["新天唐山LNG接收站"]}, "t1", {},
            schema="s", tables=["t"])
        user = captured["messages"][-1]["content"]
        assert "新天唐山LNG接收站" in user
        assert "空结果" in user
        assert "原样保留" in user  # 只放宽文本匹配的强约束

    def test_regenerate_uses_retry_model(self, monkeypatch):
        captured = {}
        def fake_chat(**kw):
            captured["model"] = kw.get("model")
            return "SELECT 1"
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat", fake_chat)
        rag_pipeline.regenerate_sql_with_values(
            "q", "", "SELECT 1", {"c": ["v"]}, "t1", {}, schema="s",
            tables=["t"], retry_model="deepseek-reasoner")
        assert captured["model"] == "deepseek-reasoner"

    def test_regenerate_strips_sql_fence(self, monkeypatch):
        """mock 返回 ```sql 代码块包裹 → 剥离后校验通过，返回无围栏 SQL。"""
        monkeypatch.setattr(
            rag_pipeline.db_utils, "call_chat",
            lambda **kw: ("```sql\n"
                          "SELECT station_name, import_volume FROM \"s\".t "
                          "WHERE station_name = '新天唐山LNG接收站'\n```"))
        out = rag_pipeline.regenerate_sql_with_values(
            "新天唐山接收站进口量", "# spec", "SELECT 1 WHERE station_name = 'x'",
            {"station_name": ["新天唐山LNG接收站"]}, "t1", {}, schema="s", tables=["t"])
        assert out is not None
        assert "```" not in out
        assert out.startswith("SELECT")

    def test_strip_sql_fence_removes_fenced_block(self):
        """```sql ... ``` 完整围栏 → 去首尾围栏行。"""
        assert rag_pipeline._strip_sql_fence("```sql\nSELECT 1\n```") == "SELECT 1"

    def test_strip_sql_fence_only_opening_fence(self):
        """只有开始围栏（无闭合行）→ 去掉首行。"""
        assert rag_pipeline._strip_sql_fence("```sql\nSELECT 1") == "SELECT 1"

    def test_strip_sql_fence_no_fence_unchanged(self):
        """无围栏 → 原样返回。"""
        assert rag_pipeline._strip_sql_fence("SELECT 1 FROM t") == "SELECT 1 FROM t"


# ============================================================
# extract_table_names — 从 SQL 提取表名（来源区 Task 1）
# ============================================================

def test_extract_table_names():
    sql = 'SELECT * FROM "3f9a8fe712c24e79"."lng_import_forecast" a JOIN "3f9a8fe712c24e79"."station" b ON a.id=b.id'
    assert rag_pipeline.extract_table_names(sql) == ["lng_import_forecast", "station"]


def test_extract_table_names_single_table():
    """单表裸表名 → 返回该表。"""
    assert rag_pipeline.extract_table_names("SELECT * FROM gdp_summary") == ["gdp_summary"]


def test_extract_table_names_multi_join():
    """多表 JOIN → 按出现顺序返回全部表。"""
    sql = ("SELECT * FROM fact_reservation r "
           "JOIN dim_hotel h ON r.hotel_id = h.id "
           "JOIN dim_region g ON h.region = g.region")
    assert rag_pipeline.extract_table_names(sql) == ["fact_reservation", "dim_hotel", "dim_region"]


def test_extract_table_names_bare_schema_qualified():
    """不带引号的 schema.table 限定 → 只返回表名。"""
    sql = "SELECT * FROM s1.tbl1 JOIN s2.tbl2 ON tbl1.id = tbl2.id"
    assert rag_pipeline.extract_table_names(sql) == ["tbl1", "tbl2"]


def test_extract_table_names_quoted_table():
    """引号包裹的表名（含中文）→ 去引号返回。"""
    assert rag_pipeline.extract_table_names('SELECT * FROM "订单事实表"') == ["订单事实表"]


def test_extract_table_names_dedup_keeps_order():
    """同一表多次出现（FROM+JOIN）→ 去重且保留首次出现顺序。"""
    sql = "SELECT * FROM t a JOIN t b ON a.id = b.id"
    assert rag_pipeline.extract_table_names(sql) == ["t"]


def test_extract_table_names_no_from():
    """无 FROM/JOIN 的 SQL → 空列表。"""
    assert rag_pipeline.extract_table_names("SELECT 1") == []


# ============================================================
# compute_dimension_rollup — 多维度组合行程序汇总
# ============================================================

def test_rollup_hotel_combo_rows():
    """酒店 渠道×会员 组合行 → 渠道/会员小计 + 占比 + 总计（全部与真值一致）"""
    columns = ["hotel_name", "booking_channel", "membership_level", "total_revenue"]
    rows = [
        ["成都雅致酒店5", "美团", "银卡", 7787.50],
        ["成都雅致酒店5", "官网", "银卡", 5871.75],
        ["成都雅致酒店5", "美团", "普通", 5764.65],
        ["成都雅致酒店5", "携程", "钻石", 5657.70],
        ["成都雅致酒店5", "电话预订", "普通", 5242.50],
        ["成都雅致酒店5", "电话预订", "金卡", 4049.40],
        ["成都雅致酒店5", "官网", "普通", 3879.45],
        ["成都雅致酒店5", "官网", "钻石", 3191.00],
        ["成都雅致酒店5", "官网", "金卡", 2895.00],
        ["成都雅致酒店5", "飞猪", "普通", 2370.25],
        ["成都雅致酒店5", "企业协议", "钻石", 1516.20],
        ["成都雅致酒店5", "电话预订", "银卡", 897.00],
    ]
    # 真实形态：WHERE 里带子查询（子查询的 SELECT 不得被误识别为主查询）
    sql = ("SELECT hm.hotel_name, bt.booking_channel, gi.membership_level, "
           "ROUND(SUM(bt.confirmed_revenue), 2) AS total_revenue "
           "FROM booking_transactions bt "
           "WHERE bt.hotel_id = (SELECT hotel_id FROM booking_transactions "
           "GROUP BY hotel_id ORDER BY SUM(confirmed_revenue) DESC LIMIT 1) "
           "GROUP BY 1, 2, 3")
    out = rag_pipeline.compute_dimension_rollup(columns, rows, sql)
    assert out is not None
    assert "官网=15,837.20（占比32.24%）" in out
    assert "美团=13,552.15（占比27.59%）" in out
    assert "电话预订=10,188.90" in out
    assert "普通=17,256.85（占比35.13%）" in out
    assert "银卡=14,556.25" in out
    assert "企业协议=1,516.20" in out
    assert "总计: 49,122.40" in out


def test_rollup_device_sales_generic():
    """网络设备销售类数据（不同字段名）→ 同一函数同样输出，证明不依赖业务知识"""
    columns = ["device_model", "sales_region", "payment_method", "sales_amount"]
    rows = [
        ["CE12800", "华东", "对公转账", 1234.50],
        ["CE12800", "华东", "账期", 980.20],
        ["CE12800", "华南", "对公转账", 660.30],
        ["S12700", "华东", "对公转账", 1540.00],
        ["S12700", "华北", "账期", 420.10],
        ["S12700", "华北", "对公转账", 350.90],
    ]
    sql = ("SELECT d.device_model, s.sales_region, p.payment_method, "
           "SUM(s.sales_amount) AS sales_amount "
           "FROM device_sales s JOIN device_master d ON s.device_id = d.device_id "
           "GROUP BY 1, 2, 3")
    out = rag_pipeline.compute_dimension_rollup(columns, rows, sql)
    assert out is not None
    assert "sales_region: 华东=3,754.70" in out
    assert "device_model: CE12800=2,875.00（占比55.44%）" in out
    assert "总计: 5,186.00" in out


def test_rollup_avg_measure_skipped():
    """AVG 型指标不参与加总 → 返回 None（不适用则不汇总）"""
    columns = ["region", "channel", "avg_price"]
    rows = [["华东", "美团", 100.5], ["华东", "官网", 120.0]]
    sql = "SELECT region, channel, AVG(price) AS avg_price FROM t GROUP BY 1, 2"
    assert rag_pipeline.compute_dimension_rollup(columns, rows, sql) is None


def test_rollup_single_dimension_noop():
    """单维度结果不需要汇总 → None"""
    columns = ["hotel_name", "total_revenue"]
    rows = [["成都雅致酒店5", 49122.40]]
    sql = "SELECT hm.hotel_name, SUM(x) AS total_revenue FROM t GROUP BY 1"
    assert rag_pipeline.compute_dimension_rollup(columns, rows, sql) is None


def test_rollup_empty_rows_noop():
    """空结果 → None"""
    assert rag_pipeline.compute_dimension_rollup(["a", "b"], [], "SELECT 1") is None


def test_rollup_decimal_values():
    """Decimal 值（psycopg 返回类型）同样可汇总"""
    from decimal import Decimal
    columns = ["channel", "level", "total_revenue"]
    rows = [["美团", "银卡", Decimal("7787.50")], ["美团", "普通", Decimal("5764.65")]]
    sql = "SELECT channel, level, SUM(x) AS total_revenue FROM t GROUP BY 1, 2"
    out = rag_pipeline.compute_dimension_rollup(columns, rows, sql)
    assert out is not None
    assert "美团=13,552.15（占比100.00%）" in out


def test_rollup_with_cte_select():
    """WITH CTE 内也有 SELECT → 取最后一个 SELECT（主查询）识别 SUM 别名"""
    sql = ("WITH top AS (SELECT hotel_id, SUM(x) AS inner_sum FROM t GROUP BY 1) "
           "SELECT c.hotel_name, b.channel, SUM(b.revenue) AS total_revenue "
           "FROM booking b JOIN top c ON b.hotel_id = c.hotel_id GROUP BY 1, 2")
    columns = ["hotel_name", "channel", "total_revenue"]
    rows = [["A酒店", "美团", 100.0], ["A酒店", "官网", 200.0]]
    out = rag_pipeline.compute_dimension_rollup(columns, rows, sql)
    assert out is not None
    assert "美团=100.00" in out


# ============================================================
# summarize_answer — prompt 注入程序汇总
# ============================================================

def test_summarize_answer_injects_rollup():
    """多维度组合行结果 → LLM 收到的 prompt 含程序计算的维度汇总"""
    tid = _create_task("渠道和会员")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    best = {"topic": "酒店经营", "source_excel": "酒店经营V1.xlsx"}
    columns = ["booking_channel", "membership_level", "total_revenue"]
    rows = [["美团", "银卡", 7787.50], ["美团", "普通", 5764.65], ["官网", "银卡", 5871.75]]
    sql = ("SELECT bt.booking_channel, gi.membership_level, "
           "ROUND(SUM(bt.confirmed_revenue), 2) AS total_revenue "
           "FROM booking_transactions bt GROUP BY 1, 2")

    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="答案") as mock_chat:
        rag_pipeline.summarize_answer("主要渠道和会员", best, columns, rows, sql, tid, llm_cfg)

    user_prompt = mock_chat.call_args.kwargs["messages"][1]["content"]
    assert "维度汇总（程序计算，可直接引用，禁止自行重算）" in user_prompt
    assert "美团=13,552.15" in user_prompt
    assert "官网=5,871.75" in user_prompt


# ============================================================
# locate_spec — dataset 指定直连（跳过检索，2026-08-14）
# ============================================================

def test_locate_spec_direct_by_schema_no_candidates():
    """无检索候选（dataset 指定直连）：按 schema 构造候选直接定位说明书。

    背景：前端选数据集后跳过 RAG 检索，locate_spec 需支持 candidates 为空
    时按 schema 从 MinIO/本地 data/{schema}/database-spec.md 读取。
    """
    tid = _create_task("管线问题", dataset="ds_direct")

    with mock.patch("scripts.rag_pipeline._locate_spec_from",
                    return_value="# spec 直连内容") as m:
        result = rag_pipeline.locate_spec([], tid, minio_cfg=None, schema="ds_direct")

    assert result == "# spec 直连内容"
    # 直连路径用 schema 构造的假候选调用读取逻辑
    called_candidates = m.call_args[0][0]
    assert called_candidates[0]["dataset_id"] == "ds_direct"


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


# ============================================================
# generate_sql — answer_sql 参考注入
# ============================================================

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


# ============================================================
# 日志可观测性 — debug 级 prompt 记录（含 answer_sql 参考段）
# ============================================================

def test_generate_sql_logs_prompt_at_debug(caplog):
    """generate_sql 在 debug 级别记录 user prompt（含历史参考段，可观测注入）。"""
    import logging
    tid = _create_task("北京GDP是多少")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    with caplog.at_level(logging.DEBUG, logger="scripts.rag_pipeline"), \
         mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                    return_value="SELECT 1"):
        rag_pipeline.generate_sql("北京GDP是多少", "spec", tid, llm_cfg,
                                  schema="ds1", tables=["t"],
                                  answer_sql="SELECT SUM(gdp) FROM t")
    assert any("历史参考 SQL" in r.message for r in caplog.records)
    assert any("SQL 生成 prompt" in r.message for r in caplog.records)


# ============================================================
# SQL_SYSTEM_PROMPT — 层级路径列规则（Task 6）
# ============================================================

from scripts.rag_pipeline import SQL_SYSTEM_PROMPT


def test_sql_prompt_has_hierarchy_path_rules():
    assert "路径" in SQL_SYSTEM_PROMPT
    assert "LIKE" in SQL_SYSTEM_PROMPT
    assert "层级表" in SQL_SYSTEM_PROMPT


def test_keyword_retrieve_filters_inactive_chunks(monkeypatch):
    """同名失效：关键词召回 SQL 必须过滤 is_active（旧副本不再命中）。"""
    import psycopg
    captured = {}
    class FakeCur:
        def execute(self, sql, params=None):
            captured["sql"] = sql
        def fetchall(self):
            return [("ds1", "总览", "c1", "内容", ["t1"], ["f1"], "x.xlsx",
                     "SELECT 1", 2)]
        def __enter__(self): return self
        def __exit__(self, *a): return False
    class FakeConn:
        def cursor(self): return FakeCur()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(psycopg, "connect", lambda **kw: FakeConn())
    from scripts import rag_pipeline
    rag_pipeline.keyword_retrieve("总览", None, {})
    assert "is_active = TRUE" in captured["sql"], captured["sql"]


def test_entity_gate_full_chain_from_created_task(monkeypatch):
    """回归（生产链路）：create_task → rewrite（mock LLM）→ retrieve_top5 → 实体闸门。

    曾发生：backend 不创建 skill 内存任务 → rewrite 的 entities 写入静默失败
    → 闸门永远跳过 → 跨数据集串扰（网络设备问题混入酒店数据）。本测试验证
    任务存在时 entities 能真实驱动闸门过滤。"""
    import psycopg
    from scripts import rag_pipeline, rag_task_store

    tid = rag_task_store.create_task("网络设备经营分析", task_id="gatetest000001")
    # rewrite：mock LLM 返回含实体的 JSON
    monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                        lambda **kw: '{"query": "网络设备业务经营分析", "entities": ["网络设备"]}')
    rewritten = rag_pipeline.rewrite_query("2026年上半年网络设备经营分析", tid,
                          {"url": "http://x", "model": "m", "max_tokens": 2000, "timeout": 30})
    assert rag_pipeline._get_task_rewrite_entities(tid) == ["网络设备"]

    # retrieve_top5：mock 向量/关键词召回返回跨数据集候选（酒店 + 网络设备）
    hotel = {"dataset_id": "hotel_ds", "topic": "目标达成分析",
             "content": "酒店月度目标达成率分析", "similarity": 0.58, "tables": []}
    net = {"dataset_id": "net_ds", "topic": "同义词与别名",
           "content": "网络设备可能被称为网络硬件", "similarity": 0.60, "tables": []}
    monkeypatch.setattr(rag_pipeline, "keyword_retrieve",
                        lambda q, d, pg, top_k: [hotel, net])

    captured = {}
    class FakeCur:
        def execute(self, sql, params=None): pass
        def fetchall(self): return []
        def __enter__(self): return self
        def __exit__(self, *a): return False
    class FakeConn:
        def cursor(self): return FakeCur()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(psycopg, "connect", lambda **kw: FakeConn())
    # vector_search_core.search 也 mock（retrieve_top5 函数内 import，patch 模块引用）
    from scripts import vector_search_core
    monkeypatch.setattr(vector_search_core, "search",
                        lambda **kw: [hotel, net])
    cands = rag_pipeline.retrieve_top5("网络设备业务经营分析", None, tid, {},
                            {"url": "http://x", "model": "m"})
    ds = {c["dataset_id"] for c in cands}
    assert ds == {"net_ds"}, f"实体闸门应剔除酒店候选，实际: {ds}"

# ============================================================
# P1-8 执行错误分类与重试 prompt 路由
# ============================================================

def test_classify_syntax_error():
    """语法类错误信息 → syntax。"""
    assert rag_pipeline._classify_exec_error("syntax error at or near \"FROM\"") == "syntax"
    assert rag_pipeline._classify_exec_error("unterminated quoted identifier") == "syntax"
    assert rag_pipeline._classify_exec_error("trailing junk after numeric literal") == "syntax"


def test_classify_type_error():
    """类型/单位类错误信息 → type。"""
    assert rag_pipeline._classify_exec_error("operator does not exist: numeric / character varying") == "type"
    assert rag_pipeline._classify_exec_error("cannot be cast automatically to type integer") == "type"
    assert rag_pipeline._classify_exec_error("invalid input syntax for type numeric") == "type"


def test_classify_other_error():
    """其余错误（如列不存在/权限）→ other。"""
    assert rag_pipeline._classify_exec_error("column \"foo\" does not exist") == "other"


def test_build_retry_prompt_syntax_focuses_syntax():
    """语法类 prompt 聚焦语法修复。"""
    p = rag_pipeline._build_error_retry_prompt("问题", "syntax error", "SELECT 1", "syntax")
    assert "语法" in p
    assert "CAST" not in p


def test_build_retry_prompt_type_focuses_cast():
    """类型类 prompt 含单位剥离 cast 指引。"""
    p = rag_pipeline._build_error_retry_prompt("问题", "cannot be cast", "SELECT 1", "type")
    assert "CAST" in p
    assert "REGEXP_REPLACE" in p


def test_build_retry_prompt_other_has_both_hints():
    """other 类 prompt 同时给语法与类型提示（保持原行为）。"""
    p = rag_pipeline._build_error_retry_prompt("问题", "column x does not exist", "SELECT 1", "other")
    assert "语法" in p
    assert "CAST" in p
