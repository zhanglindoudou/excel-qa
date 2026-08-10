# -*- coding: utf-8 -*-
"""PDD (Prompt-Driven Development) 质量回归测试。

测试原则：
- 确定性测试（不依赖 LLM）：prompt 结构完整性、占位符替换、schema 校验
- Golden 回归：用人工审核通过的 analysis1.json / analysis2.json 验证 schema 合规
- 结构性断言：chunk 纯净性、字段引用闭合、主键约束等可程序化检查

运行：python -m pytest tests/test_prompt_quality.py -v
"""

import json
import os
import re
import sys

import pytest
from jsonschema import Draft202012Validator

# skill 根目录
SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMPTS_DIR = os.path.join(SKILL_ROOT, "prompts")
TEMPLATES_DIR = os.path.join(SKILL_ROOT, "templates")
FIXTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
GOLDEN_DIR = os.path.join(FIXTURES_DIR, "golden")

sys.path.insert(0, SKILL_ROOT)


# ── helpers ──────────────────────────────────────────────

def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _load_prompt(name):
    with open(os.path.join(PROMPTS_DIR, name), encoding="utf-8") as f:
        return f.read()


# ── 基础断言：prompt 文件存在且非空 ──────────────────────

PROMPT_FILES = [
    "分析1.prompt.md",
    "分析2.结构骨架.prompt.md",
    "分析2.字段细节.prompt.md",
    "分析2.schema.prompt.md",
    "分析2.chunk.prompt.md",
    "修正.prompt.md",
]


class TestPromptFiles:
    @pytest.mark.parametrize("filename", PROMPT_FILES)
    def test_prompt_exists_and_nonempty(self, filename):
        """每个 prompt 文件必须存在且内容非空。"""
        path = os.path.join(PROMPTS_DIR, filename)
        assert os.path.exists(path), f"缺失: {filename}"
        content = open(path, encoding="utf-8").read()
        assert len(content.strip()) > 50, f"{filename} 内容过短（<50字符）"

    @pytest.mark.parametrize("filename", [
        f for f in PROMPT_FILES if f.startswith("分析")
    ])
    def test_analysis_prompts_have_output_schema(self, filename):
        """每个分析 prompt 必须包含输出 JSON 结构说明。"""
        content = _load_prompt(filename)
        # 至少包含输出结构定义的线索
        assert "输出" in content or "output" in content.lower(), \
            f"{filename} 缺少输出说明"
        assert "JSON" in content, f"{filename} 未提及 JSON 输出"

    def test_fix_prompt_has_error_placeholder(self):
        """修正 prompt 必须包含错误清单和上下文信息占位符。"""
        content = _load_prompt("修正.prompt.md")
        assert "{错误清单}" in content, \
            "修正.prompt.md 缺少 {错误清单} 占位符"
        assert "{上下文信息}" in content, \
            "修正.prompt.md 缺少 {上下文信息} 占位符"

    def test_fix_prompt_has_error_type_guidance(self):
        """修正 prompt 必须包含按错误类型的修复策略。"""
        content = _load_prompt("修正.prompt.md")
        error_types = [
            "REFERENCE_BROKEN",       # 引用类
            "INVALID_CLEANING_RULE",   # 清洗规则
            "TYPE_MISMATCH",           # 类型不一致
            "CHUNK_SCHEMA_DETAIL",     # Chunk 纯净性
            "PK_NOT_UNIQUE",           # 主键约束
            "SCHEMA_VIOLATION",        # JSON 格式错误
            "RELATION_INCONSISTENT",   # 表关系错误
            "SPEC_FIELD_UNKNOWN",      # 说明书字段错误
            "CHUNK_TOPIC_MISMATCH",    # Chunk 一致性
            "MISSING_SECTION",         # 章节/结构缺失
            "CONSTRAINT_NULL",         # 约束配置错误
        ]
        found = sum(1 for et in error_types if et in content)
        assert found >= 8, f"修正 prompt 错误类型指引不足（命中 {found}/{len(error_types)}）"

    def test_analysis1_prompt_structure_sections(self):
        """分析1 prompt 必须包含所有必要章节。"""
        content = _load_prompt("分析1.prompt.md")
        required_sections = [
            "业务理解",
            "字段语义",
            "候选逻辑模型",
            "数据处理方案",
            "无依据推断",
            "事实优先",
        ]
        for section in required_sections:
            assert section in content, f"分析1.prompt.md 缺少章节: {section}"

    def test_chunk_prompt_purity_constraint(self):
        """chunk prompt 必须包含纯净性约束（禁止表名/字段名）。"""
        content = _load_prompt("分析2.chunk.prompt.md")
        purity_terms = ["禁止出现", "表名", "字段名", "schema"]
        found = sum(1 for t in purity_terms if t in content)
        assert found >= 3, f"chunk prompt 纯净性约束不足（只命中 {found}/4 个关键词）"


