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
    # 第二次调用：artifacts__rewritten_query + artifacts__rewrite_entities
    #            + artifacts__normalized_query + meta__rewrite_ok
    # （非 JSON 降级路径下 normalized 回退为同一文本，见 T1 _parse_rewrite_json）
    mock_update.assert_any_call(tid, artifacts__rewritten_query=rewritten_text,
                                artifacts__rewrite_entities=[],
                                artifacts__normalized_query=rewritten_text,
                                meta__rewrite_ok=True)

    # 验证 task store 中实际状态
    task = rag_task_store.get_task(tid)
    assert task["stage"] == "rewriting"
    assert task["artifacts"]["rewritten_query"] == rewritten_text
    assert task["artifacts"].get("rewrite_entities", []) == []
    assert task["artifacts"].get("normalized_query") == rewritten_text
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

    def test_gate_finds_evidence_in_non_first_table(self, monkeypatch):
        """O3 / 局限 C1：WHERE 文本列在 JOIN 的第二张表时，证据闸门仍须取到值。

        旧实现 _fetch_distinct_values 只查 tables[0]，第二表的列取不到证据 →
        不触发重试。修复后 gate 应逐表探测（用 _fetch_distinct_values_per_table）。
        """
        import re
        seen_tables = []

        class FakeCur:
            def __init__(self): self._rows = []
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql):
                # 记录被查询的表；只有 city_profile（第二张表）有 city 列
                m = re.search(r'FROM "s"\."(\w+)"', sql)
                if m:
                    tbl = m.group(1)
                    seen_tables.append(tbl)
                    if tbl == "city_profile" and "city" in sql:
                        self._rows = [("秦皇岛市",), ("承德市",)]
                    else:
                        self._rows = []
            def fetchmany(self, n): return self._rows

        class FakeConn:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def cursor(self): return FakeCur()

        monkeypatch.setattr(rag_pipeline, "psycopg",
                            mock.Mock(connect=lambda **kw: FakeConn()))
        # tables[0]=trip 无 city 列；city 在第二张表 city_profile
        ok, ev = rag_pipeline.gate_empty_result(
            "SELECT * FROM trip t JOIN city_profile c ON t.city_id = c.id "
            "WHERE c.city = '秦皇岛'",
            "秦皇岛的出行情况", "s", ["trip", "city_profile"], {})
        # 关键断言：确实探测了非首表
        assert "city_profile" in seen_tables
        # 且取到了证据、触发重试
        assert ok is True
        assert ev.get("city") == ["秦皇岛市", "承德市"]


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


def test_classify_schema_error():
    """列/表不存在 → schema（v21：修复列名幻觉被误分 type 走 CAST 歪路）。"""
    assert rag_pipeline._classify_exec_error(
        'column "中文名" does not exist\nLINE 1: ...') == "schema"
    # 含裸词 text/date 也不得落入 type
    assert rag_pipeline._classify_exec_error(
        'column player_info.date_note does not exist') == "schema"


def test_classify_function_missing_not_schema():
    """函数不存在不是列名幻觉，仍走原分类（type marks 命中）。"""
    assert rag_pipeline._classify_exec_error(
        "function regexp_replace(numeric, text, text) does not exist") == "type"


def test_build_retry_prompt_schema_focuses_column_fix():
    """schema 类 prompt 聚焦真实列名/JOIN，不带 CAST 方向误导。"""
    p = rag_pipeline._build_error_retry_prompt(
        "问题", 'column "中文名" does not exist', "SELECT 1", "schema")
    assert "真实存在" in p and "JOIN" in p
    assert "CAST" not in p


def test_classify_other_error():
    """其余错误（如权限）→ other。"""
    assert rag_pipeline._classify_exec_error(
        "permission denied for table foo") == "other"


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


# ============================================================
# 预取真实取值（B2/C1）— SQL 生成前实时查库取值注入 prompt
# ============================================================

# 测试用说明书：zoos.city 已标完整枚举（共2个）；zoos.zoo_name 仅列样本
# （无「共N个」）；museums.city 无任何取值标注。
_SPEC_VALUE_HINTS = """# spec

| 表名 Table | 字段名 Field | 字段说明 Description | 用户说法 User Terms | 单位 Unit |
|------------|-------------|----------------------|--------------------|-----------|
| zoos | city | 园区所在城市。/ City.（取值：成都、上海，共2个，用 = / IN） | 城市、所属城市、所在地 | — |
| zoos | zoo_name | 园区名称。/ Name.（取值：都江堰熊猫基地等） | 园区、园区名称 | — |
| museums | city | 博物馆所在地。/ City. | 城市、所在地 | — |
"""


class TestSpecFieldTermTokens:
    def test_no_header_returns_empty(self):
        assert rag_pipeline._spec_field_term_tokens("随便一段说明书，没有映射表") == []

    def test_full_enum_marked(self):
        tokens = rag_pipeline._spec_field_term_tokens(_SPEC_VALUE_HINTS)
        city_tokens = [(t, c, term, n)
                       for (t, c, (term, n)) in tokens if (t, c) == ("zoos", "city")]
        # 三个说法词都继承完整枚举标注（共2个）
        assert {t[2] for t in city_tokens} == {"城市", "所属城市", "所在地"}
        assert all(t[3] == 2 for t in city_tokens)

    def test_sample_enum_not_marked(self):
        tokens = rag_pipeline._spec_field_term_tokens(_SPEC_VALUE_HINTS)
        name_tokens = [n for (t, c, (term, n)) in tokens if (t, c) == ("zoos", "zoo_name")]
        assert name_tokens == [None, None]

    def test_unmarked_column_is_sample(self):
        tokens = rag_pipeline._spec_field_term_tokens(_SPEC_VALUE_HINTS)
        museum_tokens = [(term, n) for (t, c, (term, n)) in tokens
                         if (t, c) == ("museums", "city")]
        assert {t for t, _ in museum_tokens} == {"城市", "所在地"}
        assert all(n is None for _, n in museum_tokens)


class TestCollectGatherTerms:
    def test_entity_included(self):
        terms = rag_pipeline._collect_gather_terms("查询", ["丹佛掘金队"])
        assert "丹佛掘金队" in terms

    def test_entity_shorter_than_two_chars_dropped(self):
        terms = rag_pipeline._collect_gather_terms("查询", ["京", "北京"])
        assert "京" not in terms
        assert "北京" in terms

    def test_ngrams_cover_proper_name_substrings(self):
        """长专名的 2/3/4 字子串全在（n-gram 上限 4 字）→ '库值是专名简写' 也能召回。"""
        terms = rag_pipeline._collect_gather_terms("生态环境保护效果", None)
        for sub in ("生态", "态环", "环境", "境保", "保护",
                    "生态环", "境保护", "生态环境保护效果"[:4]):
            assert sub in terms, sub
        assert "生态环境保护" not in terms  # 7 字整词不生成，靠 4 字 n-gram 命中

    def test_pure_number_ascii_excluded(self):
        terms = rag_pipeline._collect_gather_terms("2024年北京GDP是多少", None)
        assert "北京" in terms
        assert "2024" not in terms
        assert "GDP" not in terms


class TestAllNumericUnitStyle:
    def test_empty_false(self):
        assert rag_pipeline._all_numeric_unit_style([]) is False

    def test_all_numeric_with_unit_true(self):
        assert rag_pipeline._all_numeric_unit_style(["35天", "30度", "-10", "1000万", "2.5"])

    def test_text_values_false(self):
        assert not rag_pipeline._all_numeric_unit_style(["北京", "上海"])

    def test_mixed_false(self):
        assert not rag_pipeline._all_numeric_unit_style(["35天", "北京"])


