---
comet_change: rag-qa-pipeline
role: technical-design
canonical_spec: openspec
archived-with: 2026-08-08-rag-qa-pipeline
status: final
---

# RAG 问答流水线深度技术设计

## 1. 背景与目标

excel-smart-qa-search 目前只有纯向量检索（embedding → pgvector top-k），返回 chunk 片段而非最终答案。本设计实现完整问答流水线：用户自然语言问题 → LLM 改写 → embedding → pgvector 检索 top-5 → rerank 取 top-1 → LLM + 数据库说明书生成 SQL → PostgreSQL 执行 → LLM 整理自然语言回答。

目标：端到端问答能力、全套降级策略（任一环节失败不静默）、任务状态机保留中间产物（为前端页面展示流水线进度做准备）、零新依赖。

## 2. 架构总览

四层结构：Skill（AI 助手说明书）→ Python 脚本（功能实现）→ HTTP 服务（FastAPI 网络接口）→ 前端（将来调接口）。本次 change 作用于第 2 层（新增脚本）与第 3 层（扩展 server 端点）。

## 3. 数据流与阶段状态机

```
用户问题 (query, dataset?)
  → 1. rewrite_query   (stage: rewriting)    产物: rewritten_query, rewrite_ok
  → 2. retrieve_top5   (stage: retrieving)   产物: candidates[5]
  → 3. rerank_top1     (stage: reranking)    产物: best, rerank_used
  → 4. generate_sql    (stage: generating_sql) 产物: sql
  → 5. execute_query   (stage: executing_sql)  产物: columns, rows
  → 6. summarize_answer(stage: summarizing)  产物: answer, answer_ok
  → done | failed
```

状态机：`queued → rewriting → retrieving → reranking → generating_sql → executing_sql → summarizing → done | failed`

任务记录结构（内存 dict）：
```python
{
  "task_id": "...", "stage": "...", "created_at": "...", "updated_at": "...",
  "artifacts": {
    "original_query", "rewritten_query", "candidates": [...], "best": {...},
    "sql", "columns", "rows", "answer", "source_excel", "topic"
  },
  "meta": {"rewrite_ok": bool, "rerank_used": bool, "answer_ok": bool, "error": str|None}
}
```

## 4. 模块划分

| 文件 | 类型 | 职责 |
|---|---|---|
| `scripts/rag_pipeline.py` | 新增 | 6 阶段纯业务流水线 + 状态机驱动；依赖 db_utils/rerank_client；无 HTTP/argparse |
| `scripts/rag_task_store.py` | 新增 | 内存任务表：stage/artifacts/meta、线程锁、30 分钟过期清理 |
| `scripts/rerank_client.py` | 新增 | rerank(query, docs) → [(index, score)] 排序，失败抛 RuntimeError |
| `scripts/rag_qa.py` | 新增 | CLI 壳：--query/--dataset，同步直出 |
| `scripts/db_utils.py` | 修改 | 新增 call_chat()/llm_params()/rerank_params() |
| `scripts/vector_search_server.py` | 修改 | POST /ask + GET /ask/result |
| `config.example.json` | 修改 | 新增 llm/rerank 段 |

## 5. 关键技术决策

### 5.1 LLM 客户端 call_chat（urllib 风格，零新依赖）
```python
def call_chat(messages, url=None, model=None, temperature=0.3,
              max_tokens=2000, timeout=120) -> str:
```
- 服务：llama.cpp :8000，OpenAI 兼容 /v1/chat/completions
- 响应取 choices[0].message.content；跳过 reasoning_content（qwen 思考模式）
- 三用途（改写/SQL/整理）共用 call_chat，差异在 system prompt 模板

### 5.2 rerank 客户端
- llama-router :8081 POST /rerank，模型 bge-reranker-v2-m3-q8_0（preset 已启用 reranking，实测排序正确）
- query 用改写后的问题，documents 为 top-5 的 content
- 失败自动降级向量 top-1，标记 rerank_used=false

### 5.3 SQL 安全校验 validate_select_sql
- 白名单：去除首尾空白/注释后必须以 SELECT 开头
- 黑名单关键字（单词边界）：DROP|INSERT|UPDATE|DELETE|ALTER|TRUNCATE|CREATE|GRANT|COPY|VACUUM
- 禁多语句（除末尾外分号）、禁 -- 与 /* */ 注释、禁 INTO OUTFILE/pg_sleep/information_schema
- 执行：statement_timeout=30s，行数上限 200

### 5.4 异步任务执行（HTTP）
- ThreadPoolExecutor（max_workers 可配）+ 内存任务表
- POST /ask {query, dataset?} → {task_id}；GET /ask/result?task_id= → {stage, status, artifacts/result, error}
- 30 分钟无轮询自动清理
- CLI 路径为同步直出，不经 HTTP

### 5.5 说明书定位
- 命中 chunk 的关联说明书字段（database-spec.md）→ 从对应数据集资产目录读取
- 全量注入 SQL 生成 prompt（约 5KB，token 可控）

## 6. 降级矩阵

| 环节 | 失败行为 | 标记 |
|---|---|---|
| rewrite | 用原始问题继续 | rewrite_ok=false |
| retrieve | 0 命中 → failed，提示无法回答 | error=无相关命中 |
| rerank | 用向量 top-1 继续 | rerank_used=false |
| generate_sql | SQL 空/校验不过 → failed，附说明书 | error=SQL 生成失败 |
| execute | 查询报错 → failed，附 SQL 与错误 | error=查询执行失败 |
| summarize | 返回结构化 rows+SQL | answer_ok=false |

## 7. 测试策略

**单测（mock 外部依赖）**：
- test_rag_pipeline：降级矩阵全覆盖 + 正常路径
- test_rerank_client：正常排序、HTTP 错误、超时
- test_rag_task_store：状态机流转、过期清理、并发锁
- test_validate_select_sql：合法 SELECT 通过；DROP/多语句/注释注入/敏感表全拒

**集成验证**：真实服务跑「哪个地区销售额最高」→ rerank 命中「地区经营对比」→ SQL 生成 → 查询 → 回答数字一致。

## 8. 风险与缓解

- LLM 生成 SQL 可能非法/慢查询 → SELECT-only 校验 + 30s 超时 + 错误回退
- llama.cpp 慢生成（30-90s）→ 异步模式 + timeout=120s + mtp 加速
- 内存任务表重启丢失 → 单机场景可接受，页面展示足够
- 同义词/方言歧义 → 改写环节 + 说明书用户说法映射
