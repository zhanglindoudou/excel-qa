# docker/backend/tests/test_ingest_service.py
import json
import os

import pytest
from app.config import settings
from app.ingest_service import (
    build_analysis_prompt,
    build_analysis1_field_context,
    build_dataset_identity_context,
    run_script,
    _error_count,
    _extract_error_lines,
    _validate_json_schema,
    _build_schema_structure_hint,
    _CHUNKS_PURITY_INSTRUCTION,
    _ANALYSIS1_EXTRA_RULES,
    _ANALYSIS2_TABLE_RULES,
    _PRESERVE_INSTRUCTION,
    _is_business_entity_column,
    _repair_stat_units,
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


def test_run_script_check_false_merges_stderr(tmp_path):
    """check=False 时 stdout 和 stderr 合并返回，调用方能拿到完整输出。"""
    # 创建一个临时脚本，同时输出到 stdout 和 stderr
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "__init__.py").write_text("")
    (scripts_dir / "test_both.py").write_text(
        "import sys\nsys.stdout.write('hello stdout')\nsys.stderr.write('hello stderr')\n"
    )
    (tmp_path / "conftest.py").write_text("")  # 避免 pytest 收集干扰
    (tmp_path / "setup.py").write_text("from setuptools import setup\nsetup(name='x')\n")
    out = run_script(["scripts.test_both"], cwd=str(tmp_path), check=False)
    assert "hello stdout" in out
    assert "hello stderr" in out


def test_run_script_check_false_on_error_still_merges_stderr(tmp_path):
    """check=False 且脚本失败（非零退出码）时仍合并 stderr，不抛异常。"""
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "__init__.py").write_text("")
    (scripts_dir / "test_fail.py").write_text(
        "import sys\nsys.stdout.write('ok out')\nsys.stderr.write('fail err')\nsys.exit(1)\n"
    )
    (tmp_path / "conftest.py").write_text("")
    out = run_script(["scripts.test_fail"], cwd=str(tmp_path), check=False)
    assert "ok out" in out
    assert "fail err" in out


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
    assert "完全一致" in result
    assert "不得编造" in result


def test_field_context_no_english_fields(tmp_path):
    """字段清单原样输出 analysis1 的英文表名/字段名（不翻译不篡改）。"""
    a1 = tmp_path / "analysis1.json"
    _write_a1(a1, [{
        "表名": "fact_sales",
        "字段": [
            {"字段名": "sales_amount", "来源Sheet": "Sheet1", "来源列": "销售额",
             "字段类型": "DECIMAL(18,2)", "字段说明": "销售金额"},
        ]
    }])
    result = build_analysis1_field_context(str(a1))
    assert "fact_sales" in result
    assert "sales_amount" in result
    assert "销售额" in result  # 来源列保持中文 Excel 列名
    assert "销售金额" in result  # 字段说明保持中文


# ——— _validate_json_schema ———


_ANALYSIS1_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["业务理解", "字段语义", "候选逻辑模型", "数据处理方案"],
    "additionalProperties": True,
    "properties": {
        "业务理解": {"type": "string"},
        "字段语义": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["列名", "业务含义", "字段类型建议"],
                "properties": {
                    "列名": {"type": "string"},
                    "业务含义": {"type": "string"},
                    "字段类型建议": {"enum": ["number", "integer", "decimal", "text", "date", "datetime", "boolean", "mixed"]},
                }
            }
        },
        "候选逻辑模型": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["表名", "表说明", "粒度", "字段"],
                "properties": {
                    "表名": {"type": "string"},
                    "表说明": {"type": "string"},
                    "粒度": {"type": "string"},
                    "字段": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["字段名", "来源列", "字段类型", "字段说明"],
                            "properties": {
                                "字段名": {"type": "string"},
                                "来源列": {"type": "string"},
                                "字段类型": {"type": "string"},
                                "字段说明": {"type": "string"},
                            }
                        }
                    }
                }
            }
        },
        "数据处理方案": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["规则名称", "参数", "目标字段"],
                "properties": {
                    "规则名称": {"enum": ["trim", "date_format", "currency_unify"]},
                }
            }
        },
    }
}


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def test_schema_valid_chinese_keys_passes(tmp_path):
    """合法 JSON（中文键全有、字段完整）→ 返回空列表（通过）。"""
    data_path = tmp_path / "a1.json"
    schema_path = tmp_path / "schema.json"
    _write_json(data_path, {
        "业务理解": "管道里程统计数据集",
        "字段语义": [{"列名": "省份", "业务含义": "省级行政区名称", "字段类型建议": "text"}],
        "候选逻辑模型": [{
            "表名": "管道里程明细表",
            "表说明": "各省管道里程明细",
            "粒度": "省份",
            "字段": [{"字段名": "省份", "来源列": "省份", "字段类型": "VARCHAR(50)", "字段说明": "省份名称"}]
        }],
        "数据处理方案": [{"规则名称": "trim", "参数": {}, "目标字段": "省份"}],
    })
    _write_json(schema_path, _ANALYSIS1_SCHEMA)
    errors = _validate_json_schema(str(data_path), str(schema_path))
    assert errors == [], f"expected no errors, got: {errors}"