class TestGatherValueHints:
    def test_full_enum_column_skipped(self, monkeypatch):
        """zoos.city 已标完整枚举 → 不查库；museums.city 命中「城市」→ 查库。"""
        calls = []
        def fake_fetch(column, tables, schema, pg, limit=20):
            calls.append([tables[0], column])
            return ["值A", "值B"]
        monkeypatch.setattr(rag_pipeline, "_fetch_distinct_values", fake_fetch)
        hints = rag_pipeline.gather_value_hints("城市有几个", None, _SPEC_VALUE_HINTS,
                                                "sch", None, {})
        assert calls == [["museums", "city"]]
        assert hints == {("museums", "city"): ["值A", "值B"]}

    def test_table_whitelist_excludes_unrelated_table(self, monkeypatch):
        """tables 白名单外（zoos 未入选）→ 即使说法命中也不查。"""
        calls = []
        monkeypatch.setattr(
            rag_pipeline, "_fetch_distinct_values",
            lambda column, tables, schema, pg, limit=20:
            calls.append(tables[0]) or ["值A"])
        hints = rag_pipeline.gather_value_hints("城市有几个", None, _SPEC_VALUE_HINTS,
                                                "sch", ["museums"], {})
        assert calls == ["museums"]
        assert list(hints) == [("museums", "city")]

    def test_column_whitelist_filters(self, monkeypatch):
        """table_columns 未含该列 → 跳过不查。"""
        calls = []
        monkeypatch.setattr(
            rag_pipeline, "_fetch_distinct_values",
            lambda column, tables, schema, pg, limit=20:
            calls.append(column) or ["值A"])
        hints = rag_pipeline.gather_value_hints(
            "城市有几个", None, _SPEC_VALUE_HINTS, "sch", None, {},
            table_columns={"zoos": ["city"], "museums": ["name"]})
        assert "city" not in calls  # zoos.city 完整枚举；museums.city 不在列白名单
        assert hints == {}

    def test_fetch_exception_returns_empty(self, monkeypatch):
        def boom(*a, **k):
            raise RuntimeError("pg down")
        monkeypatch.setattr(rag_pipeline, "_fetch_distinct_values", boom)
        assert rag_pipeline.gather_value_hints(
            "城市有几个", None, _SPEC_VALUE_HINTS, "sch", None, {}) == {}

    def test_no_schema_returns_empty(self, monkeypatch):
        calls = []
        monkeypatch.setattr(rag_pipeline, "_fetch_distinct_values",
                            lambda *a, **k: calls.append(1) or ["值A"])
        hints = rag_pipeline.gather_value_hints("城市有几个", None, _SPEC_VALUE_HINTS,
                                                None, None, {})
        assert hints == {}
        assert calls == []

    def test_numeric_unit_column_dropped(self, monkeypatch):
        """样本全为数值/单位样式（35天/30度）→ 该列不注入（防 cast 偏置，v7 eval 回退根因）。"""
        def fake_fetch(column, tables, schema, pg, limit=20):
            return ["35天", "30度", "-10"]
        monkeypatch.setattr(rag_pipeline, "_fetch_distinct_values", fake_fetch)
        hints = rag_pipeline.gather_value_hints("城市的温度超过30度", None, _SPEC_VALUE_HINTS,
                                                "sch", None, {
            "zoos": ["zoo_name"], "museums": ["city"]})
        # zoos.city/museums.city 都命中「城市」但全数值 → 被丢
        assert hints == {}

    def test_mixed_column_kept(self, monkeypatch):
        def fake_fetch(column, tables, schema, pg, limit=20):
            return ["成都", "上海"]
        monkeypatch.setattr(rag_pipeline, "_fetch_distinct_values", fake_fetch)
        hints = rag_pipeline.gather_value_hints("城市有几个", None, _SPEC_VALUE_HINTS,
                                                "sch", ["museums"], {})
        assert hints == {("museums", "city"): ["成都", "上海"]}

    def test_max_cols_cap(self, monkeypatch):
        spec = ("| 表名 Table | 字段名 Field | 字段说明 Description | 用户说法 User Terms | 单位 Unit |\n"
                "| t1 | c1 | d | 城市 | — |\n"
                "| t1 | c2 | d | 城市 | — |\n"
                "| t1 | c3 | d | 城市 | — |\n")
        monkeypatch.setattr(rag_pipeline, "_fetch_distinct_values",
                            lambda *a, **k: ["值A"])
        hints = rag_pipeline.gather_value_hints("城市", None, spec, "sch", None, {},
                                                max_cols=2)
        assert len(hints) == 2


class TestFormatValueHints:
    def test_empty_hints_empty_string(self):
        assert rag_pipeline._format_value_hints({}) == ""

    def test_format_contains_table_column_and_values(self):
        text = rag_pipeline._format_value_hints(
            {("museums", "city"): ["成都", "上海"]})
        assert "【真实取值（程序预先自数据库查询" in text
        assert '"museums"."city" 的库内实际值：成都、上海' in text
        assert "ILIKE" in text
        assert "（示前20个，库中还有更多）" not in text  # 不满 20 个不标省略

    def test_full_limit_lists_omitted_note(self):
        text = rag_pipeline._format_value_hints(
            {("t", "c"): [f"v{i}" for i in range(20)]})
        assert "（示前20个，库中还有更多）" in text


def test_generate_sql_injects_value_hints(monkeypatch):
    """pg_params 提供 → prompt 含【真实取值】段，LLM 生成前可见库内实际值。"""
    tid = _create_task("北京城区的GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    spec = ("| 表名 Table | 字段名 Field | 字段说明 Description | 用户说法 User Terms | 单位 Unit |\n"
            "| gdp_summary | city | 城市。/ City. | 城区、城市、所在地 | — |\n")
    captured = {}
    def fake_chat(**kw):
        captured["user"] = kw["messages"][1]["content"]
        return "SELECT SUM(gdp) FROM gdp_summary WHERE city = '北京'"
    monkeypatch.setattr(rag_pipeline.db_utils, "call_chat", fake_chat)
    monkeypatch.setattr(rag_pipeline, "_fetch_distinct_values",
                        lambda column, tables, schema, pg, limit=20: ["北京", "上海", "广州"])
    rag_pipeline.generate_sql("北京城区的GDP", spec, tid, llm_cfg,
                              schema="ds1", tables=["gdp_summary"],
                              pg_params={"host": "pgtest"})
    assert "【真实取值（程序预先自数据库查询" in captured["user"]
    assert '"gdp_summary"."city" 的库内实际值：北京、上海、广州' in captured["user"]