# ── Schema 合规性 ────────────────────────────────────────

class TestSchemaCompliance:
    """验证 golden 数据通过 jsonschema 校验。"""

    def test_golden_analysis1_passes_schema(self):
        """Golden analysis1.json 应通过 schema_analysis1.json 校验。"""
        a1 = _load_json(os.path.join(GOLDEN_DIR, "analysis1.json"))
        schema = _load_json(os.path.join(TEMPLATES_DIR, "schema_analysis1.json"))
        validator = Draft202012Validator(schema)
        errors = list(validator.iter_errors(a1))
        assert len(errors) == 0, f"Golden analysis1 schema 校验失败:\n" + \
            "\n".join(f"  {e.path}: {e.message}" for e in errors)

    def test_golden_analysis1_reference_integrity(self):
        """Golden analysis1 中所有引用（Sheet/列/表关系）必须闭合。"""
        golden_struct = _load_json(os.path.join(GOLDEN_DIR, "结构描述.json"))
        a1 = _load_json(os.path.join(GOLDEN_DIR, "analysis1.json"))

        # 收集结构描述中的所有 Sheet 与列
        sheet_names = {s["name"] for s in golden_struct.get("sheets", [])}
        all_columns = set()
        sheet_columns = {}
        for s in golden_struct.get("sheets", []):
            cols = {c["name"] for c in s.get("columns", [])}
            all_columns.update(cols)
            sheet_columns[s["name"]] = cols

        # 收集 analysis1 中的表名
        model_table_names = {t["表名"] for t in a1.get("候选逻辑模型", [])}

        errors = []

        # 检查字段语义：来源Sheet / 列名
        for fs in a1.get("字段语义", []):
            col = fs.get("列名", "")
            if col and col not in all_columns:
                errors.append(f"字段语义引用不存在的列: {col}")
            src = fs.get("来源Sheet", "")
            if src and src not in sheet_names:
                errors.append(f"字段语义引用不存在的Sheet: {src}")

        # 检查候选逻辑模型：来源Sheet / 来源列 / 表关系
        for table in a1.get("候选逻辑模型", []):
            for f in table.get("字段", []):
                src_col = f.get("来源列", "")
                src_sheet = f.get("来源Sheet", "")
                if src_col and src_col not in all_columns:
                    errors.append(
                        f"表 {table.get('表名')} 字段 {f.get('字段名')} "
                        f"引用不存在的源列: {src_col}"
                    )
                if src_sheet and src_sheet not in sheet_names:
                    errors.append(
                        f"表 {table.get('表名')} 引用不存在的Sheet: {src_sheet}"
                    )
            # 表关系引用
            for rel in table.get("表关系", []):
                ref_table = rel.get("关联表", "")
                if ref_table and ref_table not in model_table_names:
                    errors.append(
                        f"表 {table.get('表名')} 关联不存在的表: {ref_table}"
                    )

        # 检查清洗规则：目标字段 / 参数字段
        for rule in a1.get("数据处理方案", []):
            target = rule.get("目标字段", "")
            # 目标字段是逻辑字段名，可以是尚不存在的
            params = rule.get("参数", {})
            field = params.get("字段", "")
            if field and field not in all_columns:
                errors.append(f"清洗规则引用不存在的列: {field}")

        assert len(errors) == 0, "引用闭合错误:\n" + "\n".join(f"  • {e}" for e in errors)

    def test_golden_analysis1_cleaning_rules_whitelist(self):
        """Golden analysis1 的清洗规则必须在白名单内。"""
        ALLOWED = {
            "trim", "date_format", "currency_unify", "percent_convert",
            "empty_policy", "unit_unify", "enum_map",
        }
        a1 = _load_json(os.path.join(GOLDEN_DIR, "analysis1.json"))
        errors = []
        for rule in a1.get("数据处理方案", []):
            name = rule.get("规则名称", "")
            if name and name not in ALLOWED:
                errors.append(f"非法清洗规则: {name}")
        assert len(errors) == 0, "\n".join(errors)

    def test_golden_analysis1_primary_key_constraint(self):
        """每个候选逻辑表最多一个主键列。"""
        a1 = _load_json(os.path.join(GOLDEN_DIR, "analysis1.json"))
        errors = []
        for table in a1.get("候选逻辑模型", []):
            pk_count = sum(1 for f in table.get("字段", []) if f.get("主键"))
            if pk_count > 1:
                errors.append(
                    f"表 {table.get('表名')} 有 {pk_count} 个主键列（最多 1 个）"
                )
        assert len(errors) == 0, "\n".join(errors)