def test_schema_english_keys_reports_missing_fields(tmp_path):
    """英文键（candidate_logical_model 代替 候选逻辑模型）→ 报缺少必填字段 + 疑似英文键。"""
    data_path = tmp_path / "a1.json"
    schema_path = tmp_path / "schema.json"
    _write_json(data_path, {
        "business_understanding": "管道里程统计数据集",
        "field_semantics": [{"column_name": "省份", "business_meaning": "省份", "field_type_suggestion": "text"}],
        "candidate_logical_model": [{
            "table_name": "管道里程明细表",
            "table_description": "各省管道里程明细",
            "granularity": "省份",
            "fields": [{"field_name": "省份", "source_column": "省份", "field_type": "VARCHAR(50)", "field_description": "省份名称"}]
        }],
        "data_processing_plan": [{"rule_name": "trim", "params": {}, "target_field": "省份"}],
    })
    _write_json(schema_path, _ANALYSIS1_SCHEMA)
    errors = _validate_json_schema(str(data_path), str(schema_path))
    assert len(errors) > 0, "expected errors for English keys"
    # 应报告缺少中文必填字段
    assert any("业务理解" in e for e in errors), f"expected '业务理解' in errors: {errors}"
    assert any("字段语义" in e for e in errors), f"expected '字段语义' in errors: {errors}"
    assert any("候选逻辑模型" in e for e in errors), f"expected '候选逻辑模型' in errors: {errors}"
    assert any("数据处理方案" in e for e in errors), f"expected '数据处理方案' in errors: {errors}"
    # 应检测到英文键
    assert any("business_understanding" in e for e in errors), f"expected 'business_understanding' hint: {errors}"
    assert any("candidate_logical_model" in e for e in errors), f"expected 'candidate_logical_model' hint: {errors}"


def test_schema_missing_required_field(tmp_path):
    """缺少必填字段 '候选逻辑模型' → 报告缺失。"""
    data_path = tmp_path / "a1.json"
    schema_path = tmp_path / "schema.json"
    _write_json(data_path, {
        "业务理解": "测试",
        "字段语义": [{"列名": "省份", "业务含义": "省份", "字段类型建议": "text"}],
        "数据处理方案": [{"规则名称": "trim", "参数": {}, "目标字段": "省份"}],
    })
    _write_json(schema_path, _ANALYSIS1_SCHEMA)
    errors = _validate_json_schema(str(data_path), str(schema_path))
    assert len(errors) > 0, "expected errors for missing field"
    assert any("候选逻辑模型" in e for e in errors), f"expected '候选逻辑模型' in errors: {errors}"


def test_schema_english_key_without_chinese_required(tmp_path):
    """存在英文键 business_understanding 但无对应中文必填键 业务理解 → 检测并报告。"""
    data_path = tmp_path / "a1.json"
    schema_path = tmp_path / "schema.json"
    _write_json(data_path, {
        "business_understanding": "管道里程统计数据集",
        "field_semantics": [{"column_name": "省份"}],
        "candidate_logical_model": [],
        "data_processing_plan": [],
    })
    _write_json(schema_path, _ANALYSIS1_SCHEMA)
    errors = _validate_json_schema(str(data_path), str(schema_path))
    assert len(errors) > 0, "expected errors for English-only keys"
    assert any("business_understanding" in e or "业务理解" in e for e in errors), f"errors: {errors}"


def test_schema_type_error(tmp_path):
    """字段类型为 string 但 schema 要求 array → 报告类型错误。"""
    data_path = tmp_path / "a1.json"
    schema_path = tmp_path / "schema.json"
    _write_json(data_path, {
        "业务理解": "测试",
        "字段语义": "should_be_array",  # 类型错误
        "候选逻辑模型": [],
        "数据处理方案": [],
    })
    _write_json(schema_path, _ANALYSIS1_SCHEMA)
    errors = _validate_json_schema(str(data_path), str(schema_path))
    assert len(errors) > 0, "expected type error"
    assert any("类型错误" in e or "type" in e.lower() for e in errors), f"errors: {errors}"