def test_generate_sql_no_pg_params_keeps_prompt_unchanged(monkeypatch):
    """pg_params 未提供（CLI 等老路径）→ prompt 不含【真实取值】段（零影响）。"""
    tid = _create_task("北京城区的GDP")
    llm_cfg = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}
    spec = ("| 表名 Table | 字段名 Field | 字段说明 Description | 用户说法 User Terms | 单位 Unit |\n"
            "| gdp_summary | city | 城市。/ City. | 城区、城市、所在地 | — |\n")
    captured = {}
    def fake_chat(**kw):
        captured["user"] = kw["messages"][1]["content"]
        return "SELECT SUM(gdp) FROM gdp_summary WHERE city = '北京'"
    monkeypatch.setattr(rag_pipeline.db_utils, "call_chat", fake_chat)
    # _fetch_distinct_values 不应被调到（pg_params 为 None 时根本不预取）
    monkeypatch.setattr(
        rag_pipeline, "_fetch_distinct_values",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应查库")))
    rag_pipeline.generate_sql("北京城区的GDP", spec, tid, llm_cfg,
                              schema="ds1", tables=["gdp_summary"], pg_params=None)
    assert "【真实取值" not in captured["user"]


# ============================================================
# v9 多候选：规则路由 / 结果分组 / EXPLAIN 预检 / 裁判对决 / 编排
# ============================================================

_MULTI_SPEC = """# spec
## 字段说明与用户说法映射
| 表名 Table | 字段名 Field | 字段说明 Description | 用户说法 User Terms | 单位 Unit |
| players | name | 中文名 | 中文名、名字 | — |
| players | age | 年龄 | 年龄、岁数 | 岁 |
| matches | games | 出场数 | 出场次数、出场数 | 场 |
| matches | season | 赛季 | 赛季 | — |
| investors | company | 投资公司 | 投资公司 | — |
| enterprises | name_e | 企业名 | 企业、企业中文名 | — |

## 表关系
- matches → players（多对一，关联键：player_id = player_id）
"""

_LLM_CFG_MC = {"url": "http://llm:8000", "model": "test-model",
               "temperature": 0.3, "max_tokens": 2000, "timeout": 120}


def _mock_pg_ok(monkeypatch):
    """patch psycopg.connect → 连接正常,execute 成功。"""
    conn = mock.MagicMock()
    cur = mock.MagicMock()
    cur.description = None
    conn.__enter__.return_value = conn
    conn.__exit__.return_value = False
    conn.cursor.return_value = cur
    monkeypatch.setattr(rag_pipeline.psycopg, "connect",
                        lambda **kw: conn)
    return conn, cur


def _mock_execute(monkeypatch, results_by_sql=None, raise_for=()):
    """patch rag_pipeline.execute_query。results_by_sql: {sql: (cols, rows)} 或
    callable(sql, **kw)->(cols, rows)；raise_for 中的 sql 抛 RuntimeError。"""
    calls = []
    def fake(sql, task_id, pg, **kw):
        calls.append(sql)
        if sql in raise_for:
            raise RuntimeError(f"exec fail: {sql}")
        if callable(results_by_sql):
            return results_by_sql(sql, **kw)
        if results_by_sql is not None:
            return results_by_sql.get(sql, ([], []))
        return ([], [])
    monkeypatch.setattr(rag_pipeline, "execute_query", fake)
    return calls


class TestRouteDifficulty:
    def test_r1_aggregate_comparison_hard(self):
        """聚合值与另一聚合比较（所有平均 / max(子查询) 题型）→ 难。"""
        h, rs = rag_pipeline.route_difficulty(
            "哪些省的大学平均寒假天数小于等于所有大学寒假平均所含天数", _MULTI_SPEC)
        assert h and "R1" in rs

    def test_r1_simple_avg_is_easy(self):
        """单纯「求平均」无比较结构 → 简单。"""
        h, rs = rag_pipeline.route_difficulty("找到大学假期的假期天数的平均值", "")
        assert not h, rs
        h, rs = rag_pipeline.route_difficulty(
            "给出每个篮球运动员的场均出场次数", "")
        assert not h, rs

    def test_r2_cross_table_hard(self):
        """问题实体词经说明书映射命中多张表 → 难（需要 JOIN）。"""
        h, rs = rag_pipeline.route_difficulty(
            "出场次数不到40场，且年龄不到25岁的篮球运动员的中文名", _MULTI_SPEC)
        assert h and "R2" in rs
        assert set(t for t in _tables_matched(
            "出场次数不到40场，且年龄不到25岁的篮球运动员的中文名", _MULTI_SPEC)) == \
            {"players", "matches"}

    def test_r4_dual_numeric_hard(self):
        h, rs = rag_pipeline.route_difficulty(
            "当寒假天数不小于30并且满足暑假天数小于50时的省份", "")
        assert h and "R4" in rs
        h, rs = rag_pipeline.route_difficulty("出差在10亿且注册资本超过100万的企业", "")
        assert h and "R4" in rs

    def test_single_numeric_is_easy(self):
        """单一数字条件 → 简单。"""
        h, rs = rag_pipeline.route_difficulty("哪些景区淡旺季票价差额不超过30元", "")
        assert not h, rs
        h, rs = rag_pipeline.route_difficulty("哪些城市最多拥有1家博物馆", "")
        assert not h, rs

    def test_r3_exclusion_hard(self):
        h, rs = rag_pipeline.route_difficulty(
            "不属于景区最多的两个城市，给出其他城市的景区", "")
        assert h and "R3" in rs

    def test_record_subquery_hard(self):
        """「有/没有记录」NOT IN 子查询硬编码模式 → 难（v8 运动员库 2 题错因）。"""
        h, rs = rag_pipeline.route_difficulty(
            "生涯有记录的篮球运动员有哪些？给出他们的中文名字和年龄", _MULTI_SPEC)
        assert h and "R6" in rs

    def test_plain_listing_is_easy(self):
        h, rs = rag_pipeline.route_difficulty("给出所有大学的假期天数", "")
        assert not h, rs
        h, rs = rag_pipeline.route_difficulty(
            "按放假天数由少到多排列所有学校", "")
        assert not h, rs


def _tables_matched(question, spec):
    return rag_pipeline._route_spec_tables(question, spec)


class TestResultSignature:
    def test_same_data_different_order_same_sig(self):
        s1 = rag_pipeline.result_signature(
            ["城市", "数"], [["北京", 5], ["上海", 9]])
        s2 = rag_pipeline.result_signature(
            ["数", "城市"], [["9", "上海"], ["5", "北京"]])
        assert s1 == s2

    def test_different_rows_different_sig(self):
        s1 = rag_pipeline.result_signature(["城市"], [["北京"]])
        s2 = rag_pipeline.result_signature(["城市"], [["北京"], ["上海"]])
        assert s1 != s2

    def test_extra_column_different_sig(self):
        s1 = rag_pipeline.result_signature(["a"], [["1"]])
        s2 = rag_pipeline.result_signature(["a", "b"], [["1", "x"]])
        assert s1 != s2

    def test_empty_is_single_group(self):
        assert rag_pipeline.result_signature(["a"], []) == \
            rag_pipeline.result_signature(["b"], [])

    def test_numeric_normalization(self):
        s1 = rag_pipeline.result_signature(["v"], [["12"]])
        s2 = rag_pipeline.result_signature(["v"], [["12.0"]])
        assert s1 == s2

    def test_text_preserved(self):
        s1 = rag_pipeline.result_signature(["age"], [["35岁"]])
        s2 = rag_pipeline.result_signature(["age"], [["35岁"]])
        assert s1 == s2
        s3 = rag_pipeline.result_signature(["age"], [["35"]])
        assert s1 != s3

    def test_none_cell(self):
        """None 单元格归一为 NULL 占位,不因 repr 抖动而分错组。"""
        s1 = rag_pipeline.result_signature(["a"], [[None]])
        s2 = rag_pipeline.result_signature(["a"], [[None]])
        assert s1 == s2
        s3 = rag_pipeline.result_signature(["a"], [["值"]])
        assert s1 != s3


class TestExplainCheck:
    def test_ok(self, monkeypatch):
        conn, cur = _mock_pg_ok(monkeypatch)
        ok, err = rag_pipeline.explain_check(
            "SELECT 1 FROM x", {"host": "h", "port": "5432",
                                "user": "u", "password": "p", "database": "d"})
        assert ok and not err
        sql_text = cur.execute.call_args_list
        assert any("EXPLAIN" in str(a) for a in sql_text)

    def test_fail(self, monkeypatch):
        conn, cur = _mock_pg_ok(monkeypatch)
        cur.execute.side_effect = rag_pipeline.psycopg.Error("column missing")
        ok, err = rag_pipeline.explain_check(
            "SELECT nosuch FROM x", {"host": "h", "port": "5432",
                                     "user": "u", "password": "p", "database": "d"})
        assert not ok and err

    def test_no_pg_params_skips(self):
        ok, err = rag_pipeline.explain_check("SELECT 1", None)
        assert ok and not err  # 无库连接 → 放行（不误杀）


class TestPickWinnerByJudge:
    def _fake_judge(self, monkeypatch, replies):
        calls = []
        def fake(q, sa, ra, sb, rb, llm):
            calls.append((sa, sb))
            return replies[len(calls) - 1]
        monkeypatch.setattr(rag_pipeline, "_judge_pair", fake)
        return calls

    def test_two_groups_judge_picks_b(self, monkeypatch):
        calls = self._fake_judge(monkeypatch, ["B"])
        w = rag_pipeline.pick_winner_by_judge(
            "问题A", {"A": ("SQL_A", ("c", [["1"]]), 1),
                      "B": ("SQL_B", ("c", [["2"]]), 1)}, _LLM_CFG_MC)
        assert w == "B"
        assert calls == [("SQL_A", "SQL_B")]

    def test_tie_keeps_first(self, monkeypatch):
        self._fake_judge(monkeypatch, ["平"])
        w = rag_pipeline.pick_winner_by_judge(
            "Q", {"A": ("SA", ("c", [["1"]]), 1),
                  "B": ("SB", ("c", [["2"]]), 1)}, _LLM_CFG_MC)
        assert w == "A"

    def test_three_groups_tournament(self, monkeypatch):
        calls = self._fake_judge(monkeypatch, ["A", "B"])
        w = rag_pipeline.pick_winner_by_judge(
            "Q", {"A": ("SA", ("c", [["1"]]), 1),
                  "B": ("SB", ("c", [["2"]]), 1),
                  "C": ("SC", ("c", [["3"]]), 1)}, _LLM_CFG_MC)
        # 单败淘汰: A vs B → A 胜; A vs C → B 胜? 不对——第二轮是「A(胜者) vs C」,
        # 裁判回 B 意味着 B(规则上第二轮应返回当前挑战者标签 C)…
        # 这里统一语义: _judge_pair 按「传入顺序 (挑战者在前)」返回 "A"/"B" 指代
        # 传入的第 1 个/第 2 个结果;第二轮传 (A胜者, C) → "B" 即 C 胜。
        assert w == "C"
        assert calls == [("SA", "SB"), ("SA", "SC")]

    def test_judge_error_fallback_first(self, monkeypatch):
        def boom(*a, **k):
            raise RuntimeError("judge down")
        monkeypatch.setattr(rag_pipeline, "_judge_pair", boom)
        w = rag_pipeline.pick_winner_by_judge(
            "Q", {"A": ("SA", ("c", [["1"]]), 1),
                  "B": ("SB", ("c", [["2"]]), 1)}, _LLM_CFG_MC)
        assert w == "A"

    def test_single_group_no_judge(self, monkeypatch):
        def boom(*a, **k):
            raise AssertionError("单组不该调裁判")
        monkeypatch.setattr(rag_pipeline, "_judge_pair", boom)
        w = rag_pipeline.pick_winner_by_judge(
            "Q", {"A": ("SA", ("c", [["1"]]), 1)}, _LLM_CFG_MC)
        assert w == "A"


def _mock_judge_pair(monkeypatch, replies):
    calls = []
    def fake(q, sa, ra, sb, rb, llm):
        calls.append((sa, sb))
        return replies[len(calls) - 1]
    monkeypatch.setattr(rag_pipeline, "_judge_pair", fake)
    return calls


class TestJudgeTimeout:
    """F0：JUDGE_TIMEOUT 常量必须存在且被 _judge_pair 真正传给 LLM。

    背景：HEAD 回退后常量丢失 → _judge_pair 内 NameError 被 try 吞掉 →
    verdict 恒「平」→ 裁判从不得参选，B/C 候选白烧两次 LLM 调用。
    """

    def test_judge_timeout_defined(self):
        assert isinstance(rag_pipeline.JUDGE_TIMEOUT, int)
        assert rag_pipeline.JUDGE_TIMEOUT > 0

    def test_judge_pair_passes_timeout_to_llm(self, monkeypatch):
        calls = []

        def fake_call_chat(**k):
            calls.append(k)
            return "A"

        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            fake_call_chat)
        verdict = rag_pipeline._judge_pair(
            "问题A", "SELECT 1", (["x"], [["1"]]),
            "SELECT 2", (["x"], [["2"]]), _LLM_CFG_MC)
        assert calls, "call_chat 应被调用一次（此前 NameError 在调用前抛出）"
        assert calls[0]["timeout"] == rag_pipeline.JUDGE_TIMEOUT
        assert calls[0]["temperature"] == 0.0
        assert verdict == "A"


