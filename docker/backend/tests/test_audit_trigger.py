# docker/backend/tests/test_audit_trigger.py
"""opencode 兜底诊断（_trigger_diagnose / _extract_opencode_result / _build_diagnose_prompt）"""
import pytest

from app.ingest_service import (
    _build_diagnose_prompt,
    _extract_opencode_result,
    _strip_markdown_fences,
)


class TestBuildDiagnosePrompt:
    def test_includes_label_and_paths(self):
        prompt = _build_diagnose_prompt(
            "分析1", "/work/test/analysis1.json", "/work/test/结构描述.json",
            "error=3: SPEC_FIELD_UNKNOWN",
        )
        assert "分析1" in prompt
        assert "/work/test/analysis1.json" in prompt
        assert "/work/test/结构描述.json" in prompt
        assert "SPEC_FIELD_UNKNOWN" in prompt

    def test_includes_a1_path_when_provided(self):
        prompt = _build_diagnose_prompt(
            "一致性校验", "/work/test/analysis2.json", "/work/test/结构描述.json",
            "error=2", a1_path="/work/test/analysis1.json",
        )
        assert "分析1:" in prompt
        assert "analysis1.json" in prompt

    def test_truncates_long_error_text(self):
        long_error = "error line " * 2000  # ~30k chars
        prompt = _build_diagnose_prompt(
            "分析1", "/work/t.json", "/work/s.json",
            long_error,
        )
        assert len(prompt) < 20000  # should be truncated to 8000

    def test_no_validate_command_in_prompt(self):
        """P2-4: opencode 容器无 Python，prompt 不应包含 python -m 命令"""
        prompt = _build_diagnose_prompt(
            "分析1", "/work/t.json", "/work/s.json", "error=1",
        )
        assert "python -m" not in prompt
        assert "cd /work" not in prompt
        assert "bash" not in prompt  # 无 shell 命令

    def test_mentions_backend_will_revalidate(self):
        """prompt 应告知 opencode 后端会自动重新校验"""
        prompt = _build_diagnose_prompt(
            "分析1", "/work/t.json", "/work/s.json", "error=1",
        )
        assert "后端" in prompt or "自动" in prompt


class TestExtractOpencodeResult:
    def test_extracts_from_content_array(self):
        response = {
            "id": "sess-1",
            "role": "assistant",
            "content": [
                {"type": "text", "text": '{"业务理解": "test"}'},
            ],
        }
        result = _extract_opencode_result(response)
        assert "业务理解" in result

    def test_prefers_last_block_in_content(self):
        """P2-5: 最后一个 content block 通常是 JSON 输出，应优先使用"""
        response = {
            "content": [
                {"type": "thinking", "text": "Let me analyze the errors..."},
                {"type": "text", "text": '{"fixed": true}'},
            ],
        }
        result = _extract_opencode_result(response)
        assert "fixed" in result
        assert "analyze" not in result  # 不应包含 thinking block 内容

    def test_falls_back_to_full_text_when_last_block_not_json(self):
        """最后一个 block 不含 JSON 时，回退拼接所有 block"""
        response = {
            "content": [
                {"type": "text", "text": '{"key": "value"}'},
                {"type": "text", "text": "All done!"},
            ],
        }
        result = _extract_opencode_result(response)
        # 最后一个 block "All done!" 不含 {/[ → 回退拼接全部
        assert "key" in result

    def test_extracts_from_text_field(self):
        response = {"text": '{"key": "value"}'}
        result = _extract_opencode_result(response)
        assert "key" in result

    def test_extracts_from_message_field(self):
        response = {"message": '{"a": 1}'}
        result = _extract_opencode_result(response)
        assert "a" in result

    def test_strips_markdown_fences(self):
        response = {"text": '```json\n{"x": 1}\n```'}
        result = _extract_opencode_result(response)
        assert result == '{"x": 1}'

    def test_handles_empty_response(self):
        assert _extract_opencode_result({}) == ""
        assert _extract_opencode_result({"content": []}) == ""

    def test_handles_string_response(self):
        result = _extract_opencode_result('{"y": 2}')
        assert "y" in result

    def test_extracts_from_mixed_content_blocks(self):
        response = {
            "content": [
                {"type": "thinking", "text": "hmm..."},
                {"type": "text", "text": '{"result": "ok"}'},
            ],
        }
        result = _extract_opencode_result(response)
        assert "result" in result
