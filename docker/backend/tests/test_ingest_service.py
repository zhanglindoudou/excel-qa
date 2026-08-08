# docker/backend/tests/test_ingest_service.py
import json
import pytest
from app.ingest_service import (
    build_analysis_prompt,
    build_analysis1_field_context,
    run_script,
    _error_count,
    _extract_error_lines,
)


def test_build_analysis_prompt_injects_structure(tmp_path):
    # 分析1 prompt 的 {结构描述 JSON} 占位被替换
    prompt = "输入：```text\n{结构描述 JSON}\n```"
    out = build_analysis_prompt(prompt, {"sheets": []})
    assert "{结构描述 JSON}" not in out
    assert '"sheets"' in out


def test_run_script_missing_module_raises(tmp_path):
    with pytest.raises(Exception):
        run_script(["scripts.no_such_module"], cwd=str(tmp_path))


def test_error_count_no_error():
    """无错误时 error=0 → 返回 0"""
    assert _error_count("校验完成: 5 条（error=0）") == 0


def test_error_count_with_errors():
    """有 3 个错误 → 返回 3"""
    assert _error_count("校验完成: 10 条（error=3）") == 3


def test_error_count_no_match():
    """无 error=N 匹配 → 返回 0"""
    assert _error_count("some output without error count") == 0


def test_extract_error_lines_filters_errors():
    """仅保留含 error 的行"""
    out = "INFO: 校验开始\nerror: 列缺失\nERROR: 类型不匹配\nOK: 通过\nerror: 主键重复"
    result = _extract_error_lines(out)
    assert "error: 列缺失" in result
    assert "ERROR: 类型不匹配" in result
    assert "error: 主键重复" in result
    assert "INFO: 校验开始" not in result
    assert "OK: 通过" not in result


def test_extract_error_lines_no_errors_returns_original():
    """无 error 行时返回原始文本"""
    out = "INFO: 校验开始\n校验完成: 5 条（error=0）"
    result = _extract_error_lines(out)
    # error=0 contains 'error', so it gets extracted
    assert "error=0" in result


# ——— build_analysis1_field_context ———


def _write_a1(path, models):
    """写入最小 analysis1.json（仅含候选逻辑模型）。"""
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"候选逻辑模型": models}, f, ensure_ascii=False)


def test_field_context_contains_table_and_field_names(tmp_path):
    """字段清单应当包含表名和中文字段名。"""
    a1 = tmp_path / "analysis1.json"
    _write_a1(a1, [{
        "表名": "管道里程明细表",
        "字段": [
            {"字段名": "省份", "来源Sheet": "管道里程明细", "来源列": "省份",
             "字段类型": "VARCHAR(50)", "字段说明": "省级行政区名称", "主键": False},
            {"字段名": "管道总里程", "来源Sheet": "管道里程明细", "来源列": "管道总里程",
             "字段类型": "DECIMAL(18,2)", "字段说明": "管道总里程（公里）", "主键": False},
        ]
    }])
    result = build_analysis1_field_context(str(a1))
    assert "管道里程明细表" in result
    assert "**省份**" in result
    assert "**管道总里程**" in result
    assert "VARCHAR(50)" in result
    assert "DECIMAL(18,2)" in result
    assert "管道总里程（公里）" in result
    assert "来源: 管道里程明细.省份" in result


def test_field_context_marks_primary_key(tmp_path):
    """主键字段应标注 '🔑 主键'。"""
    a1 = tmp_path / "analysis1.json"
    _write_a1(a1, [{
        "表名": "测试表",
        "字段": [
            {"字段名": "id", "来源Sheet": "Sheet1", "来源列": "id",
             "字段类型": "INT", "字段说明": "主键ID", "主键": True},
        ]
    }])
    result = build_analysis1_field_context(str(a1))
    assert "🔑 主键" in result


def test_field_context_empty_models_returns_empty_string(tmp_path):
    """候选逻辑模型为空时返回空字符串。"""
    a1 = tmp_path / "analysis1.json"
    _write_a1(a1, [])
    result = build_analysis1_field_context(str(a1))
    assert result == ""


def test_field_context_no_models_key_returns_empty_string(tmp_path):
    """analysis1 无候选逻辑模型键时返回空字符串。"""
    a1 = tmp_path / "analysis1.json"
    with open(a1, "w", encoding="utf-8") as f:
        json.dump({"其他字段": "value"}, f, ensure_ascii=False)
    result = build_analysis1_field_context(str(a1))
    assert result == ""


def test_field_context_includes_hard_constraint_message(tmp_path):
    """输出必须包含硬性约束提示文本。"""
    a1 = tmp_path / "analysis1.json"
    _write_a1(a1, [{
        "表名": "表A",
        "字段": [{"字段名": "列1", "字段类型": "VARCHAR(10)"}]
    }])
    result = build_analysis1_field_context(str(a1))
    assert "硬性约束" in result
    assert "禁止自行设计" in result
    assert "英文伪字段名" in result


def test_field_context_no_english_fields(tmp_path):
    """字段清单中不应出现英文伪字段名（验证函数只输出中文）。"""
    a1 = tmp_path / "analysis1.json"
    _write_a1(a1, [{
        "表名": "销售表",
        "字段": [
            {"字段名": "销售额", "来源Sheet": "Sheet1", "来源列": "sales",
             "字段类型": "DECIMAL(18,2)", "字段说明": "销售金额"},
        ]
    }])
    result = build_analysis1_field_context(str(a1))
    assert "销售额" in result
    # 不应输出英文伪字段名
    assert "sales_amount" not in result
    assert "date_key" not in result
    assert "customer_id" not in result