class TestGenerateCandidates:
    def _base(self, monkeypatch, question, spec, results_by_sql=None,
              hard=None):
        tid = _create_task(question)
        monkeypatch.setattr(rag_pipeline, "gather_value_hints",
                            lambda *a, **k: {})
        monkeypatch.setattr(rag_pipeline, "explain_check",
                            lambda sql, pg, **k: (True, ""))
        if hard is not None:
            monkeypatch.setattr(
                rag_pipeline, "route_difficulty",
                lambda q, s="": (hard, ["forced"] if hard else []))
        _mock_execute(monkeypatch, results_by_sql)
        return tid

    def test_easy_one_candidate_no_judge(self, monkeypatch):
        """简单题+首条非空 → 只用 1 条候选,不进裁判(与现行零行为差异)。"""
        tid = self._base(monkeypatch, "给出所有大学的假期天数", "",
                         results_by_sql={
                             "SELECT 1": (["x"], [["1"], ["2"]])},
                         hard=False)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))

        def boom(*a, **k):
            raise AssertionError("简单题不该调裁判")
        monkeypatch.setattr(rag_pipeline, "_judge_pair", boom)
        out = rag_pipeline.generate_candidates(
            "给出所有大学的假期天数", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        assert out["difficulty"] == "easy"
        assert out["sql"] == "SELECT 1"
        assert out["rows"] == [["1"], ["2"]]
        assert out["candidates"] == 1
        assert list(sqls) == ["SELECT 2", "SELECT 3"]  # B/C 未消费

    def test_easy_empty_two_fallbacks(self, monkeypatch):
        """简单题首条空 → 补 2 条兜底,非空结果胜出。"""
        tid = self._base(monkeypatch, "给出所有大学的假期天数", "",
                         results_by_sql={
                             "SELECT 1": (["x"], []),
                             "SELECT 2": (["x"], []),
                             "SELECT 3": (["x"], [["9"]])},
                         hard=False)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))
        # 空组(代表A) vs C 组 → 裁判判 C(第二方 B 标签)胜
        _mock_judge_pair(monkeypatch, ["B"])
        out = rag_pipeline.generate_candidates(
            "给出所有大学的假期天数", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        assert out["sql"] == "SELECT 3"
        assert out["rows"] == [["9"]]
        assert out["candidates"] == 3

    def test_hard_three_candidates_grouping_then_judge(self, monkeypatch):
        """A/B 同组(行序不同)+C 空组 → 2 组 → 裁判对决,裁判判 A 组胜。"""
        tid = self._base(monkeypatch, "难题", "",
                         results_by_sql={
                             "SELECT 1": (["x"], [["1"], ["2"]]),
                             "SELECT 2": (["x"], [["2"], ["1"]]),
                             "SELECT 3": (["x"], [])},
                         hard=True)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))
        _mock_judge_pair(monkeypatch, ["A"])
        out = rag_pipeline.generate_candidates(
            "难题", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        assert out["difficulty"] == "hard"
        assert out["candidates"] == 3
        assert out["sql"] == "SELECT 1"  # 裁判判 A 组胜
        assert out["judge"] is True

    def test_hard_all_empty_returns_empty(self, monkeypatch):
        tid = self._base(monkeypatch, "难题", "",
                         results_by_sql={
                             "SELECT 1": (["x"], []), "SELECT 2": (["x"], []),
                             "SELECT 3": (["x"], [])},
                         hard=True)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))
        out = rag_pipeline.generate_candidates(
            "难题", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        assert out["rows"] == []
        assert out["candidates"] == 3

    def test_all_candidates_fail_raises_exec_mode(self, monkeypatch):
        """3 条候选执行全失败 → RuntimeError(mode=exec),携带首条 SQL。"""
        tid = _create_task("难题")
        self._base(monkeypatch, "难题", "", results_by_sql={}, hard=True)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))
        monkeypatch.setattr(rag_pipeline, "execute_query",
                            lambda sql, tid2, pg, **k: (_ for _ in ()).throw(
                                RuntimeError(f"boom {sql}")))
        with pytest.raises(RuntimeError) as ei:
            rag_pipeline.generate_candidates(
                "难题", "", tid, _LLM_CFG_MC,
                schema="s", tables=["t"], pg_params={"host": "h"})
        assert ei.value.mode == "exec"
        assert ei.value.last_sql == "SELECT 1"

    def test_all_candidates_gen_fail_raises_gen_mode(self, monkeypatch):
        """生成链全灭(一次都没执行) → mode=gen。"""
        tid = _create_task("难题")
        self._base(monkeypatch, "难题", "", results_by_sql={}, hard=True)
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: (_ for _ in ()).throw(
                                RuntimeError("llm down")))
        with pytest.raises(RuntimeError) as ei:
            rag_pipeline.generate_candidates(
                "难题", "", tid, _LLM_CFG_MC,
                schema="s", tables=["t"], pg_params={"host": "h"})
        assert ei.value.mode == "gen"

    def test_explain_fail_candidate_dropped(self, monkeypatch):
        tid = self._base(monkeypatch, "难题", "",
                         results_by_sql={
                             "SELECT 1": (["x"], [["1"]]),
                             "SELECT 2": (["x"], [["999"]]),
                             "SELECT 3": (["x"], [["1"]])},
                         hard=True)

        def fake_explain(sql, pg, **k):
            return (False, "列不存在") if sql == "SELECT 2" else (True, "")
        monkeypatch.setattr(rag_pipeline, "explain_check", fake_explain)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))
        out = rag_pipeline.generate_candidates(
            "难题", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        # B 被 EXPLAIN 拦截 → A/C 同组直胜,无裁判
        assert out["sql"] == "SELECT 1"
        assert out["candidates"] == 2

    def test_candidate_errors_persisted_to_meta(self, monkeypatch):
        """F6：候选失败原因（gen/explain/exec）应落 meta 供评测排障，
        此前 errors 只进 _CandidatesError 异常，活下来的任务里查无此物。"""
        tid = self._base(monkeypatch, "难题", "",
                         results_by_sql={
                             "SELECT 1": (["x"], [["1"], ["2"]]),
                             "SELECT 2": (["x"], [["1"], ["2"]]),
                             "SELECT 3": (["x"], [])},
                         hard=True)

        def fake_explain(sql, pg, **k):
            return (False, "column bad_col does not exist") \
                if sql == "SELECT 2" else (True, "")
        monkeypatch.setattr(rag_pipeline, "explain_check", fake_explain)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))
        rag_pipeline.generate_candidates(
            "难题", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        task = rag_pipeline.get_task(tid)
        errs = task["meta"].get("sql_candidate_errors", "")
        assert "B:explain" in errs
        assert "bad_col" in errs

    def test_candidate_errors_absent_when_clean(self, monkeypatch):
        """F6：候选全部一次通过时 meta 无 errors 记录（空串）。"""
        tid = self._base(monkeypatch, "难题", "",
                         results_by_sql={
                             "SELECT 1": (["x"], [["1"], ["2"]]),
                             "SELECT 2": (["x"], [["2"], ["1"]]),
                             "SELECT 3": (["x"], [])},
                         hard=True)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))
        rag_pipeline.generate_candidates(
            "难题", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        task = rag_pipeline.get_task(tid)
        assert task["meta"].get("sql_candidate_errors", "") == ""

    def test_toggle_off_single_path(self, monkeypatch):
        """QA_MULTI_CANDIDATE=0 → 难题也走单候选(一键回退 v8 行为)。"""
        monkeypatch.setenv("QA_MULTI_CANDIDATE", "0")
        monkeypatch.setattr(rag_pipeline, "MULTI_CANDIDATE", False)
        tid = self._base(monkeypatch, "难题", "",
                         results_by_sql={"SELECT 1": (["x"], [["1"]])},
                         hard=True)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))

        def boom(*a, **k):
            raise AssertionError("开关关 → 不该做难度路由")
        monkeypatch.setattr(rag_pipeline, "route_difficulty", boom)
        out = rag_pipeline.generate_candidates(
            "难题", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        assert out["candidates"] == 1
        assert out["difficulty"] == "off"

    def test_difficulty_meta_written(self, monkeypatch):
        tid = self._base(monkeypatch, "难题", "",
                         results_by_sql={
                             "SELECT 1": (["x"], []), "SELECT 2": (["x"], []),
                             "SELECT 3": (["x"], [])},
                         hard=True)
        sqls = iter(["SELECT 1", "SELECT 2", "SELECT 3"])
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda *a, **k: next(sqls))
        rag_pipeline.generate_candidates(
            "难题", "", tid, _LLM_CFG_MC,
            schema="s", tables=["t"], pg_params={"host": "h"})
        task = rag_pipeline.get_task(tid)
        assert task["artifacts"]["sql_candidate_difficulty"] == "hard"