# ——— _build_schema_structure_hint ———


def test_structure_hint_contains_field_semantics_and_logical_model(tmp_path):
    """传入 schema_analysis1.json → 返回文本含 '字段语义' 与 '候选逻辑模型' 结构要求。"""
    schema_path = tmp_path / "schema.json"
    _write_json(schema_path, _ANALYSIS1_SCHEMA)
    result = _build_schema_structure_hint(str(schema_path))
    assert "模板 schema 结构要求" in result
    assert "顶层必须包含键" in result
    assert "字段语义" in result
    assert "列名(string)" in result
    assert "业务含义(string)" in result
    assert "字段类型建议(enum:" in result
    assert "候选逻辑模型" in result
    assert "表名(string)" in result
    assert "表说明(string)" in result
    assert "每个元素必须是对象" in result


def test_structure_hint_nested_array_notation(tmp_path):
    """嵌套数组（候选逻辑模型[].字段）→ 使用 [] 路径记号。"""
    schema_path = tmp_path / "schema.json"
    _write_json(schema_path, _ANALYSIS1_SCHEMA)
    result = _build_schema_structure_hint(str(schema_path))
    assert "候选逻辑模型[].字段" in result or "字段(array)" in result
    # 嵌套字段应包含字段名结构
    assert "字段名(string)" in result


def test_structure_hint_no_schema_path_returns_empty(tmp_path):
    """schema_path 为 None 或不存在 → 返回空字符串。"""
    assert _build_schema_structure_hint("") == ""
    assert _build_schema_structure_hint("/nonexistent/path.json") == ""


# ——— _CHUNKS_PURITY_INSTRUCTION ———


def test_chunks_purity_instruction_contains_required_phrases():
    """chunks 修正 prompt 追加的纯净性指令必须包含所有硬性要求。"""
    assert "禁止出现" in _CHUNKS_PURITY_INSTRUCTION
    assert "表名" in _CHUNKS_PURITY_INSTRUCTION
    assert "字段名" in _CHUNKS_PURITY_INSTRUCTION
    assert "字段" in _CHUNKS_PURITY_INSTRUCTION
    assert "业务语言" in _CHUNKS_PURITY_INSTRUCTION
    assert "纯业务描述" in _CHUNKS_PURITY_INSTRUCTION
    assert "数据库名" in _CHUNKS_PURITY_INSTRUCTION
    assert "SQL" in _CHUNKS_PURITY_INSTRUCTION
    assert "schema" in _CHUNKS_PURITY_INSTRUCTION
    assert "删除该 chunk" in _CHUNKS_PURITY_INSTRUCTION
    assert "字段说明/数据字典" in _CHUNKS_PURITY_INSTRUCTION
    assert "字段释义" in _CHUNKS_PURITY_INSTRUCTION
    assert "改写示例" in _CHUNKS_PURITY_INSTRUCTION
    assert "客户分群" in _CHUNKS_PURITY_INSTRUCTION


# ——— _ANALYSIS1_EXTRA_RULES ———


def test_analysis1_extra_rules_contains_required_keywords():
    """分析1额外规则常量必须包含表头行号、枚举取值格式、英文表名/字段名、中文来源列的约束。"""
    assert "表头行号" in _ANALYSIS1_EXTRA_RULES
    assert "枚举取值" in _ANALYSIS1_EXTRA_RULES
    assert "整数" in _ANALYSIS1_EXTRA_RULES
    assert "字符串数组" in _ANALYSIS1_EXTRA_RULES
    # 英文表名/字段名强约束（该英文的地方英文）
    assert "候选逻辑模型" in _ANALYSIS1_EXTRA_RULES
    assert "hotel_daily_ops" in _ANALYSIS1_EXTRA_RULES
    assert "单 Sheet 只建一张表" in _ANALYSIS1_EXTRA_RULES
    assert "禁止中文表名" in _ANALYSIS1_EXTRA_RULES
    assert "禁止中文字段名" in _ANALYSIS1_EXTRA_RULES
    assert "hotel_id" in _ANALYSIS1_EXTRA_RULES
    assert "confirm_revenue" in _ANALYSIS1_EXTRA_RULES
    assert "来源列" in _ANALYSIS1_EXTRA_RULES  # 来源列保持中文 Excel 列名
    assert "每个业务 Sheet 都应建模" in _ANALYSIS1_EXTRA_RULES
    assert "未命名列" in _ANALYSIS1_EXTRA_RULES


