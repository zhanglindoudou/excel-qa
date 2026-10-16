---
change: rewrite-lexical-normalization
design-doc: docs/superpowers/specs/2026-10-16-rewrite-lexical-normalization-design.md
base-ref: b5b70b2e7008378ccb39adaa14b76943f24072c1
status: archived
archived: 2026-10-16
canonical-spec: openspec/specs/rewrite-lexical/spec.md
---

# 改写阶段边界词词汇归一化 实现计划

## 任务总览

| # | 任务 | 依赖 | 验收依据 |
|---|---|---|---|
| T1 | skill：BOUNDARY_NORMALIZE_TABLE 常量 + prompt 表生成 + _parse_rewrite_json 解析 normalized_query | - | spec: rewrite-lexical/R1, R2 |
| T2 | backend：_sql_question_text 薄函数（开关/护栏/回退） | T1 | spec: rewrite-lexical/R3, R4 |
| T3 | backend：三处 generate_candidates 调用点接入 + sql_q_source 日志 | T2 | spec: rewrite-lexical/R3 |
| T4 | 全量回归 + 消融执行与裁定报告 | T1-T3 | spec: rewrite-lexical/R5 |

统一测试命令：
- skill：`cd .opencode/skills/excel-smart-qa-search && python3 -m pytest tests/test_rag_pipeline.py -q`（磁盘全路径：`.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`）
- backend：按 [docs/tech/testing.md](../../../docs/tech/testing.md) 的 backend 配方运行（设 skill 绝对路径 + 独立 redis db），目标文件 `docker/backend/tests/test_ask_service.py`（已存在，追加测试类）

## T1: skill 侧——口径常量、prompt 扩展、解析新字段

**目标**：改写 LLM 输出含 `normalized_query`，口径由常量单向驱动。
**文件**：`.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`、`.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`
**接口**：
```python
BOUNDARY_NORMALIZE_TABLE = {   # 原词: (归一措辞前缀, 算子) —— 必须与规则15一致
    "最多": ("不超过", "<="),
    "至多": ("不超过", "<="),
    "最少": ("高于", ">"),     # DuSQL 刻意偏离，非自然 ≥
    "最低": ("高于", ">"),
    "至少": ("不低于", ">="),
}
def _boundary_map_prompt_segment() -> str: ...   # 从表拼映射说明文本，供 REWRITE_SYSTEM_PROMPT f-string 组装
def _parse_rewrite_json(text) -> tuple[str, list[str], str]:  # 第三返回值 normalized；缺失/非法→取 query
```
REWRITE_SYSTEM_PROMPT 改为 f-string（或拼接）注入 `_boundary_map_prompt_segment()` 输出；新增指令：只替换紧邻数字的表内边界词为「<归一措辞> N（含/不含 N）」形式，无表内词时 normalized_query=query，其余条款不变。
**测试**（先失败）：TestRewriteNormalizedField——
1. `_parse_rewrite_json('{"query":"q","entities":[],"normalized_query":"n"}')` → ("q",[],"n")
2. 缺 normalized_query → 第三值 == query
3. normalized_query 为非字符串/空串 → 第三值 == query
4. `REWRITE_SYSTEM_PROMPT` 含 "normalized_query" 且含表内全部 5 个词与「不含」显式界说明
5. 守护：`BOUNDARY_NORMALIZE_TABLE[w][1] == _extract_op_map(SQL_SYSTEM_PROMPT)[w]` 对表内每词成立（复用既有 `_extract_op_map`，L3465）
**验收**：skill pytest 全绿；grep 确认 prompt 中映射文本由表生成（改表文案会同步变）。

## T2: backend 侧——_sql_question_text 消费函数

**目标**：单一入口决定 SQL 问题文本来源。
**文件**：`docker/backend/app/ask_service.py`、`docker/backend/tests/test_ask_service.py`
**接口**：
```python
def _sql_question_text(question: str, task_id: str) -> tuple[str, str]:
    # 开关 QA_REWRITE_LEXICAL_SQL != "1" → (question, "original_switch_off")
    # artifacts.normalized_query 缺失/空白/len > max(3*len(question), 200) → (question, "original_fallback")
    # 否则 → (norm, "normalized")
```
**测试**（先失败）：TestSqlQuestionText 四分支 + get_task 返回 None 走 fallback。用 monkeypatch 桩 rag_task_store.get_task 与 os.environ。
**验收**：backend pytest 该文件全绿。

## T3: backend 侧——调用点接入

**目标**：初次 SQL 生成（单库/多库/直连共 3 处 generate_candidates）全部消费 _sql_question_text。
**文件**：`docker/backend/app/ask_service.py`（L232-237、L337-343 附近）
**接口**：调用前 `sql_q, q_src = _sql_question_text(question, task_id)`，传 `sql_q`，logger.debug 记 `sql_q_source=%s`。重试链（regenerate_*）不动。
**测试**（先失败）：TestCallSiteIntegration——mock rag_pipeline.generate_candidates 捕获首参，跑 run_ask 简化桩路径断言收到 normalized 文本与日志标记；开关关时收到原文。（若 run_ask 全链路 mock 成本过高，允许以「AST/grep 级结构断言 + 函数级单测覆盖逻辑」折中，但必须在计划勾选注释里说明。）
**验收**：backend 全量 pytest 绿；`grep -n "_sql_question_text(" docker/backend/app/ask_service.py` 显示 1 定义 + 2 调用点。Build 期核实：初次 `generate_candidates` 全仓仅 2 处（直连与自动路由共用同一生成入口），原「3 处」措辞已按事实修正于设计文档 §4。

## T4: 消融与裁定（人工编排，非纯代码任务）

1. skill+backend 全量 pytest 零回归记录
2. `docker restart qa-backend` + 探针：REWRITE_SYSTEM_PROMPT 含 "normalized_query"、ask_service 有 `_sql_question_text`
3. A 组（QA_REWRITE_LEXICAL_SQL=0）DuSQL 全量 + BIRD 30 题 → 与基线 80%/46.67% ±噪声核对
4. B 组（=1）同套双基准 → judge 出分、错题集逐题 diff
5. 裁定：DuSQL 掉分 >±1 题 → 开关置 0 写回退结论；否则保留并记录 BIRD 净变化。报告落 `docs/superpowers/reports/2026-10-16-rewrite-lexical-ablation.md`
