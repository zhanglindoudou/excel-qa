# 部署与运维

## 1. 服务拓扑

| 容器 | 镜像 | 端口 | 职责 |
|---|---|---|---|
| qa-backend | qa-backend:latest | 8082→8000 | FastAPI 编排服务 |
| qa-frontend | qa-frontend:latest | 8083→80 | Nginx + Vue3 SPA（`/api/` 反代 qa-backend） |
| qa-opencode | qa-opencode:latest | 4096 | OpenCode serve（入库修正兜底诊断，可选） |

外部依赖：PostgreSQL（pgvector 扩展）/ MinIO / Redis / LLM API / Embedding / Rerank。compose 网络为外部网络 `projects_app-network`（与 llama-router/wenshu-redis/wenshu-postgres/wenshu-minio 同网，容器名互通）。

## 2. 构建与启动

```bash
cd docker && bash build.sh        # 构建 qa-backend / qa-frontend / qa-opencode 三个镜像
docker compose up -d              # 启动（.env 可选，未提供用 compose 内默认值）
```

> ⚠️ 部署注意（README 记载）：
> 1. **镜像名须与部署 compose 一致**：仓库默认 `qa-*`，生产环境可能用 `docker-qa-*` 前缀，按实际环境 tag
> 2. **老库迁移**：`asset_chunk_vectors` 若建于本改动之前（无 `answer_sql`/`raw` 列），上线前先跑一次 `vectorize_chunks`（任意数据集）或手动执行幂等迁移：
>    ```sql
>    ALTER TABLE public.asset_chunk_vectors ADD COLUMN IF NOT EXISTS answer_sql TEXT;
>    ALTER TABLE public.asset_chunk_vectors ADD COLUMN IF NOT EXISTS raw JSONB;
>    ```
> 3. 问答/入库服务在 compose 内网互通，前端由外层 Nginx 反代

## 3. 环境变量全表

### 3.1 后端（qa-backend）

| 变量 | 默认 | 说明 |
|---|---|---|
| `WORK_DIR` | `/work` | 工作目录（上传文件/中间产物） |
| `ASSETS_DIR` | `/assets` | 知识资产目录（compose 挂载宿主机 `data/`） |
| `SKILL_OLD` | `/skills/excel-smart-qa` | 入库 skill 路径（compose 挂载 `.opencode/skills` 只读） |
| `SKILL_SEARCH` | `/skills/excel-smart-qa-search` | 问答 skill 路径 |
| `PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE` | `wenshu-postgres:5432` / wenshu / excel_qa | PostgreSQL（覆盖 skill config.json） |
| `PGMAINTENANCE_DB` | `postgres` | 维护库（自动建库用） |
| `REDIS_URL` | `redis://wenshu-redis:6379/1` | 任务存储与 SSE |
| `MINIO_ENDPOINT/ACCESS_KEY/SECRET_KEY/BUCKET` | `wenshu-minio:9000` / excel-assets | 资产对象存储 |
| `LLM_URL/MODEL/API_KEY` | `https://api.deepseek.com` / deepseek-chat | LLM（OpenAI 兼容） |
| `LLM_TEMPERATURE` | 0.2 | LLM 温度 |
| `LLM_MAX_TOKENS` | 16000 | 最大输出 token |
| `LLM_TIMEOUT` | 180 | 请求超时秒 |
| `LLM_NO_THINK` | true | 关闭 thinking 模式（省 token） |
| `EMBED_URL/MODEL/DIM` | `http://llama_embed:8006` / Qwen3-Embedding-0.6B-Q8_0 / 1024 | 向量化服务 |
| `RERANK_URL/MODEL/TOP_K` | `http://llama-router:8081` / bge-reranker-v2-m3-q8_0 / 1 | 重排序服务 |
| `OPENCODE_URL` | `http://qa-opencode:4096` | OpenCode 兜底诊断（未配置→修正超限直接抛错） |
| `OPENCODE_SERVER_PASSWORD` | 空 | OpenCode HTTP Basic Auth |
| `LOG_LEVEL` | info | debug/info/error（debug 全链路可观测） |
| `FIX_MAX_ROUNDS` | 3 | 校验修正最大轮次（1-10） |
| `MAX_QUERY_ROWS` | 500 | SQL 结果最大行数 |
| `TASK_STALE_SECONDS` | 1800 | 僵尸任务判定阈值（≥60s） |
| `LLM_RETRY_MODEL` | 空（同 LLM_MODEL） | 空结果重试专用模型 |

### 3.2 OpenCode（qa-opencode）

| 变量 | 说明 |
|---|---|
| `OPENAI_API_KEY` | = LLM_API_KEY（诊断用模型凭据） |
| `OPENAI_BASE_URL` | = LLM_URL |
| `OPENCODE_SERVER_PASSWORD` | 服务密码（启用 HTTP Basic Auth） |