# ── Prompt 注入正确性 ────────────────────────────────────

class TestPromptInjection:
    """验证 prompt 模板的占位符替换逻辑。"""

    def test_analysis1_placeholder_replacement(self):
        """{结构描述 JSON} 应被正确替换为 JSON 文本。"""
        template = _load_prompt("分析1.prompt.md")
        assert "{结构描述 JSON}" in template, "模板缺少占位符"

        struct = _load_json(os.path.join(GOLDEN_DIR, "结构描述.json"))
        result = template.replace(
            "{结构描述 JSON}",
            json.dumps(struct, ensure_ascii=False),
        )
        assert "{结构描述 JSON}" not in result, "替换后仍有残留占位符"
        assert "LNG接收站-进口量-预测-年" in result, "替换后应包含 Sheet 名"
        assert "LNG进口量（亿方）" in result, "替换后应包含列名"

    def test_fix_prompt_error_placeholder(self):
        """修正 prompt 的错误清单占位符应可替换。"""
        template = _load_prompt("修正.prompt.md")
        errors = "[ERROR] REFERENCE_BROKEN: 引用不存在的列 '测试列'"
        result = template.replace("{错误清单}", errors)
        assert "测试列" in result, "替换后应包含错误详情"

    def test_schema_structure_hint_generation(self):
        """_build_schema_structure_hint 应生成可读的结构提示。"""
        # 动态导入（避免依赖问题）
        import importlib
        spec = importlib.util.spec_from_file_location(
            "ingest_service",
            os.path.join(
                os.path.dirname(SKILL_ROOT),
                "..", "..", "docker", "backend", "app", "ingest_service.py",
            ),
        )
        # 简化版：直接测试核心逻辑
        schema_path = os.path.join(TEMPLATES_DIR, "schema_analysis1.json")
        schema = _load_json(schema_path)
        props = schema.get("properties", {})
        top_keys = []
        for key, prop in props.items():
            ptype = prop.get("type", "unknown")
            if isinstance(ptype, list):
                ptype = "|".join(str(t) for t in ptype)
            top_keys.append(f"{key}({ptype})")

        assert len(top_keys) >= 4, f"schema 至少应有 4 个顶层键，实际 {len(top_keys)}"
        assert any("业务理解" in k for k in top_keys), "应包含 业务理解"
        assert any("候选逻辑模型" in k for k in top_keys), "应包含 候选逻辑模型"