class TestExtractCandidateSqlBalancedCut:
    """_extract_candidate_sql 配平切点：v9 回归——多行子查询的换行 SELECT
    曾被 starts[-1] 切进子查询内部，留下孤儿右括号导致 EXPLAIN 全灭。"""

    def test_multiline_subquery_not_cut(self):
        sql = (
            "SELECT t.city, COUNT(*) AS n\n"
            "FROM \"s\".scenic_area t\n"
            "WHERE t.area_type <> '动物园'\n"
            "  AND t.city IN (\n"
            "    SELECT city\n"
            "    FROM \"s\".scenic_area\n"
            "    WHERE area_type = '动物园'\n"
            ")\n"
            "GROUP BY t.city\n"
            "HAVING COUNT(*) > 5\n"
            "ORDER BY n DESC"
        )
        out = rag_pipeline._extract_candidate_sql(sql)
        assert out == sql
        assert out.count("(") == out.count(")")

    def test_not_in_subquery_flush_indent(self):
        sql = (
            "SELECT e.name\n"
            "FROM \"s\".enterprise e\n"
            "WHERE e.enterprise_id NOT IN (\n"
            "    SELECT DISTINCT enterprise_id\n"
            "    FROM \"s\".enterprise_financing\n"
            ")\n"
            "ORDER BY e.name"
        )
        out = rag_pipeline._extract_candidate_sql(sql)
        assert out == sql
        assert out.count("(") == out.count(")")

    def test_plain_select_unchanged(self):
        assert rag_pipeline._extract_candidate_sql("SELECT 1") == "SELECT 1"

    def test_paren_inside_string_literal(self):
        sql = "SELECT a FROM t\nWHERE b = 'x(y' ORDER BY a"
        assert rag_pipeline._extract_candidate_sql(sql) == sql

    def test_reason_preamble_still_skipped(self):
        text = (
            "目标：查有融资历史的企业注册资本。\n"
            "SELECT e.name, e.registered_capital\n"
            "FROM \"s\".enterprise e\n"
            "WHERE e.enterprise_id IN (\n"
            "    SELECT enterprise_id FROM \"s\".enterprise_financing\n"
            ")\n"
            "ORDER BY e.name"
        )
        out = rag_pipeline._extract_candidate_sql(text)
        assert out.startswith("SELECT e.name")
        assert out.count("(") == out.count(")")

    def test_cte_kept_whole(self):
        sql = "WITH x AS (\n    SELECT city FROM \"s\".t\n)\nSELECT city FROM x"
        out = rag_pipeline._extract_candidate_sql(sql)
        assert out == sql

    def test_two_statements_still_last_one(self):
        out = rag_pipeline._extract_candidate_sql(
            "SELECT 1 FROM t1;\nSELECT 2 FROM t2;")
        assert out == "SELECT 2 FROM t2;"

# 通用化原则规则专用 mini spec：格式与 render_assets 产出一致（## 小节 + | 字段表 +
# `- 表名：描述` + `- 指标名：= 公式`）。P1 的公式故意写成 AVG(wait_seconds_avg)
# 而不是 v18 硬编码的 AVG(avg_wait_time)，以证明口径确实读自 spec。
_PRINCIPLE_SPEC = """## 表清单与粒度
- didi_taxi_travel：滴滴打车出行数据，记录日订单量、人均打车次数与平均等待时间（粒度：每行代表一条出行记录）
- zoo：动物园主数据表，记录动物园的基本信息、占地面积、门票价格及动物种类（粒度：每行代表一个动物园）

## 字段说明与用户说法映射
| 表名 Table | 字段名 Field | 字段说明 Description | 用户说法 User Terms | 单位 Unit |
|------------|-------------|----------------------|---------------------|-----------|
| didi_taxi_travel | avg_wait_time | 滴滴打车平均等待时长 | 平均等待时间、等车时间 | 分 |
| enterprise | registered_capital | 企业注册资本金额 | 注册资本、注册资金 | 万/亿/元 |

## 指标计算规则
- 平均等待时间：= AVG(wait_seconds_avg)，按 season、city 等维度分组时取组内均值（涉及字段：avg_wait_time），单位：分

## 业务词映射
- 等车时间 → 平均等待时间

## SQL生成规则
- 口径一致性：排序/过滤字段必须与问题指标同口径，不得用近似指标替代。
"""


class TestGeneralPrincipleRules:
    """通用化原则规则（P1 口径 / P2 平局 / P3 单位 / P4 内层）读自 spec 建表画像。"""

    def test_spec_none_is_noop(self):
        sql = ('SELECT city, AVG(avg_wait_time) AS w FROM "s"."didi_taxi_travel" '
               'GROUP BY city ORDER BY w ASC LIMIT 5')
        assert rag_pipeline._deterministic_sql_fix(
            "哪个城市的平均等待时间最高", sql) is None
        assert rag_pipeline._deterministic_sql_fix(
            "哪个城市的平均等待时间最高", sql, None) is None
        # P2 候选形态（裸单键 + LIMIT）在无 spec 时同样 no-op（2-arg 冻结）
        tiebreak_sql = ('SELECT season, 1 AS cnt FROM "s"."didi_taxi_travel" '
                        'GROUP BY season ORDER BY cnt DESC LIMIT 3')
        assert rag_pipeline._deterministic_sql_fix(
            "哪个季节的记录最多", tiebreak_sql) is None

    def test_p1_caliber_reads_formula_from_spec(self):
        sql = ('SELECT city, AVG(avg_wait_time) AS w FROM "s"."didi_taxi_travel" '
               'GROUP BY city ORDER BY w ASC LIMIT 5')
        r = rag_pipeline._deterministic_sql_fix(
            "哪个城市的平均等待时间最高", sql, _PRINCIPLE_SPEC)
        assert r and r[0] == "caliber"
        assert "ORDER BY AVG(wait_seconds_avg) DESC LIMIT 5" in r[1]

    def test_p1_composite_key_untouched(self):
        # 复合公式排序键（v18 复合赢者）不动
        sql = ('SELECT season, AVG(avg_wait_time) AS w FROM "s"."didi_taxi_travel" '
               'GROUP BY season ORDER BY avg(daily_order_count * avg_wait_time) ASC LIMIT 1')
        assert rag_pipeline._deterministic_sql_fix(
            "哪个城市的平均等待时间最高", sql, _PRINCIPLE_SPEC) is None

    def test_p1_time_dimension_skipped(self):
        sql = ('SELECT d, AVG(avg_wait_time) AS w FROM "s"."didi_taxi_travel" '
               'GROUP BY d ORDER BY w DESC LIMIT 1')
        r = rag_pipeline._deterministic_sql_fix(
            "哪一天的平均等待时间最长", sql, _PRINCIPLE_SPEC)
        assert r is None or r[0] != "caliber"

    def test_p1_dimension_must_match_group(self):
        sql = ('SELECT season, AVG(avg_wait_time) AS w FROM "s"."didi_taxi_travel" '
               'GROUP BY season ORDER BY w ASC LIMIT 5')
        r = rag_pipeline._deterministic_sql_fix(
            "哪个城市的平均等待时间最高", sql, _PRINCIPLE_SPEC)
        assert r is None or r[0] != "caliber"

    def test_p2_tiebreak_appends_collate_c(self):
        sql = ('SELECT season, 1 AS cnt FROM "s"."didi_taxi_travel" '
               'GROUP BY season ORDER BY cnt DESC LIMIT 3')
        r = rag_pipeline._deterministic_sql_fix("哪个季节的记录最多", sql, _PRINCIPLE_SPEC)
        assert r and r[0] == "tiebreak"
        assert 'ORDER BY cnt DESC, season COLLATE "C" DESC LIMIT 3' in r[1]

    def test_p2_gates(self):
        base = 'SELECT season, 1 AS cnt FROM "s"."didi_taxi_travel" '
        for sql in (
            base + 'WHERE season IS NOT NULL GROUP BY season ORDER BY cnt DESC LIMIT 3',
            'SELECT DISTINCT season FROM "s"."didi_taxi_travel" GROUP BY season ORDER BY cnt DESC LIMIT 3',
            base + 'GROUP BY season ORDER BY cnt DESC, season COLLATE "C" DESC LIMIT 3',
            base + 'GROUP BY season ORDER BY avg(x * y) DESC LIMIT 3',
        ):
            assert rag_pipeline._deterministic_sql_fix(
                "哪个季节的记录最多", sql, _PRINCIPLE_SPEC) is None
        # 无 LIMIT 的「哪个…最多」现由 P5 追加 LIMIT 1（正确行为，非 P2 tiebreak）
        r = rag_pipeline._deterministic_sql_fix(
            "哪个季节的记录最多", base + 'GROUP BY season ORDER BY cnt DESC',
            _PRINCIPLE_SPEC)
        assert r and r[0] == "extreme_limit"

    def test_p3_unit_literal_scaled_only_for_spec_unit_columns(self):
        sql = ("SELECT e.id FROM \"s\".\"enterprise\" e "
               "WHERE e.registered_capital > '1000万'")
        r = rag_pipeline._deterministic_sql_fix(
            "注册资本超过1000万的企业", sql, _PRINCIPLE_SPEC)
        assert r and r[0] == "invest_unit"
        assert "registered_capital > '10000000'" in r[1] and "''" not in r[1]
        # 未声明 万/亿 单位的列不动
        sql2 = ("SELECT season FROM \"s\".\"didi_taxi_travel\" "
                "WHERE avg_wait_time > '1000万'")
        assert rag_pipeline._deterministic_sql_fix(
            "等待时间超过1000万的季节", sql2, _PRINCIPLE_SPEC) is None
        # 裸数值字面量不动（2e3f `<= 10000` 一类赢者保护）
        sql3 = ("SELECT season FROM \"s\".\"didi_taxi_travel\" "
                "WHERE avg_wait_time <= 10000")
        assert rag_pipeline._deterministic_sql_fix(
            "等车时间不超过1000万的季节", sql3, _PRINCIPLE_SPEC) is None

    def test_p4_notin_inner_uses_spec_tables(self):
        sql = ('SELECT name FROM "s"."zoo" WHERE city NOT IN '
               '(SELECT city FROM "s"."zoo" GROUP BY city '
               'ORDER BY COUNT(*) ASC, MAX(entry_id) DESC LIMIT 2)')
        r = rag_pipeline._deterministic_sql_fix(
            "不属于动物园最少的两个城市，给出其他城市的动物园", sql, _PRINCIPLE_SPEC)
        assert r and r[0] == "notin_inner"
        assert 'ORDER BY COUNT(*) ASC, city COLLATE "C" ASC LIMIT 2' in r[1]
        assert "MAX(entry_id)" not in r[1]
        # 方向随问题极值词（最多 → DESC）
        r2 = rag_pipeline._deterministic_sql_fix(
            "不属于动物园最多的两个城市，给出其他城市的动物园", sql, _PRINCIPLE_SPEC)
        assert r2 and r2[0] == "notin_inner"
        assert 'ORDER BY COUNT(*) DESC, city COLLATE "C" DESC LIMIT 2' in r2[1]

    def test_p4_gates(self):
        zoo_having = ('SELECT name FROM "s"."zoo" WHERE city NOT IN '
                      '(SELECT city FROM "s"."zoo" GROUP BY city HAVING COUNT(*) > 2)')
        zoo_union = ('SELECT name FROM "s"."zoo" WHERE city NOT IN '
                     '(SELECT city FROM "s"."zoo" GROUP BY city UNION '
                     'SELECT city FROM "s"."museum" GROUP BY city)')
        q = "不属于动物园最少的两个城市，给出其他城市的动物园"
        assert rag_pipeline._deterministic_sql_fix(q, zoo_having, _PRINCIPLE_SPEC) is None
        assert rag_pipeline._deterministic_sql_fix(q, zoo_union, _PRINCIPLE_SPEC) is None
        # 实体词在 spec 里解析不到表 → 不改写
        unknown = ('SELECT name FROM "s"."park" WHERE city NOT IN '
                   '(SELECT city FROM "s"."park" GROUP BY city ORDER BY COUNT(*) ASC LIMIT 2)')
        assert rag_pipeline._deterministic_sql_fix(
            "不属于游乐园最少的两个城市", unknown, _PRINCIPLE_SPEC) is None