### 3.3 优先级约定（全系统统一）

```
环境变量 > config.json（skill 根目录）> 内置默认值；空串视为未配置自动 fallback
```

## 4. 容器内运维

| 操作 | 命令 |
|---|---|
| 跑后端测试 | `docker exec qa-backend python -m pytest tests/ -v`（需 PG+Redis+MinIO） |
| 数据清理脚本 | `docker exec qa-backend python3 /app/scripts/cleanup_data.py --yes`（见 docker/backend/scripts/） |
| 查看日志 | `docker logs -f qa-backend`（stdout 输出，LOG_LEVEL 控制粒度） |
| 健康检查 | `curl http://localhost:8082/api/health` |

## 5. 日志排障速查

### 5.1 日志级别

- `LOG_LEVEL=debug`：子进程命令、校验输出、修正轮次、检索候选、LLM prompt/返回、SQL 执行全部可见
- `LOG_LEVEL=info`：阶段流转/成功失败/关键参数（默认）
- `LOG_LEVEL=error`：仅错误与异常（uvicorn.access 降噪）

### 5.2 问答链路关键日志

| 日志 | 级别 | 含义 |
|---|---|---|
| `问答开始 task=... dataset=... query=...` | info | 任务发起 |
| `候选[N] ... answer_sql=True` | debug | 检索命中人工知识 chunk |
| `命中人工知识 chunk（answer_sql 参考已注入 SQL 生成）` | info | 人工 chunk 命中标识 |
| `SQL 生成 prompt:` / `SQL 生成:` | debug/info | 完整提示词与生成的 SQL |
| `执行 SQL:` / `查询返回 rows=N` | debug | 执行明细 |
| `证据闸门: should_retry=... evidence_cols=...` | info | 空结果判定 |
| `问答完成 task=... answer=...` | info | 完成 |
| `知识已落库 topic=... dataset=... chunk_id=manual-qa` | info | 人工知识保存 |

### 5.3 入库链路关键日志

| 日志 | 含义 |
|---|---|
| `入库开始 task=... dataset_id=... dataset=... file=...` | 任务发起 |
| `阶段 parsing/analyzing1/... : ...` | 阶段流转 |
| `%s 第 %s/%s 轮校验失败：...` | 修正循环 |
| `chunks 纯净性容错：已程序化清理 schema 术语` | 程序化兜底 |
| `opencode 诊断: ...` | 深度诊断兜底 |
| `入库成功 ... 总耗时%.1fs` / `入库失败` | 终态 |
| `僵尸任务标记失败 ...` / `重启清扫：...` | 清扫命中 |
| `入库 worker 循环异常(1s 后重试)` | 队列自愈（Redis 抖动） |

## 6. 常见问题

| 现象 | 原因与处理 |
|---|---|
| 任务永远停在 pending/running | 进程被 kill/重启 → 重启清扫自动标记失败恢复可删除；或等 `TASK_STALE_SECONDS` 超时清扫 |
| 问答返回「未找到相关数据：查询未能执行」 | SQL 语法错误且修复重试失败；`LOG_LEVEL=debug` 看 `执行 SQL:` 与重试 prompt |
| 问答「未找到相关数据」但数据明明存在 | 检索未命中（embedding 区分度低可调 `retrieve_top5` 阈值）或证据闸门判定无证据；看 `证据闸门` 日志 |
| 入库校验反复失败直至修正超限 | 看 `校验报告-N.log` 错误码（清单见 ingest-pipeline.md §4/§6）；OPENCODE_URL 未配置时直接抛错 |
| SSE 连接频繁断 | 检查 Nginx `proxy_buffering off`（nginx.conf 已配）；空闲心跳 20s ping |
| 前端「0 行」/「暂无内容」 | 数据来源弹窗 axios 未解包（新代码已修复）；或 dataset_id 为空 |
| 删除数据集报 500「级联删除部分失败」 | PG/MinIO 部分清理失败，任务记录保留；排查后重试 |
| 上传拒绝「数据集名非法」 | 名称含 `/`、`..`、特殊字符；仅允许字母/数字/下划线/连字符/中文 |

## 7. 安全设计要点

- **SQL 只读硬闸门**：黑名单关键字/注释/多语句/注入模式（`validate_select_sql`）
- **路径穿越防护**：dataset_id 字符集白名单（`^[\w一-鿿-]+$`）+ 显式拒绝 `..`/`/`/`\`（spec API 与上传校验一致）
- **SQL 标识符注入防护**：建表列名仅中文/字母/数字/下划线（`_safe_identifier`）
- **前端 XSS 防护**：markdown-it `html:false` 不渲染原始 HTML
- **凭据不入库**：config.json / docker/.env 均在 .gitignore；密钥走环境变量
- 查询侧 `statement_timeout=30s` 防慢查询拖垮数据库
