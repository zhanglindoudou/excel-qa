# 智能问数系统设计文档

- 日期：2026-08-08
- 状态：已确认基线（用户逐项确认）

## 1. 背景与目标

基于现有 excel-smart-qa（离线入库）与 excel-smart-qa-search（在线检索问答）两个 skill，结合 Docker 环境（MinIO、PostgreSQL/pgvector、projects-llama-router-1、projects-flm-embed-1、wenshu-redis），构建一套完整的智能问数系统。全部服务容器化。

现有 wenshu-backend / wenshu-frontend 容器停用；复用 wenshu-redis、MinIO、PostgreSQL、llama-router、flm-embed。

## 2. 总体架构

```
┌─────────────┐    HTTP/SSE    ┌──────────────────┐    ┌──────────────────┐
│ 前端容器     │ ─────────────▶ │ Python 后端容器    │ ─▶ │ opencode 容器     │
│ Vue3+EP     │ ◀───────────── │ FastAPI 外壳      │ ◀─ │ (审核/兜底/扩展)   │
│ Nginx 静态   │               │ 编排 skill 流程    │    │                  │
└─────────────┘               └────────┬─────────┘    └──────────────────┘
                                       │
        ┌──────────────┬───────────────┼────────────────┬──────────────┐
        ▼              ▼               ▼                ▼              ▼
   MinIO(docker)  PostgreSQL/pgv  llama-router-1   flm-embed-1   wenshu-redis
   excel-assets   excel_qa         (rerank:8081)   (embed:8006)  (任务状态/历史)
```

### 容器清单

| 容器 | 镜像/基础 | 职责 |
|---|---|---|
| `qa-frontend` | nginx + 静态构建产物 | 两个功能页，反代 /api 到后端 |
| `qa-backend` | python:3.12 + FastAPI | 入库/问答编排、任务状态、SSE、LLM 客户端 |
| `opencode` | node + opencode CLI + 两个 skill 挂载 | 入库后审核、异常兜底、未来扩展 |
| 复用 | wenshu-minio / wenshu-postgres / projects-llama-router-1 / projects-flm-embed-1 / wenshu-redis | 存储与模型服务 |

### 共享卷

- `qa_work`：后端与 opencode 共享 `work/`（入库中间产物、审核结果 audit.json）
- skill 目录：`.opencode/skills/` 以只读挂载进 opencode 容器（与后端共用同一份）

## 3. 入库链路（方案 B：后端编排 + LLM API）

### 设计基线（已确认）

- 主链路由后端直接执行，**skill 零改造**（prompts/templates/scripts 原样复用）
- LLM 分析步骤（分析1、分析2 四步）由后端调**可配置 LLM API**（`LLM_URL`/`LLM_MODEL`，默认 llama-router:8081 的 `Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M`，MoE 实测 0.7s 响应；不用 8000 的 qwen3.6-27B），低温度 + jsonschema/逻辑校验 + 修正循环（≤3 轮）兜底
- 每阶段状态写 Redis → 前端实时进度
- opencode 容器作为**第二执行引擎**：入库后异步审核（读共享卷资产 → 写 audit.json → 后端读取）、异常兜底（校验超限时 agent 诊断修复）

### 入库阶段与状态机

```
阶段              状态名              执行者
① 结构解析        parsing            后端脚本(parse_excel)
② 业务分析1       analyzing1         后端 + LLM API
③ 逻辑校验        validating1        后端脚本(validate_logical) + 修正循环
④ 分析2 四步      analyzing2         后端 + LLM API（structure/fields/schema/chunks 四步）
⑤ 一致性校验      validating2        后端脚本(validate_assets) + 修正循环
⑥ 落地入库        materializing      后端脚本(materialize：PG+MinIO+关联)
⑦ 向量化          vectorizing        后端脚本(vectorize_chunks)
⑧ 完成/失败       done / failed      后端
（可选）审核       auditing           opencode 容器（异步）
```

状态存储：Redis key `ingest:{task_id}`，字段含 stage、error、修正轮次、阶段耗时、报告路径。

### 汇总行/枚举/命名（已实现的 skill 增强，后端直接受益）

- load_to_db 剔除汇总行（合计/总计/Grand Total/—）
- parse_excel 输出完整枚举值（unique_count≤50）
- materialize 对非英文小写数据集名告警

## 4. 问答链路

### 设计基线（已确认）