class TestExtremeSingularLimit:
    """P5 极值单数：问题为「哪个/哪座X最Y」单数意图 + winner 有 ORDER BY 无 LIMIT
    → 追加 LIMIT 1。排名/前N/复数（哪些）不触发，避免误伤。"""

    def test_extreme_singular_adds_limit_one(self):
        sql = ('SELECT province, ROUND(AVG(h+u),2) AS a FROM "s"."k12" '
               'GROUP BY province ORDER BY a DESC')
        r = rag_pipeline._p5_extreme_singular_limit(
            "哪个省份的假期平均最多", sql, _PRINCIPLE_SPEC)
        assert r and r[0] == "extreme_limit"
        assert r[1].rstrip().endswith("ORDER BY a DESC LIMIT 1")

    def test_plural_not_touched(self):
        # 「哪些省份」复数 → 不加 LIMIT
        sql = ('SELECT province, ROUND(AVG(h+u),2) AS a FROM "s"."k12" '
               'GROUP BY province ORDER BY a DESC')
        assert rag_pipeline._p5_extreme_singular_limit(
            "哪些省份的假期平均最多", sql, _PRINCIPLE_SPEC) is None

    def test_existing_limit_untouched(self):
        sql = ('SELECT province, AVG(x) AS a FROM "s"."k12" '
               'GROUP BY province ORDER BY a DESC LIMIT 3')
        assert rag_pipeline._p5_extreme_singular_limit(
            "哪个省份最高", sql, _PRINCIPLE_SPEC) is None

    def test_no_order_by_untouched(self):
        sql = 'SELECT province FROM "s"."k12" GROUP BY province'
        assert rag_pipeline._p5_extreme_singular_limit(
            "哪个省份最高", sql, _PRINCIPLE_SPEC) is None


class TestDoubleNegationDirection:
    """P6 双重否定方向：「不属于不到N个的X」= NOT IN(HAVING COUNT(*) < N)。
    winner 若把内层写成 >= / > 的反向，纠正为严格 < 。仅当问题含明确
    「不属于…不到/不足/少于…」双重否定形态且内层是 HAVING COUNT 比较时触发。"""

    def test_double_negation_flips_ge_to_lt(self):
        sql = ('SELECT name FROM "s"."scenic_spot" WHERE city NOT IN '
               '(SELECT city FROM "s"."scenic_spot" GROUP BY city '
               'HAVING COUNT(*) >= 5)')
        r = rag_pipeline._p6_double_negation_direction(
            "找出不属于景区不到5个的城市，以及这些城市有哪些景区", sql, _PRINCIPLE_SPEC)
        assert r and r[0] == "double_negation"
        assert "HAVING COUNT(*) < 5" in r[1]
        assert ">=" not in r[1]

    def test_single_negation_not_touched(self):
        # 「属于…不到5个」非双重否定（无 不属于/不在/除…外）→ 不动
        sql = ('SELECT name FROM "s"."scenic_spot" WHERE city IN '
               '(SELECT city FROM "s"."scenic_spot" GROUP BY city '
               'HAVING COUNT(*) >= 5)')
        assert rag_pipeline._p6_double_negation_direction(
            "找出景区不到5个的城市", sql, _PRINCIPLE_SPEC) is None

    def test_already_correct_direction_untouched(self):
        sql = ('SELECT name FROM "s"."scenic_spot" WHERE city NOT IN '
               '(SELECT city FROM "s"."scenic_spot" GROUP BY city '
               'HAVING COUNT(*) < 5)')
        assert rag_pipeline._p6_double_negation_direction(
            "不属于景区不到5个的城市", sql, _PRINCIPLE_SPEC) is None


class TestCastUnitScale:
    """P7 带单位列被 CAST 剥皮后与未换算字面量比较 → 按问题单位换算右值。

    场景：spec 声明 investment_amount 单位 万/亿，LLM 生成
    `CAST(REGEXP_REPLACE(investment_amount,...)) <= 1000`（把"1000万"剥成 1000），
    但问题说「1000万」应为 1e7。纠正字面量为换算后的数值。"""

    _UNIT_SPEC = """## 字段说明与用户说法映射
| 表名 Table | 字段名 Field | 字段说明 Description | 用户说法 User Terms | 单位 Unit |
|---|---|---|---|---|
| investment_company | investment_amount | 投资金额 | 融资额、投资额 | 万/亿（元） |
"""

    def test_cast_stripped_literal_scaled(self):
        sql = ('SELECT e.name FROM "s"."investment_company" ic '
               "WHERE CAST(REGEXP_REPLACE(ic.investment_amount, '[^0-9.\\-]', '', 'g') "
               "AS NUMERIC) <= 1000")
        r = rag_pipeline._p7_cast_unit_scale(
            "在投资公司的融资额最多1000万时给出企业", sql, self._UNIT_SPEC)
        assert r and r[0] == "cast_unit"
        assert "<= 10000000" in r[1]
        assert "<= 1000 " not in r[1] and not r[1].rstrip().endswith("<= 1000")

    def test_non_unit_column_untouched(self):
        sql = ('SELECT x FROM "s"."other" '
               "WHERE CAST(REGEXP_REPLACE(x, '[^0-9.\\-]', '', 'g') AS NUMERIC) <= 1000")
        assert rag_pipeline._p7_cast_unit_scale(
            "数量不超过1000万", sql, self._UNIT_SPEC) is None

    def test_question_without_unit_untouched(self):
        sql = ('SELECT x FROM "s"."investment_company" ic '
               "WHERE CAST(REGEXP_REPLACE(ic.investment_amount, '[^0-9.\\-]', '', 'g') "
               "AS NUMERIC) <= 1000")
        assert rag_pipeline._p7_cast_unit_scale(
            "融资额不超过1000", sql, self._UNIT_SPEC) is None

    def test_already_scaled_literal_untouched(self):
        # 字面量已 >= 换算值（已是统一数值）→ 不动
        sql = ('SELECT x FROM "s"."investment_company" ic '
               "WHERE CAST(REGEXP_REPLACE(ic.investment_amount, '[^0-9.\\-]', '', 'g') "
               "AS NUMERIC) <= 10000000")
        assert rag_pipeline._p7_cast_unit_scale(
            "融资额最多1000万", sql, self._UNIT_SPEC) is None



