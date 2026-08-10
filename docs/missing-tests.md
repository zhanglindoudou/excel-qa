# 缺失测试清单

记录项目审查中发现的关键缺失测试。按优先级排列，后续在环境上补充。

## P0 — 核心逻辑缺失

### 1. 修正循环集成测试
- **文件**: `docker/backend/tests/test_ingest_service.py`
- **缺失**: `_fix_loop` 的完整路径测试（4 轮修正 + programmatic_fallback + opencode 兜底）
- **建议**: Mock LLM 返回不同质量的 JSON，验证修正循环正确递增轮次、正确触发 fallback
- **难度**: 高（需要 mock 多个外部依赖）

### 2. OpenCode 兜底诊断测试
- **文件**: `docker/backend/tests/test_ingest_service.py`
- **缺失**: `_trigger_diagnose` 函数的 HTTP mock 测试
- **建议**: Mock httpx 响应，验证 opencode session 创建、消息发送、结果提取的完整流程
- **难度**: 中

### 3. 修正 prompt 内容完整性测试
- **文件**: `docker/backend/tests/test_ingest_service.py`
- **缺失**: 验证修正 prompt 中包含所有必要的上下文（实体词表、字段清单、前序产出）
- **建议**: 调用 `_build_fix_prompt` 后检查 prompt 文本中的关键词
- **难度**: 低

### 4. Chunk 纯净性修复测试
- **文件**: `docker/backend/tests/test_ingest_service.py`
- **缺失**: `_repair_chunks_purity` 的单元测试（各类 schema 术语模式）
- **建议**: 构造含各类违规文本的 chunk JSON，验证清理后正确移除 schema 术语而保留正常中文
- **难度**: 低

## P1 — 重要但非阻塞

### 5. 实体词表构建测试
- **文件**: `.opencode/skills/excel-smart-qa/tests/` (新建)
- **缺失**: `build_entity_vocab` 与 `_format_entity_vocab` 的单元测试
- **建议**: 用不同的结构描述 JSON 验证实体提取、噪音过滤、格式化输出
- **难度**: 低

### 6. CTE SQL 检测测试
- **文件**: `.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`
- **缺失**: `_find_cte_end` 与 `validate_select_sql` 的 CTE 边界测试
- **建议**: 测试嵌套子查询的 WITH 语句、多层 CTE、无 SELECT 的 CTE 等
- **难度**: 低

### 7. 混合召回 RRF 融合测试
- **文件**: `.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`
- **缺失**: `rrf_fusion` 函数的单元测试
- **建议**: 测试两路完全重合、完全不重合、部分重合的融合排序结果
- **难度**: 低

### 8. 关键词召回测试
- **文件**: `.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`
- **缺失**: `keyword_retrieve` 与 `extract_keyword_terms` 的单元测试
- **建议**: 需要 PG 环境；测试各类中文查询的关键词提取效果
- **难度**: 中（需要 PG）

### 9. 跨数据集表名隔离测试
- **文件**: `.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`
- **缺失**: `filter_tables_for_schema` 的单元测试
- **建议**: 构造多数据集候选列表，验证 schema 过滤正确性
- **难度**: 低

### 10. Settings pydantic 校验测试
- **文件**: `docker/backend/tests/` (新建)
- **缺失**: Settings 类型转换与校验测试
- **建议**: 测试 env var → pydantic model 的类型转换（str→int, str→float）、边界值校验
- **难度**: 低

## P2 — 改进性测试

### 11. ask_service 惰性 patch 测试
- **文件**: `docker/backend/tests/test_ask_service.py`
- **缺失**: 验证 `import ask_service` 不触发 monkeypatch，只有 `run_ask` 才触发
- **建议**: 在测试中导入 ask_service 后检查 db_utils.call_chat 未被替换
- **难度**: 低

### 12. Prompt JSON 输出 schema 完整性与模板一致性测试
- **文件**: `.opencode/skills/excel-smart-qa/tests/test_prompt_quality.py`
- **缺失**: 每个 prompt 的输出 JSON schema 应与其对应的 jsonschema 模板文件交叉校验
- **建议**: 提取 prompt 中的 JSON 结构声明，与 templates/schema_*.json 比对
- **难度**: 中

---

## 已修复（本次审查）

### ✅ 修正 prompt 错误类型指引测试强化
- **原状态**: `test_fix_prompt_has_error_type_guidance` 仅检查 4 种错误类型
- **修复**: 扩展到 11 种错误类型（REFERENCE_BROKEN / INVALID_CLEANING_RULE / TYPE_MISMATCH / CHUNK_SCHEMA_DETAIL / PK_NOT_UNIQUE / SCHEMA_VIOLATION / RELATION_INCONSISTENT / SPEC_FIELD_UNKNOWN / CHUNK_TOPIC_MISMATCH / MISSING_SECTION / CONSTRAINT_NULL），阈值从 3 提升到 8

### ✅ Prompt ↔ Schema 一致性对齐
- `来源Sheet` 已加入 `schema_analysis2.json` 的 `表清单与粒度`
- `可加性` 已加入 `schema_analysis2.json` 的 `指标计算规则`

### ✅ Chunk 纯净性 risk 降低
- `_run_analysis2` 中 chunks part 不再注入 `field_context`（防 schema 泄漏）

### ✅ OpenCode 启动检查
- `main.py` 添加了 startup 事件：`OPENCODE_URL` 未配置时 WARNING 级别日志

---

## 运行说明

```bash
# 在 Docker 环境中运行（需要 PG + Redis + MinIO）
cd docker
docker compose up -d
docker exec qa-backend python -m pytest tests/ -v

# 本地运行 prompt 质量测试（不需要外部服务）
cd .opencode/skills/excel-smart-qa
python -m pytest tests/test_prompt_quality.py -v

# 本地运行 RAG 管线测试（需要 PG）
cd .opencode/skills/excel-smart-qa-search
python -m pytest tests/ -v
```
