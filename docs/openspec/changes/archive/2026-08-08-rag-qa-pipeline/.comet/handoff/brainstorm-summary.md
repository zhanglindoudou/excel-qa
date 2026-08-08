# Brainstorm Summary

- Change: rag-qa-pipeline
- Date: 2026-08-08

## 确认的技术方案

方案 A（轻量自包含，零新依赖）：
- 新增 `rag_pipeline.py`（6 阶段纯业务流水线：rewrite → retrieve top5 → rerank top1 → generate_sql → execute → summarize，含状态机驱动）
- 新增 `rag_task_store.py`（内存任务表：task_id → {stage, artifacts, meta, error}，线程锁 + 30 分钟过期清理）
- 新增 `rerank_client.py`（llama-router :8081，模型 bge-reranker-v2-m3-q8_0，OpenAI 兼容 /rerank）
- 新增 `rag_qa.py`（CLI 壳：--query/--dataset）
- 修改 `db_utils.py`：新增 call_chat()（urllib 风格 OpenAI 兼容 /v1/chat/completions）、llm_params()、rerank_params()
- 修改 `vector_search_server.py`：POST /ask（提交任务到 ThreadPoolExecutor）+ GET /ask/result（轮询状态）

数据流：query → LLM改写(llama.cpp :8000) → embedding(:8006) → pgvector top5 → rerank(:8081) top1 → LLM+全量说明书生成SQL → SELECT-only校验 → psycopg执行(excel_qa库, 30s超时, 200行上限) → LLM整理回答。

## 关键取舍与风险

- 数据集可选：不指定则检索全部，按命中 chunk 定位对应说明书（用户已确认）
- /ask 异步任务+轮询：LLM 三阶段约 30-90s，需放宽超时；任务状态保留中间产物供前端展示（用户已确认）
- 说明书全量注入 SQL 生成（约 5KB，token 可控，用户已确认）
- SQL 安全：SELECT-only 白名单 + 关键字/多语句/注释/敏感表黑名单 + statement_timeout=30s
- 降级矩阵：rewrite 失败→原文；rerank 失败→向量 top1；summarize 失败→结构化结果；无命中/SQL失败/查询失败→failed 附错误信息，不静默

## 测试策略

- 单测（mock call_chat/rerank/search/psycopg）：test_rag_pipeline（降级矩阵全覆盖）、test_rerank_client、test_rag_task_store（状态机/过期/并发锁）、test_validate_select_sql（白名单/黑名单）
- 集成验证：真实服务跑「哪个地区销售额最高」→ rerank 命中「地区经营对比」→ SQL → 查询 → 数字一致

## Spec Patch

补充 delta spec `specs/rag-qa-answer/spec.md` 验收场景：
- 「未指定数据集」场景明确为：检索全部数据集并按命中 chunk 定位对应说明书
- 新增「异步任务」场景：提交返回 task_id，结果可轮询
- 新增「SQL 生成展示」场景：页面可查看各阶段中间产物（改写后问题/命中候选/生成 SQL）