# ============================================================
# 比较词→算子映射：唯一性 + DuSQL 惯例对齐（A 类修复守护）
# ------------------------------------------------------------
# 背景：v21 之前 SQL_SYSTEM_PROMPT 里存在两处「比较词→算子」映射且互相矛盾
# （规则15 说 最少→>=，规则16 子块说 最少/最低→>），导致模型行为不可预测。
# 本组测试锁死：① 每个边界词在全 prompt 中只出现一种算子映射（去重）；
# ② 映射采用 DuSQL 标注惯例（经 train+dev 全量统计确定，见诊断报告）。
# 取舍声明：本系统比较词口径以 DuSQL 惯例为准，非纯自然中文语义——
# 「最少N」取严格 >（DuSQL 72% 如此），违反直觉但为与评测对齐的刻意决策。
# ============================================================

import re as _re


def _extract_op_map(prompt: str):
    """从 SQL_SYSTEM_PROMPT 提取 {比较词: set(算子)}。

    匹配形如「A / B / C → `<`」的行，把箭头左侧斜杠分隔的词各映射到右侧算子。
    仅认反引号包裹的算子，避免误吞正文里的 < / >。
    """
    out = {}
    line_re = _re.compile(r"([^\n]+?)→\s*`(>=|<=|<>|!=|>|<|=)`")
    for m in line_re.finditer(prompt):
        left, op = m.group(1), m.group(2)
        # 拆左侧词：按 / 或 、 分隔，剥括号注释（如「最多(接数字)」→「最多」）
        for raw in _re.split(r"[/、]", left):
            term = _re.sub(r"\(.*?\)", "", raw).strip()
            if not term or len(term) > 4:
                continue
            out.setdefault(term, set()).add(op)
    return out


# 期望映射（DuSQL 惯例：train+dev 全量统计的主导算子）
_EXPECTED_OPS = {
    "至少": ">=",
    "不低于": ">=",
    "不少于": ">=",
    "不超过": "<=",
    "不高于": "<=",
    "至多": "<=",
    "最多": "<=",   # DuSQL 67% <=
    "最少": ">",    # DuSQL 72% > —— 刻意向评测对齐，非自然中文（>=）
}


class TestComparisonOperatorConvention:
    def test_each_boundary_word_has_unique_mapping(self):
        """每个边界词在全 prompt 中只能有一种算子映射（消除 v21 双份矛盾）。"""
        m = _extract_op_map(rag_pipeline.SQL_SYSTEM_PROMPT)
        dup = {w: ops for w, ops in m.items() if len(ops) > 1}
        assert not dup, f"存在自相矛盾的比较词映射: {dup}"

    def test_boundary_words_match_dusql_convention(self):
        """边界词映射须等于 DuSQL 惯例（含 最少→> 的刻意对齐）。"""
        m = _extract_op_map(rag_pipeline.SQL_SYSTEM_PROMPT)
        for w, expected in _EXPECTED_OPS.items():
            assert w in m, f"prompt 缺少比较词映射: {w}"
            assert m[w] == {expected}, (
                f"『{w}』应映射 {expected}，实际 {m[w]}（若改口径需同步诊断报告）")

    def test_no_legacy_duplicate_block(self):
        """规则16 里遗留的第二处边界映射（817–819 行式样）必须已删除。"""
        p = rag_pipeline.SQL_SYSTEM_PROMPT
        # 旧块特征：一行内同时出现「最多…<=」与「最少…>」的分号并列写法
        legacy = _re.search(r"最多[^\n]*?<=\s*；\s*最少", p)
        assert legacy is None, "仍残留规则16 重复边界块，未去重"

    def test_strict_and_inclusive_words_present(self):
        """基本健全性：严格词与包含词都仍在 prompt 中（防止删过头）。"""
        p = rag_pipeline.SQL_SYSTEM_PROMPT
        for w in ("不到", "超过", "至少", "最多"):
            assert w in p, f"比较词 {w} 意外缺失"


# ============================================================
# 列类型注入：真实列清单须区分「裸数值(禁 CAST)」与「带单位(需剥单位)」
# 根因：idx10 模型把已是 DECIMAL 的 avg_taxi_count 套 REGEXP_REPLACE →
#       function regexp_replace(numeric) does not exist，重试也没救回。
#       schema.json 本有字段类型，但 load_table_columns 只取名字丢弃了类型。
# ============================================================

