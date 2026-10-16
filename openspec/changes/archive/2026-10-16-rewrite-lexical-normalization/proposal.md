# rewrite-lexical-normalization

## Why

11c/11d 消融证明：往 SQL system prompt 加结构性规则推不动模型既有先验，反而扰动注意力致 BIRD 基线退步 6.67pp（见 `docs/superpowers/reports/2026-10-16-rank-distinct-ablation.md`）。但用户提出另一条机制：**在改写阶段把「最多」「至少」等边界词、以及排名/去重等易含糊的表达，归一成模型训练分布里最轻松命中的句式**——不逆着先验命令模型，而是把输入移进舒适区。

现状有两个事实使该想法尚未被尝试过：

1. **SQL 生成吃的是原始问题**：`ask_service.py` 中 `generate_candidates(question, ...)` 传原始问题，改写文本只喂检索/证据闸门/空结果重试（qa-pipeline.md §4 明确记录）。改写阶段的任何词汇归一化目前对 SQL 生成不可见。
2. **改写现行策略是"原样保留"**：`REWRITE_SYSTEM_PROMPT` 明令否定与数值条件不得改写（rag_pipeline.py L27-31），即当前架构上禁止了本优化要做的转换。

不做的代价：语义层失败（BIRD 剩余 16 错题的 A/B 类、DuSQL 阈值边界类）缺少低成本攻法；只能继续堆 prompt 规则（已证伪）或重型后置校验器。

## What Changes

- 修改：`REWRITE_SYSTEM_PROMPT` 新增「边界词显式化」指令——输出 JSON 新增 `normalized_query` 字段，把边界词按项目既定口径（规则 15 唯一真源）写成无歧义表述（如「最多 5 个」→「不超过 5 个（含 5）」、「最少 40」→ 按 DuSQL 惯例的严格大于表述），原 `query` 字段语义不变仍供检索用。
- 修改：SQL 生成入口（`generate_sql`/`generate_candidates` 调用点）消费 `normalized_query`：存在且非空时以它替代原始问题传入 SQL prompt；缺失/降级时回退现行为（传原始问题），零行为差异。
- 约束：归一口径必须与 `SQL_SYSTEM_PROMPT` 规则 15 的算子映射逐字一致（含「最少→严格 >」的 DuSQL 刻意偏离），由守护测试锁死，防止两处漂移出第二份矛盾口径。
- 验证：双基准全量消融（A=现基线 / B=注入 normalized_query），DuSQL 回归不得掉分超噪声带，BIRD 相对 46.67% 记录净变化；实验前必须重启 backend 并验证运行时生效（消融教训 §5）。

## Impact
- 受影响的能力（capability）：rewrite-lexical（新增，本次新能力名）；间接影响 query-rewriting 行为的下游消费者（SQL 生成路径）。
- 受影响的代码 / 配置：`.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`（REWRITE_SYSTEM_PROMPT、_parse_rewrite_json、task artifacts）、`docker/backend/app/ask_service.py`（generate_candidates 入参改取 normalized_query）。
- 兼容性 / 迁移 / 回滚：normalized_query 为增量字段，旧 task 无此字段自然走回退路径；回滚 = ask_service 不再读取该字段（一行开关级改动），无需数据迁移。风险：改写质量劣化会直接传导进 SQL——由「降级即回退原文」+ 双基准消融护栏兜底。
