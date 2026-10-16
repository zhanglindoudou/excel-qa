# rewrite-lexical-normalization 技术方案

## 上下文

- 改写阶段：`rewrite_query`（rag_pipeline.py L138）用 `REWRITE_SYSTEM_PROMPT` + temp=0.1 产出 `{query, entities}`，写入 task artifacts；失败降级原文。
- SQL 生成：`ask_service.run_ask` 多候选路径传 **原始 question** 给 `generate_candidates`（L233/L338），rewritten 只用于检索/闸门/重试/总结。`generate_sql` docstring 虽写"改写后的用户问题"但生产实际未如此调用。
- 算子口径唯一真源 = `SQL_SYSTEM_PROMPT` 规则 15（含「最少→严格 >」DuSQL 刻意偏离，qa-pipeline.md §7.4b 有决策记录）。
- 消融教训：改代码必须 `docker restart qa-backend` + 运行时探针验证生效，否则实验无效。

## 方案

1. **prompt 扩展**（`REWRITE_SYSTEM_PROMPT`）：输出 JSON 增字段 `normalized_query`——在 `query` 基础上把边界词按规则 15 口径写成显式形式（「最多N」→「不超过 N（含 N）」；「最少N/最低N」→「高于 N（不含 N）」等）。无边界词时原样复制 `query`。指令内嵌口径表由脚本从规则 15 生成同源常量，避免手抄漂移。
2. **解析与存储**（`_parse_rewrite_json` + `rewrite_query`）：解析 `normalized_query`，缺字段时回退为 `query` 值；写 `artifacts__normalized_query`。
3. **消费点**（ask_service）：新增小函数 `_sql_question_text(question, task_id)` —— 开关开启且 artifacts 的 `normalized_query` 非空、长度 ≤ 原问题×3 时返回它，否则返回原问题；两处 `generate_candidates(question, ...)` 调用点改用该函数。日志打 `sql_q_source=normalized|original`。
4. **开关**：`QA_REWRITE_LEXICAL_SQL=1`（默认开）；关闭时 `_sql_question_text` 恒返回原问题。
5. **守护测试**：解析归一化字段/回退/开关行为 + 「改写侧口径表 vs 规则 15 映射逐词一致」。

## 备选方案与取舍

- **直接把 rewritten 喂 SQL（不加新字段）**：改动最小，但 `query` 是"检索导向扩写文本"（塞同义词、40-120字），会稀释 SQL 问题焦点、引入检索噪声进 SQL。弃。
- **后置校验器检测阈值词重生成**：确定性更强但工程量大、延迟增加，且只覆盖已枚举模式。留作本方案失败后的下一候选。
- **few-shot 注入**：与本方案正交，可叠加；本次不做，避免消融混淆。

## 风险与缓解

- **改写质量劣化直接传导 SQL**：降级即回退原文 + 双基准消融护栏（DuSQL ±1 题）。
- **LLM 不产 normalized_query**：字段缺失自动回退，等价现行为；消融前探针验证。
- **口径二次漂移**：守护测试锁死与规则 15 一致性。
- **温度 0.1 下归一不稳定**：归一只做词汇级转换不做创造性改写，与现行近确定性约束一致。
