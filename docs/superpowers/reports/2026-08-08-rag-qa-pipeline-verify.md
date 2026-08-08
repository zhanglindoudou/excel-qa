# rag-qa-pipeline 验证报告

- **Change**: rag-qa-pipeline
- **日期**: 2026-08-08
- **验证模式**: full（14 任务、16 变更文件、1 delta spec capability，超过轻量阈值）
- **产物语言**: zh-CN

## 1. 检查项结果

| # | 检查项 | 结果 | 证据 |
|---|--------|------|------|
| 1 | tasks.md 全部任务已完成 | ✅ PASS | 14/14 全部 `[x]`（1.1-1.2、2.1-2.8、3.1、4.1-4.3） |
| 2 | 实现符合 design.md D1-D6 高层设计决策 | ✅ PASS | D1 单文件流水线（rag_pipeline.py 6 阶段函数 + rag_qa.py CLI 入口）/ D2 LLM OpenAI 兼容（db_utils.call_chat + llm_params 三段 system prompt）/ D3 rerank_client（OpenAI 兼容 /rerank + RerankError 降级 rerank_used=false）/ D4 SELECT-only 校验（validate_select_sql 黑名单 + WITH CTE 放宽 + 超时）/ D5 /ask 端点（与 /search 并存，task_id 异步 + /ask/result 轮询）/ D6 说明书定位（locate_spec 按 dataset_id/source_excel 读 database-spec.md），均与实现一致 |
| 3 | 实现符合 Design Doc | ✅ PASS | `docs/superpowers/specs/2026-08-08-rag-qa-pipeline-design.md` 的 6 阶段状态机（queued→rewriting→retrieving→reranking→generating_sql→executing_sql→summarizing→done/failed）与 rag_task_store.py 任务状态机逐项对应；任务记录结构与模块表与实现一致 |
| 4 | 能力规格场景全部通过 | ✅ PASS | 6 项 Requirement 共 10 个场景，均有测试覆盖且全绿（见 §2 场景-测试映射） |
| 5 | proposal.md 目标已满足 | ✅ PASS | rag_qa.py 流水线、/ask 端点、rerank_client、config 增加 llm/rerank 段、CLI 入口（python -m scripts.rag_qa --query/--dataset）全部落地 |
| 6 | delta spec 与 design doc 无矛盾 | ✅ PASS | spec.md 6 项 Requirement 全部实现；build 阶段裁决（Task 6→C WITH 放宽+黑名单负向断言、Task 7→B host/port 桥接、Task 8→F1→B artifacts__topic 写入 + F2→B executor.submit args）均已落实并有回归测试锁定；无 drift |
| 7 | Design Doc 可定位 | ✅ PASS | `docs/superpowers/specs/2026-08-08-rag-qa-pipeline-design.md` 存在且与本 change 相关 |

## 2. 能力规格场景-测试映射

| Requirement | 场景 | 覆盖测试 |
|---|---|---|
| 问答入口 | 核心成功路径 / 未指定数据集 / 异步问答接口 | `test_ask_endpoint_returns_task_id`、`test_ask_result_done_task`、`test_ask_result_running_task`、`test_ask_result_not_found`、`test_locate_spec_found_via_dataset_id`、`test_locate_spec_found_via_source_excel_stem` |
| 查询改写 | 口语化改写 / 改写服务不可用 | `test_rewrite_query_success`、`test_rewrite_query_fallback_on_exception`、`test_rewrite_query_fallback_on_empty_output` |
| 检索与重排 | rerank 可用 / 不可用降级 / 无相关命中 | `test_retrieve_top5_success`、`test_rerank_top1_success`、`test_rerank_top1_degrade_on_rerank_error`、`test_retrieve_top5_zero_hits_raises` |
| SQL 生成与执行 | 生成并成功执行 / 生成失败或执行报错 | `test_generate_sql_success`、`test_generate_sql_invalid_sql_raises`、`test_execute_query_success_with_rows`、`test_execute_query_psycopg_error_raises`、`test_validate_select_sql_*`（黑名单/CTE/pg_sleep/注释/INTO OUTFILE） |
| 回答整理 | 结果整理 | `test_summarize_answer_success`、`test_summarize_answer_empty_output_fallback`、`test_summarize_answer_empty_rows` |
| 可追溯性 | 附带支撑 / 阶段进度可查 | `test_pipeline_writes_artifacts_topic`（artifacts__topic 写入）、`test_ask_result_running_pre_rewrite`（阶段中间产物）、`test_locate_spec_*`（说明书来源） |

## 3. 代码审查情况

- **review_mode**: standard
- build 阶段每个任务均完成 task reviewer + final reviewer 审查并 Approved（commit 链 46fa0e7→8c44d3e，含 3 个用户裁决任务 6/7/8 的修复提交）
- verify 阶段审查范围（build 后新增改动）：
  - commit `12fc2d6`：`vector_search_core.py` 与 `scripts/__init__.py` 最小依赖集（经用户裁决并入），使提交自洽（此前 rag_pipeline/vector_search_server 均 import scripts.vector_search_core 但该文件未提交）
  - 无 CRITICAL/IMPORTANT 问题

## 4. 验证证据

- 测试命令（exit 0）：`cd /opt/excel-smart-qa && python3 -m pytest .opencode/skills/excel-smart-qa-search/tests/ -q --ignore=.opencode/skills/excel-smart-qa-search/tests/test_quality_regression.py` → **158 passed**（test_rag_pipeline 50、test_rag_task_store 22、test_rerank_client 11、test_vector_search_server 13、test_rag_qa 11、test_db_utils 等）
- 全量运行（含质量回归）：158 passed + 4 failed，4 个失败全部位于未跟踪的 `test_quality_regression.py`（test_chunk_hit_rate/test_chunk_metadata_links/test_sql_reachability/test_schema_has_constraints），因缺少 knowledge-assets 真实数据而失败——环境依赖型、非本 change 回归，且该文件不在本 change 提交范围内
- 提交区间核对（base-ref d0a76fab...HEAD）：18 files changed, 5723 insertions（含 tasks.md/plan/progress 文档）

## 5. 备注

- 4 个质量回归失败为环境依赖（缺 knowledge-assets 数据），与既有约定一致（参照 2026-08-08-excel-smart-qa-vector-retrieval 报告排除 `test_quality_regression.py`）；该文件属 skill 拆分遗留、未跟踪，经用户裁决保留未提交另作处理
- OpenSpec 产物（proposal.md/design.md/specs/.comet.yaml/Design Doc）为未跟踪文件，属本 change 设计/规格产物，归档提交将一并纳入
- 与 build 阶段审查去重：verify 阶段仅审查 build 后新增改动（12fc2d6 最小依赖集），未重复评审 build 已审 diff
- 遗留未提交文件（`.agents/skills/*`、旧 skill 目录删除、excel-smart-qa-search 拆分文件 SKILL.md/requirements.txt/common.py/vector_search.py 等）不属于本 change，不阻塞归档

## 6. 结论

**全部检查通过，无 CRITICAL / IMPORTANT 问题。可进入 archive 阶段。**
