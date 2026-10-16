# rewrite-lexical-normalization 任务

## 1. 准备
- [x] 1.1 读 rewrite_query/_parse_rewrite_json/ask_service 调用链，确认改动边界与 artifacts 读写点
- [x] 1.2 从 SQL_SYSTEM_PROMPT 规则 15 提取边界词→算子映射表，生成改写侧同源常量（含「最少→严格 >」偏离）
- [x] 1.3 确认每条任务对应 spec requirement/scenario 锚点（R1 字段、R2 口径一致、R3 消费回退、R4 开关、R5 消融）

## 2. 实现（强制 TDD：先失败测试 → 最小实现 → 重构）
- [x] 2.1 失败测试：_parse_rewrite_json 解析 normalized_query 字段；缺字段时回退取 query 值（spec R1/R3-降级）
- [x] 2.2 实现 REWRITE_SYSTEM_PROMPT 新指令 + _parse_rewrite_json + artifacts__normalized_query 写入，测试转绿
- [x] 2.3 守护测试：改写侧口径常量与规则 15 逐词一致，漂移即红（spec R2）
- [x] 2.4 失败测试：ask_service._sql_question_text 三分支——开+有效→normalized / 关→original / 缺失或超长→original（spec R3/R4）
- [x] 2.5 实现 _sql_question_text + 两处 generate_candidates 调用点接入 + sql_q_source 日志，测试转绿
- [x] 2.6 QA_REWRITE_LEXICAL_SQL 开关行为测试（关闭恒 original），实现转绿

## 3. 验证与消融
- [x] 3.1 skill + backend 全量 pytest 零回归记录
- [x] 3.2 重启 qa-backend，运行时探针验证：REWRITE_SYSTEM_PROMPT 含新指令、ask_service 读取 normalized_query（spec R5-生效性前置）
- [x] 3.3 A 组（开关关）跑 DuSQL 全量 + BIRD 30 题，确认与既有基线一致（80% / 46.67% ±噪声）
- [x] 3.4 B 组（开关开）跑同套双基准，judge 出分并逐题 diff 错题集变化
- [x] 3.5 按护栏裁定：DuSQL 掉分 >±1 题 → 开关置关并写回退结论；否则保留并记录 BIRD 净变化

## 4. 收尾
- [x] 4.1 消融报告落 docs/superpowers/reports/，勾选本文件所有任务并提交