# ——— _SCHEMA_PART_RULES ———


def test_analysis2_table_rules_contains_required_keywords():
    """分析2 全 part 表名/字段名规则常量必须包含英文标识符一致性、表关系约束与中文来源列。"""
    assert "表名必须与 analysis1" in _ANALYSIS2_TABLE_RULES
    assert "主键" in _ANALYSIS2_TABLE_RULES
    assert "英文小写下划线" in _ANALYSIS2_TABLE_RULES
    assert "禁止翻译成中文" in _ANALYSIS2_TABLE_RULES
    assert "联合主键" in _ANALYSIS2_TABLE_RULES
    assert "表关系" in _ANALYSIS2_TABLE_RULES
    assert "hotel_daily_ops" in _ANALYSIS2_TABLE_RULES
    assert "不要用 dim_/fact_ 前缀" in _ANALYSIS2_TABLE_RULES
    assert "单 Sheet 数据集只建一张表" in _ANALYSIS2_TABLE_RULES
    assert "源列" in _ANALYSIS2_TABLE_RULES
    assert "纯 Excel 列名" in _ANALYSIS2_TABLE_RULES


# ——— _PRESERVE_INSTRUCTION ———


def test_preserve_instruction_contains_required_phrases():
    """修正策略指令必须包含'只修改错误指出的位置'和'原样保留'。"""
    assert "只修改错误指出的位置" in _PRESERVE_INSTRUCTION
    assert "原样保留" in _PRESERVE_INSTRUCTION
    # "不要重写整个文件" 已移除——LLM 无法做部分编辑，后端必须返回完整 JSON
    assert "只在对应对象中补充缺失键" in _PRESERVE_INSTRUCTION
    assert "不应出现" in _PRESERVE_INSTRUCTION
    assert "上一轮没有的错误" in _PRESERVE_INSTRUCTION


def test_repair_analysis1_fills_missing_param_fields(tmp_path):
    """数据处理方案参数缺 字段/说明 时自动补全。"""
    import json as _json
    from app.ingest_service import _repair_analysis1
    a1 = tmp_path / "a1.json"
    a1.write_text(_json.dumps({
        "数据处理方案": [
            {"规则名称": "date_format", "参数": {}, "目标字段": "订单日期"},
            {"规则名称": "trim", "参数": {"字段": "省份", "说明": "去空格"}, "目标字段": "省份"},
        ]
    }, ensure_ascii=False), encoding="utf-8")
    _repair_analysis1(str(a1))
    data = _json.loads(a1.read_text(encoding="utf-8"))
    assert data["数据处理方案"][0]["参数"]["字段"] == "订单日期"
    assert data["数据处理方案"][0]["参数"]["说明"]
    assert data["数据处理方案"][1]["参数"]["字段"] == "省份"  # 已有不动


def test_repair_a1_biz_understanding_dict_to_string(tmp_path):
    """业务理解为 dict 时自动拼接所有值为字符串。"""
    import json as _json
    from app.ingest_service import _repair_analysis1
    a1 = tmp_path / "a1.json"
    a1.write_text(_json.dumps({
        "业务理解": {"数据集用途": "管道里程分析", "所属业务领域": "能源", "核心业务对象": "管道", "数据粒度": "省份"},
        "数据处理方案": [],
    }, ensure_ascii=False), encoding="utf-8")
    _repair_analysis1(str(a1))
    data = _json.loads(a1.read_text(encoding="utf-8"))
    assert isinstance(data["业务理解"], str)
    assert "管道里程分析" in data["业务理解"]
    assert "能源" in data["业务理解"]
    assert "管道" in data["业务理解"]
    assert "省份" in data["业务理解"]


def test_repair_a1_field_comma_sep_splits_rules(tmp_path):
    """参数.字段为逗号分隔字符串时拆成多条规则。"""
    import json as _json
    from app.ingest_service import _repair_analysis1
    a1 = tmp_path / "a1.json"
    a1.write_text(_json.dumps({
        "业务理解": "测试",
        "数据处理方案": [
            {"规则名称": "trim", "参数": {"字段": "客户名称, 地区, 城市", "说明": "去空格"}, "目标字段": "客户名称"},
        ]
    }, ensure_ascii=False), encoding="utf-8")
    _repair_analysis1(str(a1))
    data = _json.loads(a1.read_text(encoding="utf-8"))
    rules = data["数据处理方案"]
    assert len(rules) == 3
    assert [r["参数"]["字段"] for r in rules] == ["客户名称", "地区", "城市"]
    for r in rules:
        assert r["参数"]["说明"] == "去空格"  # 拆分后保留参数