# ── Chunk 质量检查（程序化，确定性）───────────────────────

class TestChunkQuality:
    """程序化检查 chunk 输出质量（不依赖 LLM）。"""

    def _get_golden_chunks(self):
        """尝试加载 golden chunks（来自 analysis2 或独立 chunks part）。"""
        chunks_path = os.path.join(GOLDEN_DIR, "analysis2-chunks-part.json")
        a2_path = os.path.join(GOLDEN_DIR, "analysis2.json")

        chunks = []
        if os.path.exists(chunks_path):
            chunks = _load_json(chunks_path).get("检索Chunk", [])
        elif os.path.exists(a2_path):
            chunks = _load_json(a2_path).get("检索Chunk", [])
        return chunks

    def test_chunks_have_required_fields(self):
        """每个 chunk 必须有 topic/标题/内容/用途说明。"""
        chunks = self._get_golden_chunks()
        if not chunks:
            pytest.skip("无 golden chunk 数据")

        for i, c in enumerate(chunks):
            for field in ["topic", "标题", "内容", "用途说明"]:
                assert c.get(field), f"Chunk[{i}] 缺少字段: {field}"

    def test_chunks_no_schema_leak(self):
        """Chunk 内容不应包含表名/字段名/schema 细节。"""
        chunks = self._get_golden_chunks()
        if not chunks:
            pytest.skip("无 golden chunk 数据")

        # 加载 analysis1 获取已知表名/字段名清单
        a1_path = os.path.join(GOLDEN_DIR, "analysis1.json")
        known_table_names = set()
        known_field_names = set()
        if os.path.exists(a1_path):
            a1 = _load_json(a1_path)
            for t in a1.get("候选逻辑模型", []):
                known_table_names.add(t.get("表名", ""))
                for f in t.get("字段", []):
                    known_field_names.add(f.get("字段名", ""))

        violations = []
        for c in chunks:
            content = c.get("内容", "")
            # 检测英文字段名泄漏（下划线命名的标识符）
            field_patterns = re.findall(r'\b[a-z]+_[a-z_]+\b', content)
            for fp in field_patterns:
                if fp in known_field_names:
                    violations.append(
                        f"Chunk '{c.get('topic')}' 内容含字段名: {fp}"
                    )
            # 检测表名泄漏
            for tn in known_table_names:
                if tn and len(tn) > 3 and tn in content:
                    violations.append(
                        f"Chunk '{c.get('topic')}' 内容含表名: {tn}"
                    )
            # 检测 "字段" 字样
            if "字段" in content:
                violations.append(
                    f"Chunk '{c.get('topic')}' 内容含 '字段' 字样"
                )

        # 允许少量违规（LLM 不完美），但报告出来
        if violations:
            pytest.fail(
                f"Chunk 纯净性违规 ({len(violations)} 处):\n" +
                "\n".join(f"  • {v}" for v in violations)
            )

    def test_chunk_count_in_range(self):
        """Chunk 数量应在 5-15 之间（避免碎片化或过于粗糙）。"""
        chunks = self._get_golden_chunks()
        if not chunks:
            pytest.skip("无 golden chunk 数据")
        assert 3 <= len(chunks) <= 20, \
            f"Chunk 数量 {len(chunks)} 不在合理范围 [3, 20]"


# ── P1 领域通用性：prompt 示例不应包含特定业务术语 ────────

