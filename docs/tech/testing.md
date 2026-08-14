# 测试体系

仓库有三套独立测试套件 + 前端测试，共约 **170+ 后端用例 / 78 前端用例 / 93 skill 用例**。

## 1. 套件总览与运行方式

| 套件 | 位置 | 命令 | 环境依赖 |
|---|---|---|---|
| 入库 skill | `.opencode/skills/excel-smart-qa/tests/` | `python3 -m pytest tests/ -v` | 无外部服务（全 mock） |
| 问答 skill | `.opencode/skills/excel-smart-qa-search/tests/` | 同上 | 部分用例需 MinIO/embedding（locate_spec/quality_regression） |
| backend | `docker/backend/tests/` | 见下 | 多数纯函数/mock；集成测试需真实 PG/Redis/MinIO |
| frontend | `docker/frontend/src/__tests__/` | `cd docker/frontend && npx vitest run` | 无浏览器（SSR + 桩） |

### backend 测试环境约定

```bash
cd docker/backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
SKILL_SEARCH=/abs/path/.opencode/skills/excel-smart-qa-search \
SKILL_OLD=/abs/path/.opencode/skills/excel-smart-qa \
REDIS_URL=redis://localhost:6379/15 \
  .venv/bin/python -m pytest tests/ -v
```

关键约定：
- **Redis 一律 db 15**（`TEST_REDIS_URL` 可覆盖）——后端任务在 daemon 线程执行，测试进程退出会留僵尸任务记录；db15 隔离避免污染生产 db 1 与生产 UI
- `conftest.py` 的 `clean_test_redis` fixture（session autouse）：测试会话开始/结束时 `flushdb()`
- 已知环境依赖失败（非代码问题）：`test_ingest_delete_api`/`test_stats_api` 需真实 PG；search skill 部分 `locate_spec`/`quality_regression` 需 MinIO/embedding 服务

## 2. 后端测试分层（docker/backend/tests/，约 175 个用例）

### 2.1 纯函数/全 mock 层（无外部服务）

| 文件 | 用例 | 覆盖 |
|---|---|---|
| `test_ingest_service.py` | 61 | 最大文件。prompt 组装（占位符/字段清单/双字段上下文注入 7 个模板）、`run_script`（check=False 合并 stderr）、`_validate_json_schema`（中文键通过/英文键疑似提示）、各程序化容错（`_repair_analysis1` 补全/拆分、`_repair_chunks_purity` 纯净性清洗、`_strip_table_prefixes`、`_repair_fields_unknown` 唯一映射）、实体词提取（`_is_business_entity_column` 约 17 个判定用例）、`_repair_truncated_json` 截断修复 |
| `test_llm_client.py` | 14 | `/v1` 自动补齐、Bearer 头、json_mode 围栏剥离、3 次重试、`LLMError`；含对 `ask_service._chat` 签名的源码级验证 |
| `test_task_store.py` | 15 | TaskStore 全原语 + pubsub 广播 + 心跳静默不广播 + sweep 与队列共存（需真实 Redis db15，逐测试清理） |
| `test_audit_trigger.py` | 14 | opencode 诊断纯函数：prompt 组装（含「不得含 python 命令」约束）、`_extract_opencode_result` 多版本响应提取 |
| `test_ingest_cleanup.py` | 3 | 成功删 excel/失败保留 excel 供重试的清理语义 |
| `test_knowledge.py` | 5 | 人工知识保存：成功 INSERT（含参数顺序）、无 SQL/非 SELECT/embedding 异常各错误路径（假 embedding + 假 psycopg） |

### 2.2 编排层（mock 外部 LLM/PG/MinIO，需真实 Redis）

| 文件 | 用例 | 覆盖 |
|---|---|---|
| `test_api.py` | 24 | 全路由契约：health/datasets/tables/rows/ask/ingest 校验/spec（本地→MinIO→404 + 路径穿越 3 种攻击形态）/chunks/ask 删除（假 PG：`_FakeCursor/_FakeConn` 按 SQL 文本路由；假 MinIO：`mock.patch("minio.Minio")`） |
| `test_ask_service.py` | 19 | run_ask 三路径（自动路由/显式/直连跳过检索保留改写）、证据闸门（有证据重试置 `sql_retried_empty`/无证据不重试/重试仍空双标记）、多数据集、artifacts.tables、answer_sql 透传（`_patch_all` + ExitStack 模式 mock 全部 rag_pipeline 阶段） |
| `test_ask_service_no_data.py` | 2 | **无数据规则回归**：rows 空/执行抛错 → 回答「未找到相关数据」且 `summarize_answer` 必须不被调用（防编造） |
| `test_ingest_queue.py` | 8 | 队列语义：FIFO/串行单任务/跳过已删已失败/瞬时 ConnectionError 不杀 worker/心跳防误杀/start 幂等/上传→worker 端到端（注入 `fake_run` + `flaky_dequeue`） |
| `test_health.py` | 1 | health 端点 |