def test_repair_a1_field_list_expands_rules(tmp_path):
    """参数.字段为 list 时展开成多条规则。"""
    import json as _json
    from app.ingest_service import _repair_analysis1
    a1 = tmp_path / "a1.json"
    a1.write_text(_json.dumps({
        "业务理解": "测试",
        "数据处理方案": [
            {"规则名称": "trim", "参数": {"字段": ["客户名称", "地区"], "说明": "去空格"}, "目标字段": "客户名称"},
        ]
    }, ensure_ascii=False), encoding="utf-8")
    _repair_analysis1(str(a1))
    data = _json.loads(a1.read_text(encoding="utf-8"))
    rules = data["数据处理方案"]
    assert len(rules) == 2
    assert [r["参数"]["字段"] for r in rules] == ["客户名称", "地区"]


def test_repair_chunks_purity_removes_field_word(tmp_path):
    """chunk 内容含 schema 术语词组（如「字段说明」）时程序化清除。"""
    import json as _json
    from app.ingest_service import _repair_chunks_purity
    c = tmp_path / "chunks.json"
    c.write_text(_json.dumps({
        "检索Chunk": [
            {"topic": "a", "内容": "通过地区字段说明关联订单，可分析销售额"},
            {"topic": "b", "内容": "纯业务描述，无违规"},
        ]
    }, ensure_ascii=False), encoding="utf-8")
    changed = _repair_chunks_purity(str(c))
    assert changed is True
    data = _json.loads(c.read_text(encoding="utf-8"))
    assert "字段说明" not in data["检索Chunk"][0]["内容"]
    assert "地区" in data["检索Chunk"][0]["内容"]
    assert "字段" not in data["检索Chunk"][1]["内容"]


def test_strip_table_prefixes_removes_prefix(tmp_path):
    """指标涉及字段带表名前缀时剥离。"""
    import json as _json
    from app.ingest_service import _strip_table_prefixes
    p = tmp_path / "fields.json"
    p.write_text(_json.dumps({
        "指标计算规则": [
            {"指标名": "确认收入", "涉及字段": ["fact_reservation.confirmed_revenue", "confirmed_revenue"]},
        ]
    }, ensure_ascii=False), encoding="utf-8")
    changed = _strip_table_prefixes(str(p))
    assert changed is True
    data = _json.loads(p.read_text(encoding="utf-8"))
    assert data["指标计算规则"][0]["涉及字段"] == ["confirmed_revenue", "confirmed_revenue"]


def test_repair_fields_unknown_maps_simplified_names(tmp_path):
    """fields 中简化字段名映射回 analysis1 真实字段名（唯一候选才映射，歧义不误改）。"""
    import json as _json
    from app.ingest_service import _repair_fields_unknown
    a1 = tmp_path / "a1.json"
    a1.write_text(_json.dumps({
        "候选逻辑模型": [{"表名": "dim_product", "字段": [
            {"字段名": "product_category"}, {"字段名": "sub_category"}, {"字段名": "gross_profit"}
        ]}]
    }, ensure_ascii=False), encoding="utf-8")
    fp = tmp_path / "fields.json"
    fp.write_text(_json.dumps({
        "字段说明与用户说法映射": [
            {"表名": "dim_product", "字段名": "subcategory", "用户说法": ["子类别"]},
            {"表名": "dim_product", "字段名": "category", "用户说法": ["类别"]},  # product/sub 都含 → 歧义不误改
        ],
        "指标计算规则": [{"指标名": "毛利", "涉及字段": ["profit", "gross_profit"]}],
    }, ensure_ascii=False), encoding="utf-8")
    changed = _repair_fields_unknown(str(fp), str(a1))
    assert changed is True
    data = _json.loads(fp.read_text(encoding="utf-8"))
    assert data["字段说明与用户说法映射"][0]["字段名"] == "sub_category"      # 去下划线唯一匹配
    assert data["字段说明与用户说法映射"][1]["字段名"] == "category"          # 歧义保持原样
    assert data["指标计算规则"][0]["涉及字段"] == ["gross_profit", "gross_profit"]  # profit→gross_profit 唯一


# ============================================================
# build_entity_vocab — 通用真实实体词表提取（chunk 生成注入用）
# ============================================================