- 后端后台线程/进程池执行 `rag_pipeline` 6 阶段纯函数（skill 零改造），task 状态存 Redis
- 前端 SSE 订阅状态实时流转；done 后返回 answer + sql + columns/rows + 来源
- LLM 调用（rewrite/generate_sql/summarize）走与入库相同的可配置 LLM 客户端
- 历史存 Redis（query/answer/sql/rows/时间/数据集），TTL 7 天，前端历史页拉取

### 阶段状态机

```
queued → rewriting → retrieving → reranking → generating_sql
      → executing_sql → summarizing → done | failed
```

### 数据集可选（自动路由，已确认）

- 用户可不选数据集：检索阶段**全库**（`search(dataset=None)` 原生支持），rerank 后以 best 的 dataset_id **锁定单一数据集**继续（spec/schema/SQL 执行）
- 选了数据集：限定检索（更快更准）
- 结果面板展示命中 dataset_id，前端数据集选择器含"自动"选项（默认）

### 无数据规则（已确认）

- 查询结果为空（rows 为空）或 SQL 执行失败时，**禁止调用 LLM 总结编造答案**，直接返回「未找到相关数据」（执行失败时附错误摘要），仅当确实查到数据时才走 summarize_answer
- 前端在 `meta.no_data=true` 时展示无数据提示而非答案

## 5. 前端设计（Vue3 + Element Plus）

### 技术栈

Vue 3 + Vite + Element Plus，静态构建产物由 nginx 容器托管；axios + EventSource(SSE)；无登录。

### 布局

左侧固定菜单（入库/问答两个入口）+ 主内容区；问答页三栏：左（菜单+数据集选择+历史）中（对话区）右（结果面板：状态/SQL/结果表/来源）。

### 入库页（Tab 切换）

1. **上传与入库**：拖拽上传（.xlsx/.xls ≤50MB）、数据集名（自动取文件名可改，提示英文小写规范）、开始按钮、阶段时间线进度面板（待执行/进行中/通过/失败/重试中 + 修正轮次 + 阶段耗时）、完成后处理/校验报告入口
2. **入库历史**：表格（数据集名/输入文件/状态/修正轮次/时间/操作），详情跳资产详情
3. **资产详情**：表清单、Chunk 数、报告内容、重新入库

### 问答页

- 对话流（问题+答案）；提交后状态徽章实时流转
- 右侧面板：阶段状态（SSE）、SQL 代码块（复制按钮）、查询结果表格（columns/rows）、数据来源（topic/dataset/source_excel）
- 左侧：数据集选择（含"自动"）、历史对话列表（点击回看）
- 单轮问答（多轮为未来扩展，见 §8）

## 6. 后端接口（初步）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | /api/ingest | 上传文件+数据集名 → 返回 ingest_task_id |
| GET | /api/ingest/{id} | 入库任务状态（轮询） |
| GET | /api/ingest/{id}/events | 入库状态 SSE |
| GET | /api/ingest/tasks | 入库历史列表 |
| POST | /api/ask | {query, dataset?} → 返回 task_id |
| GET | /api/ask/{id} | 问答任务状态/结果 |
| GET | /api/ask/{id}/events | 问答状态 SSE |
| GET | /api/ask/tasks | 问答历史列表 |
| GET | /api/datasets | 数据集列表（用于选择器/历史筛选） |

## 7. 错误处理与降级

- LLM 失败：rewrite/summarize 降级原文（skill 内置）；generate_sql 语义校验失败带原因重生成一次（skill 已实现）
- rerank 失败：降级向量 top-1（skill 内置）
- 检索 0 命中：返回明确错误 + 建议调整问题
- 入库校验超限（>3 轮）：任务 failed，转 opencode 兜底诊断；用户可查看错误清单
- 审核环节：audit.json 有严重问题时触发修复或标记人工介入

## 8. 未来扩展（本轮不实现）

- **多轮对话**：后端维护会话上下文（conversation_id），把历史问答注入 rewrite/generate_sql/summarize 提示词。当前为单轮
- opencode 对话式入库、报表型 Excel 预处理
- 问答历史落盘 PG 归档（Redis 7 天 TTL 之外）

## 9. 测试策略

- 后端：pytest 覆盖入库编排（mock LLM）、问答接口、SSE、自动路由（dataset=None）
- 前端：组件级冒烟（构建成功 + 页面可达）；E2E 用真实服务验证一个入库 + 一个问答
- 集成：docker compose 一键起，验证 MinIO/PG/redis/模型服务连通