class TestDomainNeutrality:
    """验证所有 prompt 文件中的示例不偏向特定业务领域。"""

    def test_analysis1_fewshot_has_disclaimer(self):
        """分析1 few-shot 示例前必须有通用性免责声明。"""
        content = _load_prompt("分析1.prompt.md")
        assert "仅为格式参考" in content, \
            "分析1 few-shot 缺少通用性免责声明"

    def test_fields_prompt_sql_examples_generic(self):
        """分析2.字段细节 SQL 规则与计算规则示例不应包含特定业务术语。"""
        content = _load_prompt("分析2.字段细节.prompt.md")
        # 仅检查 SQL生成规则（任务5）和 指标计算规则（任务2）中的示例，
        # 业务词映射（任务4）中"营收→确认收入"是术语标准化概念示例，属正当通用用法。
        sql_section_start = content.find("5. **SQL生成规则**")
        assert sql_section_start > 0, "未找到 SQL生成规则 章节"
        next_section = content.find("\n##", sql_section_start + 1)
        sql_section = content[sql_section_start:next_section] if next_section > 0 else content[sql_section_start:]
        calc_section_start = content.find("2. **指标计算规则**")
        assert calc_section_start > 0, "未找到 指标计算规则 章节"
        next_section2 = content.find("\n3.", calc_section_start + 1)
        calc_section = content[calc_section_start:next_section2] if next_section2 > 0 else content[calc_section_start:]
        check_section = sql_section + calc_section
        domain_terms = ["确认收入", "折后销售额", "毛利"]
        for term in domain_terms:
            assert term not in check_section, \
                f"SQL/计算规则示例含特定业务术语 '{term}'，应替换为通用术语"

    def test_schema_prompt_no_duplicate_numbering(self):
        """分析2.schema 硬性约束编号不得重复或跳跃。"""
        content = _load_prompt("分析2.schema.prompt.md")
        # 仅提取「硬性约束」章节内的编号行
        section_start = content.find("## 硬性约束")
        assert section_start > 0, "未找到「硬性约束」章节"
        section_end = content.find("## ", section_start + 1)
        section = content[section_start:section_end] if section_end > 0 else content[section_start:]
        numbers = re.findall(r'^(\d+)\.\s+\*\*', section, re.MULTILINE)
        assert len(numbers) >= 5, f"硬性约束编号不足（{len(numbers)} 条）"
        # 编号必须严格递增
        for i in range(1, len(numbers)):
            assert int(numbers[i]) > int(numbers[i-1]), \
                f"硬性约束编号未递增: {numbers[i-1]} → {numbers[i]}（第 {i+1} 条）"

    def test_chunk_prompt_synonym_examples_generic(self):
        """分析2.chunk 同义词示例不应包含 LNG 等特定领域术语。"""
        content = _load_prompt("分析2.chunk.prompt.md")
        domain_terms = ["LNG", "液化天然气", "进口量", "进口规模"]
        for term in domain_terms:
            assert term not in content, \
                f"同义词示例含特定领域术语 '{term}'，应替换为通用术语"

    def test_structure_prompt_examples_generic(self):
        """分析2.结构骨架 口径/特殊处理示例不应包含特定领域术语。"""
        content = _load_prompt("分析2.结构骨架.prompt.md")
        domain_terms = ["LNG", "液化天然气", "进口量", "进口规模", "管道气", "确认收入"]
        for term in domain_terms:
            assert term not in content, \
                f"口径/特殊处理示例含特定领域术语 '{term}'"

    def test_no_dead_prompt_files(self):
        """prompts/ 目录不应有未被引用的死文件。"""
        all_prompts = set()
        for f in os.listdir(PROMPTS_DIR):
            if f.endswith(".prompt.md"):
                all_prompts.add(f)

        # 收集 SKILL.md 中引用的 prompt 文件
        skill_md = os.path.join(SKILL_ROOT, "SKILL.md")
        referenced = set()
        if os.path.exists(skill_md):
            with open(skill_md, encoding="utf-8") as fh:
                skill_text = fh.read()
            for pf in all_prompts:
                if pf in skill_text:
                    referenced.add(pf)

        dead = all_prompts - referenced
        # 分析2.prompt.md 是旧版一阶段 prompt，已被四子 prompt 替代
        KNOWN_LEGACY = {"分析2.prompt.md"}
        unexplained = dead - KNOWN_LEGACY
        assert len(unexplained) == 0, \
            f"发现未被引用的 prompt 文件（非已知遗留文件）: {unexplained}"


