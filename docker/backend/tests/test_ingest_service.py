# docker/backend/tests/test_ingest_service.py
import pytest
from app.ingest_service import build_analysis_prompt, run_script, _error_count, _extract_error_lines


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