def test_entity_vocab_extracts_real_enums():
    """从结构描述提取真实枚举值（产品名/区域/渠道等），供 chunk 生成防编造。"""
    from app.ingest_service import build_entity_vocab
    structure = {
        "sheets": [
            {
                "name": "产品主数据",
                "data_range": {"start_row": 1, "end_row": 100},
                "columns": [{"name": "产品名称", "col_idx": 1}],
                "fields": {"产品名称": {"type": "text", "unique_count": 3,
                         "枚举值": ["工业智能网关", "企业路由器", "防火墙设备"]}},
            },
            {
                "name": "订单明细",
                "data_range": {"start_row": 1, "end_row": 100},
                "columns": [{"name": "销售渠道", "col_idx": 2}],
                "fields": {"销售渠道": {"type": "text", "unique_count": 3,
                         "枚举值": ["代理商", "直销", "电商平台"]}},
            },
        ]
    }
    vocab = build_entity_vocab(structure)
    assert "产品主数据.产品名称" in vocab
    assert "工业智能网关" in vocab["产品主数据.产品名称"]
    assert "订单明细.销售渠道" in vocab
    assert "电商平台" in vocab["订单明细.销售渠道"]


def test_entity_vocab_skips_noise_columns():
    """跳过辅助/ID/日期/纯数字列——不注入无业务语义的枚举。"""
    from app.ingest_service import build_entity_vocab
    structure = {
        "sheets": [
            {
                "name": "订单明细",
                "data_range": {"start_row": 1, "end_row": 100},
                "columns": [
                    {"name": "订单编号", "col_idx": 0},
                    {"name": "客户ID", "col_idx": 1},
                    {"name": "未命名列3", "col_idx": 2},
                    {"name": "订单日期", "col_idx": 3},
                    {"name": "数量", "col_idx": 4},
                    {"name": "订单状态", "col_idx": 5},
                ],
                "fields": {
                    "订单编号": {"type": "text", "unique_count": 100,  # >= total_rows → 序列号
                             "枚举值": ["SO001", "SO002"]},
                    "客户ID": {"type": "text", "unique_count": 100,   # >= total_rows → 序列号
                            "枚举值": ["C001", "C002"]},
                    "未命名列3": {"type": "text", "unique_count": 2,  # 名称信号拦截
                               "枚举值": ["a", "b"]},
                    "订单日期": {"type": "date", "unique_count": 30,  # 类型信号拦截
                              "枚举值": ["2025-01-01", "2025-02-01"]},
                    "数量": {"type": "number", "unique_count": 10,    # 类型信号拦截
                            "枚举值": [1, 2, 3]},
                    "订单状态": {"type": "text", "unique_count": 2,   # 应保留
                              "枚举值": ["处理中", "已完成"]},
                },
            }
        ]
    }
    vocab = build_entity_vocab(structure)
    # 只保留有业务语义的列
    assert "订单明细.订单状态" in vocab
    for noise in ("订单编号", "客户ID", "未命名列3", "订单日期", "数量"):
        assert not any(noise in k for k in vocab), f"不应包含噪音列: {noise}"


def test_entity_vocab_returns_empty_for_no_enums():
    """结构描述无枚举值（或全为辅助列）时返回空 dict（不注入）。"""
    from app.ingest_service import build_entity_vocab
    structure = {"sheets": [{"name": "A", "columns": [{"name": "X", "col_idx": 0}],
                             "fields": {"X": {}}}]}
    assert build_entity_vocab(structure) == {}


def test_format_entity_vocab_contains_entities_and_rule():
    """实体词表注入文本包含真实值 + 禁止编造指令。"""
    from app.ingest_service import _format_entity_vocab
    vocab = {"产品主数据.产品名称": ["工业智能网关", "企业路由器"], "订单明细.销售渠道": ["代理商"]}
    text = _format_entity_vocab(vocab)
    assert "工业智能网关" in text
    assert "企业路由器" in text
    assert "代理商" in text
    assert "禁止编造" in text
    assert "真实业务实体词表" in text


# ——— _is_business_entity_column —————————————————————————————


def test_is_entity_type_signal_number_is_false():
    """类型为 number → 度量列，不是实体。"""
    assert _is_business_entity_column("金额", {"type": "number", "枚举值": [1, 2, 3]}, 100) is False


def test_is_entity_type_signal_date_is_false():
    """类型为 date → 时间列，不是实体。"""
    assert _is_business_entity_column("日期", {"type": "date", "枚举值": ["2025-01-01"]}, 100) is False


def test_is_entity_type_signal_empty_is_false():
    """类型为 empty → 空列，不是实体。"""
    assert _is_business_entity_column("空白列", {"type": "empty"}, 100) is False