class TestColumnTypeInjection:
    def _write_schema_json(self, tmp_path, schema):
        import json as _json
        d = {"tables": [
            {"表名": "didi_taxi_travel", "columns": [
                {"字段名": "temperature", "字段类型": "VARCHAR"},
                {"字段名": "avg_taxi_count", "字段类型": "DECIMAL"},
                {"字段名": "season", "字段类型": "VARCHAR"},
                {"字段名": "ride_cnt", "字段类型": "INT"},
            ]}]}
        pdir = tmp_path / schema
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "database_schema.json").write_text(
            _json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return str(tmp_path)

    def test_load_column_types_returns_type_map(self, tmp_path):
        schema = "deadbeef00000001"
        assets = self._write_schema_json(tmp_path, schema)
        tm = rag_pipeline.load_column_types(schema, assets_dir=assets)
        assert tm is not None
        assert tm["didi_taxi_travel"]["avg_taxi_count"] == "DECIMAL"
        assert tm["didi_taxi_travel"]["temperature"] == "VARCHAR"
        assert tm["didi_taxi_travel"]["ride_cnt"] == "INT"

    def test_build_prompt_marks_bare_numeric_no_cast(self, tmp_path, monkeypatch):
        """_build_sql_prompt 生成的真实列清单里，DECIMAL/INT 列应标注禁 CAST。"""
        schema = "cafebabefeedf00d"
        assets = self._write_schema_json(tmp_path, schema)
        table_columns = {"didi_taxi_travel": ["temperature", "avg_taxi_count",
                                              "season", "ride_cnt"]}
        # 避免真实取值预取干扰（无 pg_params）
        prompt = rag_pipeline._build_sql_prompt(
            "哪个季节平均温度低于人均打车次数高于0.01次", "", "t-none",
            schema=schema, tables=["didi_taxi_travel"],
            table_columns=table_columns, column_types_dir=assets)
        # DECIMAL 列 avg_taxi_count 必须被标为裸数值/禁包装
        seg = next((ln for ln in prompt.splitlines()
                   if "avg_taxi_count" in ln), "")
        assert ("裸数值" in seg or "禁" in seg) and "DECIMAL" in seg.upper(), \
            f"avg_taxi_count 未标注为裸数值禁 CAST：{seg!r}"

    def test_build_prompt_missing_types_degrades_gracefully(self):
        """拿不到类型信息时不报错，退回原纯列名清单。"""
        prompt = rag_pipeline._build_sql_prompt(
            "问题", "", "t-none", schema="nosuchschema9999",
            tables=["x"], table_columns={"x": ["a", "b"]},
            column_types_dir="/nonexistent_zzz")
        assert "真实列清单" in prompt
        assert "a" in prompt and "b" in prompt


class TestRatioMetricRule:
    """O1 复活：「每〔分母单位〕平均〔分子指标〕」→ 度量列/计数列 逐行相除。

    DuSQL 全量 231 例一致证实该句式可推（每个城市平均服务用户=服务用户数量/覆盖城市数、
    每人每次骑车距离=人均骑车距离/人均骑车次数 等）。旧 prompt 只给了公式形状
    （SUM(A/B)）却没教怎么定分子/分母，模型把名字含『人均』的现成列当最终值而漏去除数。
    """

    def _rule_seg(self):
        # 取「逐行复合指标」到下一条 bullet 之间的规则段
        text = rag_pipeline.SQL_SYSTEM_PROMPT
        start = text.find("逐行复合指标")
        assert start != -1, "缺少『逐行复合指标』规则"
        end = text.find("\n    \"- ", start + 5)
        return text[start:end if end != -1 else start + 800]

    def test_rule_has_numerator_denominator_identification(self):
        seg = self._rule_seg()
        assert "分子" in seg and "分母" in seg, "规则未讲分子/分母识别"
        assert "计数列" in seg or "计数" in seg, "规则未指出分母是计数列"

    def test_rule_has_worked_examples(self):
        """必须带具体示例，否则模型不会照做（prompt-only 教训）。"""
        seg = self._rule_seg()
        assert "骑车距离 / 人均骑车次数" in seg.replace(" ", "") or \
               "人均骑车距离/人均骑车次数" in seg.replace(" ", ""), \
               f"缺 idx15 型除法示例：{seg!r}"
        assert "服务用户数量/覆盖城市数" in seg.replace(" ", ""), \
               "缺『每个城市平均服务用户』示例"

    def test_rule_warns_against_bare_column(self):
        """明确警告别把含『人均/每次』的现成列当最终值。"""
        seg = self._rule_seg()
        assert "漏去除数" in seg or "别把" in seg, "缺『勿用裸列冒充』警告"




class TestStandardizedNumericNoDoubleScale:
    """unit-normalize-consistency T4: 已标准化(numeric裸列)不得被剥皮/二次换算。"""

    def _spec(self):
        return """## 字段说明与用户说法映射
| 表名 | 字段名 | 字段说明 | 用户说法 | 单位 |
| brand | registered_capital | 已折算标准数值列：金额存绝对元，直接比较禁CAST | 注册资本 | 万元 |
| rank | revenue_ratio | 已折算标准数值列：比例存0~1小数，直接比较禁CAST | 营收占比 | % |
"""

    def test_numeric_col_not_wrapped_by_p7(self):
        # 标准化列为裸列无 CAST(REGEXP_REPLACE)，P7 模式不匹配 → 不改写
        sql = "SELECT name FROM brand WHERE registered_capital >= 100000000"
        assert rag_pipeline._p7_cast_unit_scale("注册资本不小于1亿", sql, self._spec()) is None

    def test_percent_col_bare_compare_untouched(self):
        sql = "SELECT x FROM rank WHERE revenue_ratio <= 0.1"
        assert rag_pipeline._p7_cast_unit_scale("利润占比最多10%", sql, self._spec()) is None


class TestP8NormalizedUnitThreshold:
    """P8: 已标准化列(存基准单位) + 问题用异单位阈值 + SQL未换算 → 确定性换算。"""

    def _spec(self):
        return """## 字段说明与用户说法映射
| 表名 | 字段名 | 字段说明 | 用户说法 | 单位 |
| amusement_park | area | 本列已统一折算为平方米基准，禁止CAST剥皮 | 面积 | 平方米/公顷/平方公里/亩 |
"""

    def test_fixes_unconverted_hectare_threshold(self):
        # 问题'100公顷'=1e6平方米, SQL错写 >100 → 应改成 >1000000
        sql = "SELECT name FROM amusement_park WHERE area > 100"
        r = rag_pipeline._p8_normalized_unit_threshold("面积超过100公顷的游乐园名称", sql, self._spec())
        assert r is not None
        assert "area > 1000000" in r[1]

    def test_leaves_already_converted(self):
        sql = "SELECT name FROM amusement_park WHERE area > 1000000"
        r = rag_pipeline._p8_normalized_unit_threshold("面积超过100公顷的游乐园名称", sql, self._spec())
        assert r is None  # 已正确换算, 不碰

    def test_same_unit_no_change(self):
        # 问题用基准单位本身(万平方米), 无需换算
        sql = "SELECT name FROM scenic_spot WHERE area > 1000000"
        r = rag_pipeline._p8_normalized_unit_threshold("占地面积大于100万平方米的景区有哪些？", sql, self._spec())
        assert r is None

    # ---- 百分比阈值（#12 elderly_ratio 场景）----
    def _pct_spec(self):
        return """## 字段说明与用户说法映射
| 表名 | 字段名 | 字段说明 | 用户说法 | 单位 |
| city | elderly_ratio | 本列已统一折算为0~1小数基准，禁止CAST剥皮 | 老年人口占比 | % |
"""

    def test_fixes_unconverted_percent_threshold(self):
        # 库存0~1小数, 问题'大于30%', SQL错写 >30 → 应改成 >0.3
        sql = "SELECT city_name FROM city WHERE elderly_ratio > 30"
        r = rag_pipeline._p8_normalized_unit_threshold(
            "哪些城市老年人口占比大于30%", sql, self._pct_spec())
        assert r is not None
        assert "elderly_ratio > 0.3" in r[1]

    def test_leaves_already_converted_percent(self):
        sql = "SELECT city_name FROM city WHERE elderly_ratio > 0.3"
        r = rag_pipeline._p8_normalized_unit_threshold(
            "哪些城市老年人口占比大于30%", sql, self._pct_spec())
        assert r is None  # 已是0~1小数, 不碰

    def test_percent_le_threshold(self):
        # <= 10% → <= 0.1
        sql = "SELECT x FROM t WHERE profit_ratio <= 10"
        spec = """## 字段说明与用户说法映射
| 表名 | 字段名 | 字段说明 | 用户说法 | 单位 |
| t | profit_ratio | 折算为0~1小数 | 利润占比 | % |
"""
        r = rag_pipeline._p8_normalized_unit_threshold("利润占比不超过10%", sql, spec)
        assert r is not None
        assert "profit_ratio <= 0.1" in r[1]

    def test_percent_below_one_not_touched(self):
        # SQL裸值已是0~1(如 0.5), 不应被当成"未换算"再除
        sql = "SELECT x FROM t WHERE elderly_ratio > 0.5"
        r = rag_pipeline._p8_normalized_unit_threshold(
            "老年人口占比大于50%", sql, self._pct_spec())
        assert r is None


# ============================================================
# 改写阶段新增 normalized_query 字段（change: rewrite-lexical-normalization T1）
# 背景：SQL_SYSTEM_PROMPT 规则 15 用「prompt 硬约束」定边界词算子已被消融证伪
# （模型不遵守），改为「把输入移进模型舒适区」——在改写阶段把有歧义/刻意偏离的
# 边界词（最多/至多/最少/最低/至少）替换为显式含界表述（「不超过 N（含 N）」/
# 「高于 N（不含 N）」），SQL 侧消费该归一文本。
# 口径唯一真源仍是规则 15；本任务用模块级 BOUNDARY_NORMALIZE_TABLE + 守护测试
# 锁死两处一致，杜绝手抄漂移。「最少/最低→严格 >」是 DuSQL 刻意偏离，非自然中文。
# spec: openspec/changes/rewrite-lexical-normalization/specs/rewrite-lexical/spec.md R1/R2
# ============================================================

class TestRewriteNormalizedField:
    """R1：改写输出 JSON 增 normalized_query；R2：口径与规则 15 单一事实源一致。"""

    def test_parse_returns_triplet_with_normalized(self):
        """三字段齐全时返回 (query, entities, normalized_query)。"""
        got = rag_pipeline._parse_rewrite_json(
            '{"query":"q","entities":[],"normalized_query":"n"}')
        assert got == ("q", [], "n")

    def test_missing_normalized_key_falls_back_to_query(self):
        """缺 normalized_query 键 → 第三值等于 query 值（降级语义内建）。"""
        q, ents, norm = rag_pipeline._parse_rewrite_json(
            '{"query":"改写后的检索描述","entities":["网络设备"]}')
        assert q == "改写后的检索描述"
        assert ents == ["网络设备"]
        assert norm == "改写后的检索描述"

    def test_non_string_or_blank_normalized_falls_back_to_query(self):
        """normalized_query 为非字符串 / 空串 / 全空白 → 第三值等于 query 值。"""
        for bad in (123, None, [], {"a": 1}, "", "   \t "):
            payload = {
                "query": "出场次数高于40（不含40）",
                "entities": [],
                "normalized_query": bad,
            }
            _q, _ents, norm = rag_pipeline._parse_rewrite_json(
                json.dumps(payload, ensure_ascii=False))
            assert norm == "出场次数高于40（不含40）", f"bad={bad!r} 未回退到 query"

    def test_non_json_degrade_third_value_is_original_text(self):
        """整体非 JSON 的降级路径：第三值同样回退为原文（stripped），语义不变。"""
        q, ents, norm = rag_pipeline._parse_rewrite_json("  用户原始问题  ")
        assert q == "用户原始问题"
        assert ents == []
        assert norm == "用户原始问题"

    def test_prompt_mentions_field_and_all_table_words(self):
        """REWRITE_SYSTEM_PROMPT 须含新字段名、表内全部 5 个原词、以及「不含」显式界说明。"""
        p = rag_pipeline.REWRITE_SYSTEM_PROMPT
        assert "normalized_query" in p, "prompt 未提及 normalized_query 字段"
        for w in ("最多", "至多", "最少", "最低", "至少"):
            assert w in p, f"prompt 缺少边界词映射: {w}"
        assert "不含" in p, "prompt 缺少『（不含 N）』这类显式严格界说明"

    def test_table_guard_matches_sql_rule15(self):
        """守护：BOUNDARY_NORMALIZE_TABLE 每词的算子列必须与规则 15 提取结果逐词一致。"""
        m = _extract_op_map(rag_pipeline.SQL_SYSTEM_PROMPT)
        for w, (_phrasing, op) in rag_pipeline.BOUNDARY_NORMALIZE_TABLE.items():
            assert w in m, f"规则 15 缺少边界词 {w}，无法核对口径"
            assert m[w] == {op}, (
                f"口径漂移：『{w}』规则15 映射 {sorted(m[w])}，"
                f"BOUNDARY_NORMALIZE_TABLE 为 {op}（改规则15 须同步本表）")

    def test_prompt_mapping_text_generated_from_table(self):
        """验收补充：prompt 中的映射行由表拼接生成（改表即改文案，无手抄副本）。"""
        seg = rag_pipeline._boundary_map_prompt_segment()
        assert seg.strip(), "映射段为空"
        for w, (phrasing, op) in rag_pipeline.BOUNDARY_NORMALIZE_TABLE.items():
            assert phrasing in seg, f"映射段缺少归一措辞 {phrasing}（来自 {w}）"
            assert w in seg, f"映射段缺少原词 {w}"
        assert seg in rag_pipeline.REWRITE_SYSTEM_PROMPT, (
            "REWRITE_SYSTEM_PROMPT 未内嵌 _boundary_map_prompt_segment() 的输出")
