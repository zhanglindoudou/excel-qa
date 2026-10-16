# Excel 智能问数系统 — 技术文档

基于 LLM 的 Excel 数据智能问答平台：上传 Excel 自动完成入库（schema 分析、数据入库、向量化），随后用自然语言提问，系统自动生成 SQL 查询并给出业务化回答。

本目录为系统技术文档套件，覆盖架构、代码内部机制、API、数据模型、部署运维与测试。

## 文档索引

| 文档 | 内容 | 对应代码 |
|---|---|---|
| [PROJECT-STATUS.md](PROJECT-STATUS.md) | **项目实况看板（滚动更新）**：运行环境实测状态、最新测评分数与失败分布、已解决问题（MinIO 端点根治等）、当前 SQL 层问题、优化思路候选、待办风险、复现命令 | 全部 |
| [architecture.md](architecture.md) | 总体架构、组件关系、两条核心数据流、设计约束 | 全部 |
| [backend-api.md](backend-api.md) | 全部 REST API 端点、请求/响应格式、SSE 事件协议、错误语义 | `docker/backend/app/routers/*` |
| [backend-internals.md](backend-internals.md) | 任务存储（Redis）、SSE 双通道、入库串行队列、僵尸任务清扫、LLM 客户端、配置体系 | `docker/backend/app/*` |
| [ingest-pipeline.md](ingest-pipeline.md) | 入库 7 阶段流水线、校验错误码全集、修正循环与三级兜底、知识资产格式 | `docker/backend/app/ingest_service.py`、`.opencode/skills/excel-smart-qa/` |
| [ingest-full-reference.md](ingest-full-reference.md) | **入库全量参考手册**：逐阶段子进程 CLI/LLM 参数/错误码/常量速查表/目录布局/调试入口，新 session 无需通读代码 | 同上 + `docker/backend/app/{config,task_store,ingest_queue,llm_client}.py` |
| [qa-pipeline.md](qa-pipeline.md) | **问答全链路完整走查手册**（前端→后端编排→检索/SQL/执行/总结→任务存储→知识沉淀）：代码地图、时序图、各环节函数/常量/温度/降级、P1-8 错误路由重试、空结果证据闸门、测试与排障配方、已知局限清单 | `docker/frontend/src/*`、`docker/backend/app/*`、`.opencode/skills/excel-smart-qa-search/scripts/*` |
| [data-model.md](data-model.md) | PostgreSQL 表结构、Redis key 布局、MinIO 对象、磁盘目录布局、数据集双字段标识 | 全部 |
| [frontend.md](frontend.md) | 前端页面/组件/组合式函数/状态流转、设计令牌与样式系统 | `docker/frontend/src/*` |
| [deployment.md](deployment.md) | Docker 部署、环境变量全表、镜像构建、日志排障、数据清理 | `docker/*` |
| [testing.md](testing.md) | 三套测试体系（skill / backend / frontend）、运行方式、环境依赖 | `**/tests/` |
| [../diagrams/](../diagrams/README.md) | **交互式架构图**（Archify 生成）：技术架构 / 问答时序 / 数据血缘 / 问句流程，浏览器直接打开可交互、导出 PNG/SVG | 全部 |

## 快速导航

- **想了解整体怎么运转** → 先读 [architecture.md](architecture.md)
- **想知道现在做到哪、卡在哪、下一步做什么** → 先读 [PROJECT-STATUS.md](PROJECT-STATUS.md)
- **要对接/调试接口** → [backend-api.md](backend-api.md)
- **新 session 了解问答系统** → 先读 [qa-pipeline.md](qa-pipeline.md)（自包含：无需通读代码即掌握全链路）
- **新 session 了解入库管线 / 做入库优化** → 先读 [ingest-full-reference.md](ingest-full-reference.md)（自包含：CLI/参数/错误码/常量全量，含已讨论未实施的优化清单）
- **要排查问答/入库问题** → [qa-pipeline.md](qa-pipeline.md) / [ingest-pipeline.md](ingest-pipeline.md) + [deployment.md](deployment.md) 的日志排障
- **要改前端** → [frontend.md](frontend.md)
- **要跑测试** → [testing.md](testing.md)

## 版本基线

本套文档以仓库 `main` 分支 2026-08-15 状态（commit `99a168d` 起）为基线撰写。