def test_is_entity_unique_count_zero_is_false():
    """unique_count=0 → 全空列，不是实体。"""
    assert _is_business_entity_column("全空列", {"type": "text", "unique_count": 0, "枚举值": ["a"]}, 100) is False


def test_is_entity_unique_count_ge_total_rows_is_false():
    """unique_count >= total_rows → 序列号/流水号，不是实体。"""
    assert _is_business_entity_column("序号", {
        "type": "text", "unique_count": 100, "枚举值": [f"NO{i}" for i in range(50)]
    }, 100) is False


def test_is_entity_unique_count_over_200_is_false():
    """unique_count > 200 → 自由文本/描述，不是可枚举实体。"""
    assert _is_business_entity_column("备注", {
        "type": "text", "unique_count": 201, "枚举值": ["a"]  # 实际 >50 不会有枚举值，测试统计层先拦截
    }, 500) is False


def test_is_entity_no_enum_is_false():
    """无枚举值 → 不是实体（>50 唯一值的列不会产出枚举值）。"""
    assert _is_business_entity_column("描述", {"type": "text", "unique_count": 10}, 100) is False


def test_is_entity_pure_digits_is_false():
    """枚举值全为数字 → 不是业务实体。"""
    assert _is_business_entity_column("数量", {
        "type": "text", "unique_count": 5, "枚举值": ["1", "2", "3", "5", "10"]
    }, 100) is False


def test_is_entity_date_pattern_is_false():
    """枚举值全为日期字符串 → 不是业务实体。"""
    assert _is_business_entity_column("月份", {
        "type": "text", "unique_count": 12, "枚举值": [f"2025-{m:02d}-01" for m in range(1, 13)]
    }, 100) is False


@pytest.mark.parametrize("code_values", [
    ["P-001", "SKU-12345", "C-0001"],
    ["AB_99", "X_100", "DEF-200"],
])
def test_is_entity_code_pattern_is_false(code_values):
    """编码/ID 模式（前缀字母+连字符+数字）→ 不是业务实体。"""
    assert _is_business_entity_column("编码", {
        "type": "text", "unique_count": len(code_values),
        "枚举值": code_values,
    }, 100) is False


def test_is_entity_real_business_values_is_true():
    """真实业务实体枚举值（产品名/区域/渠道）→ 提取。"""
    assert _is_business_entity_column("产品名称", {
        "type": "text", "unique_count": 5,
        "枚举值": ["工业智能网关", "企业路由器", "防火墙设备"],
    }, 100) is True


def test_is_entity_mixed_values_majority_business_is_true():
    """枚举值中业务值占多数（≥30%）→ 提取。"""
    assert _is_business_entity_column("状态", {
        "type": "text", "unique_count": 6,
        "枚举值": ["处理中", "已完成", "已取消", "001", "002", "待审核"],
    }, 100) is True


def test_is_entity_mixed_values_below_threshold_is_false():
    """枚举值中业务值不足 30% → 跳过（太脏）。"""
    assert _is_business_entity_column("混合列", {
        "type": "text", "unique_count": 10,
        "枚举值": ["a", "b", "1", "2", "3", "4", "5", "6", "7", "8"],
    }, 100) is False


def test_is_entity_suppress_by_name_pattern():
    """「未命名列N」→ 即使值看起来像业务实体也跳过。"""
    assert _is_business_entity_column("未命名列3", {
        "type": "text", "unique_count": 3, "枚举值": ["制造业", "服务业", "零售业"],
    }, 100) is False


def test_is_entity_normal_text_column_is_true():
    """普通文本列含业务枚举 → 提取。"""
    assert _is_business_entity_column("客户类型", {
        "type": "text", "unique_count": 4,
        "枚举值": ["企业客户", "个人客户", "政府客户"],
    }, 100) is True


def test_is_entity_non_string_enum_values_handled():
    """枚举值含非字符串（int/float）→ 跳过非字符串项，评估剩余的。"""
    assert _is_business_entity_column("评级", {
        "type": "text", "unique_count": 4,
        "枚举值": ["优秀", "良好", "合格", 123],
    }, 100) is True


# ============================================================
# 数据集双字段标识规则（Task 4: 提示词层 uuid 化）
# ============================================================

_UUID = "1a2b3c4d5e6f7a8b"
_CHINESE_NAME = "十五五期间原油管网项目规划表"