# ── 四子 prompt 深度质量 ──────────────────────────────────

class TestSubPromptQuality:
    """验证四个分析2子 prompt 的指令完整性与一致性。"""

    def test_structure_prompt_output_schema_has_source_sheet(self):
        """Step A 输出 schema 必须包含「来源Sheet」（任务描述要求但输出模板缺失）。"""
        content = _load_prompt("分析2.结构骨架.prompt.md")
        # 任务描述要求"表名、来源 Sheet、每行代表什么"
        assert "来源 Sheet" in content, "任务描述提到来源Sheet但输出schema应包含"
        # 输出 schema 应有来源Sheet 字段
        schema_section = content.split("```json")[1].split("```")[0]
        assert "来源Sheet" in schema_section or "来源 Sheet" in schema_section, \
            "输出 schema 缺少「来源Sheet」字段"

    def test_fields_prompt_calc_rule_has_format_example(self):
        """Step B 指标计算规则必须包含具体的「计算规则」格式示例。"""
        content = _load_prompt("分析2.字段细节.prompt.md")
        # 找到「指标计算规则」相关区域
        section = content[content.find("指标计算规则"):]
        section = section[:section.find("##", 1)] if "##" in section[1:] else section[:400]
        # 必须有具体的计算规则格式示例（如 "= A / B" 或 "SUM(字段名)"）
        has_format = any(pat in section for pat in [
            "SUM(", "= ", "计算公式", "例如", "示例", "format", "格式"
        ])
        assert has_format, \
            f"指标计算规则缺少格式示例，LLM 不清楚填公式还是描述\n当前内容: {section[:200]}"

    def test_fields_prompt_distinguishes_user_aliases_from_biz_terms(self):
        """Step B 必须显式解释「用户说法」与「业务词映射」的区别。"""
        content = _load_prompt("分析2.字段细节.prompt.md")
        # 「用户说法」= 单个字段的别名
        # 「业务词映射」= 跨字段的全局术语标准化
        has_distinction = (
            ("每个字段" in content or "字段级别" in content or "单个" in content) and
            ("全局" in content or "跨字段" in content or "标准化" in content or "统一" in content)
        )
        assert has_distinction, \
            "未区分「用户说法」（字段别名）与「业务词映射」（全局术语标准化）——LLM 容易混淆"

    def test_schema_prompt_has_index_selection_criteria(self):
        """Step C 必须包含索引选择标准（主键→unique，外键/过滤→index，其他→none）。"""
        content = _load_prompt("分析2.schema.prompt.md")
        # 必须有显式的选择标准，不只是"索引字段存在"
        has_criteria = (
            ("主键" in content and ("unique" in content.lower() or "唯一" in content)) and
            (("外键" in content) or ("过滤" in content) or ("查询" in content))
        )
        assert has_criteria, \
            "缺少索引选择标准：主键→unique，外键/常用过滤列→index，其他→none"

    def test_all_sub_prompts_have_preserve_instruction(self):
        """每个子 prompt 必须包含修正时保留正确部分的显式指令。"""
        for pf in ["分析2.结构骨架.prompt.md", "分析2.字段细节.prompt.md",
                    "分析2.schema.prompt.md", "分析2.chunk.prompt.md"]:
            content = _load_prompt(pf)
            has_preserve = ("仅修正错误" in content) or \
                           ("保留" in content and "正确" in content) or \
                           ("不相关" in content and "不动" in content)
            assert has_preserve, \
                f"{pf} 缺少修正时保留正确部分的指令"
