# docker/backend/tests/test_ingest_service.py
import pytest
from app.ingest_service import build_analysis_prompt, run_script


def test_build_analysis_prompt_injects_structure(tmp_path):
    # 分析1 prompt 的 {结构描述 JSON} 占位被替换
    prompt = "输入：```text\n{结构描述 JSON}\n```"
    out = build_analysis_prompt(prompt, {"sheets": []})
    assert "{结构描述 JSON}" not in out
    assert '"sheets"' in out


def test_run_script_missing_module_raises(tmp_path):
    with pytest.raises(Exception):
        run_script(["scripts.no_such_module"], cwd=str(tmp_path))