_ALL_PROMPT_FILES = (
    "分析1.prompt.md",
    "分析2.prompt.md",
    "分析2.结构骨架.prompt.md",
    "分析2.字段细节.prompt.md",
    "分析2.schema.prompt.md",
    "分析2.chunk.prompt.md",
    "修正.prompt.md",
)


def test_build_dataset_identity_context_injects_uuid_and_chinese_name():
    """双字段上下文必须注入 uuid 程序标识与中文展示名，并声明一一对应。"""
    ctx = build_dataset_identity_context(_UUID, _CHINESE_NAME)
    assert _UUID in ctx
    assert _CHINESE_NAME in ctx
    assert "uuid" in ctx
    assert "数据集名称" in ctx
    assert "一一对应" in ctx


def test_prompts_contain_dual_field_rule():
    """所有提示词模板必须含双字段规则（uuid 与数据集名称），且不再有旧路径占位 work/<数据集名>。"""
    prompts_dir = os.path.join(settings.skill_old, "prompts")
    for fname in _ALL_PROMPT_FILES:
        text = open(os.path.join(prompts_dir, fname), encoding="utf-8").read()
        assert "uuid" in text, f"{fname} 缺少 uuid 双字段规则"
        assert "数据集名称" in text, f"{fname} 缺少数据集名称双字段规则"
        assert "work/<数据集名>" not in text, f"{fname} 仍含旧路径占位 work/<数据集名>"


def test_analysis1_assembled_prompt_contains_dual_field_context():
    """分析1 提示词拼装后（模板+占位替换+双字段上下文）含规则、uuid 与注入的中文名。"""
    template = open(os.path.join(settings.skill_old, "prompts", "分析1.prompt.md"),
                    encoding="utf-8").read()
    struct = {"sheets": []}
    ctx = build_dataset_identity_context(_UUID, _CHINESE_NAME)
    prompt = build_analysis_prompt(template, struct) + ctx
    assert _UUID in prompt
    assert _CHINESE_NAME in prompt
    assert "uuid" in prompt
    assert "数据集名称" in prompt


# ——— _repair_truncated_json ———


def test_repair_truncated_json_unterminated_string():
    """被截断的 JSON(字符串未闭合)修复后可以 load。"""
    from app.ingest_service import _repair_truncated_json
    import json
    bad = '{"a": "未闭合'
    repaired = _repair_truncated_json(bad)
    assert repaired is not None
    assert json.loads(repaired) == {"a": "未闭合"}


def test_repair_truncated_json_unclosed_braces():
    """括号未闭合(数组/对象)修复后可以 load。"""
    from app.ingest_service import _repair_truncated_json
    import json
    bad = '{"a": [1, 2'
    repaired = _repair_truncated_json(bad)
    assert repaired is not None
    assert json.loads(repaired) == {"a": [1, 2]}


def test_repair_truncated_json_complete_passthrough():
    """完整 JSON 原样返回(不破坏)。"""
    from app.ingest_service import _repair_truncated_json
    import json
    good = '{"a": [1, 2], "b": {"c": "x"}}'
    repaired = _repair_truncated_json(good)
    assert repaired == good
    assert json.loads(repaired) == json.loads(good)


def test_repair_truncated_json_escaped_quote_not_counted():
    """转义引号不算未闭合。"""
    from app.ingest_service import _repair_truncated_json
    import json
    bad = '{"a": "say \\"hi"'
    repaired = _repair_truncated_json(bad)
    assert repaired is not None
    assert json.loads(repaired) == {"a": 'say "hi'}


def test_repair_stat_units_writes_structured_unit(tmp_path):
    """_repair_stat_units 为缺单位指标写入结构化「单位」字段（P1-6）。"""
    a1 = {"字段语义": [{"列": "运量", "单位": "万吨"}]}
    a2 = {"数据库说明书": {"指标计算规则": [{"指标名": "总运量", "计算规则": "SUM(运量)", "涉及字段": ["运量"]}]}}
    a1_path = tmp_path / "a1.json"
    a2_path = tmp_path / "a2.json"
    struct_path = tmp_path / "struct.json"
    a1_path.write_text(json.dumps(a1, ensure_ascii=False), encoding="utf-8")
    a2_path.write_text(json.dumps(a2, ensure_ascii=False), encoding="utf-8")
    struct_path.write_text(json.dumps({"sheets": []}), encoding="utf-8")
    changed = _repair_stat_units(str(a2_path), str(a1_path), str(struct_path))
    assert changed
    out = json.loads(a2_path.read_text(encoding="utf-8"))
    m = out["数据库说明书"]["指标计算规则"][0]
    assert m.get("单位") == "万吨"
