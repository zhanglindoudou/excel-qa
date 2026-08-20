"""Task 7: judge 归因/判定/报告 单元测试（按实际 eval_results.json schema 构造样例）。"""
import json

from scripts.eval.judge import attribute_failure


def _ask(info_meta=None, artifacts=None, ask_ok=True, ask_error=None) -> dict:
    """按实际 schema 构造 ask 条目。"""
    return {"ask": {"ok": ask_ok, "error": ask_error,
                    "info": {"status": "success",
                             "artifacts": artifacts or {"answer": "回答", "sql": "SELECT 1",
                                                        "columns": [], "rows": []},
                             "meta": info_meta or {}}}}


def test_attribute_ingest_failed():
    # 顶层 ok=False → 入库失败，优先于一切
    q = {"ok": False, "ingest_failed": True, "info": {"error": "boom"},
         "verdict": "wrong"}
    assert attribute_failure(q) == "入库失败"


def test_attribute_retrieval_miss():
    # 真检索失败：SQL 为空（检索 0 候选无法生成 SQL）才归检索失败
    q = {"ask": {"ok": True, "info": {"artifacts": {
             "answer": "未找到相关数据：在已入库的数据集中没有检索到与问题匹配的数据。",
             "sql": "", "rows": []},
             "meta": {"no_data": True}}},
         "verdict": "wrong"}
    assert attribute_failure(q) == "检索失败"


def test_attribute_has_sql_no_data_is_not_retrieval():
    # 有 SQL 的 no_data（执行 0 行）不是检索失败——归空结果闸门
    q = {"ask": {"ok": True, "info": {"artifacts": {
             "answer": "未找到相关数据：在已入库的数据集中没有检索到与问题匹配的数据。",
             "sql": "SELECT 1", "rows": []},
             "meta": {"no_data": True}}},
         "verdict": "wrong"}
    assert attribute_failure(q) == "空结果闸门"


def test_attribute_sql_gen_failed():
    # SQL 生成失败：sql_retried_error 且无结果
    q = {"ask": {"ok": True, "info": {"artifacts": {
             "answer": "未找到相关数据：查询未能执行（查询执行失败: function avg(...) does not exist）",
             "sql": "SELECT ...", "rows": []},
             "meta": {"no_data": True, "sql_retried_error": True,
                      "no_data_reason": "查询执行失败: function avg(character varying) does not exist"}}}}
    assert attribute_failure(q) == "SQL 生成失败"


def test_attribute_no_data_gate():
    # 空结果闸门：no_data 且无检索无命中/SQL 重试标记
    q = {"ask": {"ok": True, "info": {"artifacts": {"sql": "SELECT 1", "rows": []},
                                       "meta": {"no_data": True, "sql_retried_empty": True}}}}
    assert attribute_failure(q) == "空结果闸门"


def test_attribute_wrong_result():
    # 结果错误：judge wrong 且系统有结果
    q = {"ask": {"ok": True, "info": {"artifacts": {"sql": "SELECT 1", "rows": [["x"]]},
                                       "meta": {}}},
         "verdict": "wrong"}
    assert attribute_failure(q) == "结果错误"


def test_attribute_answer_failed():
    # 总结问题：answer_ok=false 且结果本身正确
    q = {"ask": {"ok": True, "info": {"artifacts": {"sql": "SELECT 1", "rows": [["x"]]},
                                       "meta": {"answer_ok": False}}},
         "verdict": "correct"}
    assert attribute_failure(q) == "总结问题"


def test_attribute_timeout():
    # 超时：ask 失败且 error 含 timeout
    q = {"ask": {"ok": False, "error": "TimeoutError: ask task timeout after 300s", "info": {}},
         "verdict": "unclear"}
    assert attribute_failure(q) == "超时"


def test_attribute_correct():
    # 未失败
    q = {"ask": {"ok": True, "info": {"artifacts": {"sql": "SELECT 1", "rows": [["x"]]},
                                       "meta": {}}},
         "verdict": "correct"}
    assert attribute_failure(q) == "未失败"