### 2.3 重量级集成层（真实 PG/MinIO/Redis）

| 文件 | 用例 | 覆盖 |
|---|---|---|
| `test_ingest_delete_api.py` | 6 | 级联删除全链路（PG schema+元数据/MinIO 前缀/目录 204）、404、旧记录按名回退、running 409、部分失败 500 保留任务记录、**同名两任务互不误伤**（uuid 化回归） |
| `test_stats_api.py` | 2 | stats 聚合正确性（真实 PG 造数 + 清理） |
| `test_ingest_events_api.py` | 1 | SSE 广播流——**不用 TestClient**（会挂无限流/缓冲响应），改真实 uvicorn 子进程 + httpx 流 + SIGTERM 兜底 |

## 3. 前端测试（docker/frontend/src/__tests__/，17 文件约 78 用例）

框架 vitest（node 环境，无 jsdom），三种模式：

1. **纯函数单测**：状态机/工厂/工具函数，依赖全部注入
2. **SSR 模板渲染测试**：`renderToString(createSSRApp(Fixture))`，fixture 与生产模板同构——锁定「模板不解包 ref/对象」类 bug
3. **桩测试**：内存版 localStorage shim、`MockEventSource`、FakeMouseEvent/document stub

| 文件 | 用例 | 覆盖（含 bug 回归） |
|---|---|---|
| `askHistory.test.js` | 6 | `createHistoryActions`：删除确认/取消/删当前任务清空会话与 localStorage、newChat |
| `askHistoryWire.test.js` | 1 | 工厂可组装冒烟 |
| `askKnowledge.test.js` | 4 | `canSaveKnowledge` 判定 |
| `askSourceArea.test.js` | 12 | 来源区弹窗状态机 + **axios `.data` 解包回归** |
| `askSourcesTemplate.test.js` | 3 | 来源区模板装配（tables 缺失兜底 `—`） |
| `askStageTags.test.js` | 4 | **done 全 success（脉冲动画 bug 回归）**、failed 全 error、进行中分布、未知阶段 wait |
| `ingestUploadTemplate.test.js` | 1 | **连续选文件自动替换回归** |
| `markdown.test.js` | 7 | 渲染 + **XSS 安全（script 转义）** |
| `resizableTemplate.test.js` | 1 | **width ref 顶层解包回归（[object Object]px bug）** |
| `sidebarTemplate.test.js` | 1 | 折叠态侧边栏渲染 |
| `smoke.test.js` | 1 | 基础设施 |
| `stages.test.js` | 4 | 阶段定义完整性（9 入库态/7 问答态） |
| `tableRows.test.js` | 5 | rowsToObjects 转换 |
| `useDatasets.test.js` | 6 | 新旧格式兼容 + nameOf 回退 |
| `useIngestUpload.test.js` | 12 | 上传状态机 + queuePosition 队位 |
| `useResizable.test.js` | 5 | 拖拽/clamp/invert/监听清理 |
| `useTaskListLive.test.js` | 5 | SSE 事件刷新/onopen 重连/stop 幂等/失败保留旧数据 |

## 4. Skill 测试

- 入库 skill（93 用例）：parse_excel 结构解析、validate_logical 全部错误码、merge/render 产物结构、load_to_db 类型转换与行过滤、vectorize/upload、prompt 质量（`test_prompt_quality.py`）、jsonschema 模板（`test_schemas.py`）、e2e（fixtures/golden）
- 问答 skill：rag_pipeline 各阶段、rerank_client 双格式解析、vector_search（core/HTTP server）、实体闸门、quality_regression（MinIO/embedding 依赖）

## 5. 已知测试缺口（docs/missing-tests.md 记载，按优先级）

- **P0**：`_fix_loop` 完整路径集成测试（4 轮修正 + programmatic_fallback + opencode 兜底）；`_trigger_diagnose` HTTP mock 测试；修正 prompt 内容完整性测试
- **P1**：`build_entity_vocab` 单测、CTE SQL 检测（`_find_cte_end`/`validate_select_sql` WITH 分支）、`rrf_fusion`、`keyword_retrieve`（需 PG）、`filter_tables_for_schema`、Settings pydantic 校验
- **P2**：ask_service 惰性 patch 时序（import 不触发，run_ask 才触发）；Prompt JSON schema 与 jsonschema 模板交叉校验

## 6. 测试设计约定（代码注释沉淀）

1. **依赖注入优先**：composable/工厂全部支持注入（listFn/api/confirm/getState/setState），测试不碰真实网络
2. **SSR 而非 jsdom**：3 处模板级 bug 回归都靠 renderToString 抓住，浏览器环境反而难复现
3. **Redis 隔离**：统一 db15 + flushdb fixture，防止 daemon 线程僵尸任务跨测试污染
4. **集成测试标注真实依赖**：明确哪些用例需要真实 PG/MinIO，CI/本机按能力取舍
5. **import 顺序敏感**：`app.main` 导入即 `sys.path.insert(skill_search)`，测试文件注释强调顺序依赖
