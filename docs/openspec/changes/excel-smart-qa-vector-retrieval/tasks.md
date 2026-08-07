## 1. 依赖与配置

- [x] 1.1 requirements.txt 增加 psycopg、fastapi、uvicorn 依赖（embedding 调用复用现有 requests/urllib）
- [x] 1.2 向量化/检索共享配置模块：embed-url（默认 http://localhost:8006）、model（默认 gemma3:4b）、维度、相似度阈值、top-k、PostgreSQL 连接参数解析（CLI 参数优先，支持环境变量回退）

## 2. 向量化导入（D1/D2/D3）

- [x] 2.1 新增 scripts/vectorize_chunks.py：读取 data/knowledge-assets/<数据集名>/chunks/<topic>/chunk.json，调用 /v1/embeddings 向量化（主题+内容拼接）
- [x] 2.2 实现向量表建表：CREATE EXTENSION IF NOT EXISTS vector + asset_chunk_vectors 表（id/dataset_id/topic/chunk_id/content/embedding + 关联快照列 tables JSONB/files JSONB/source_excel TEXT），维度探测后固定，IF NOT EXISTS 幂等
- [x] 2.3 实现写入：按 dataset_id 先删后插，psycopg.extras.execute_values 批量插入，单事务，失败回滚
- [x] 2.4 补充向量化测试：单数据集成功写入/表不存在自动建表/重复执行幂等/服务不可用非零退出

## 3. 检索核心（D4）

- [x] 3.1 新增 scripts/vector_search_core.py：查询文本 → embedding → ORDER BY embedding <=> %s LIMIT k → 阈值过滤 → 组装结果（含相似度、数据集、主题、chunk 内容）
- [x] 3.2 实现回溯组装：优先读行内快照列（tables/files/source_excel）；快照为空时回退 JOIN asset_* 元数据表输出表名/MinIO 对象路径；均缺失时置空并标记 trace_available: false
- [x] 3.3 补充检索核心测试：中文查询命中/阈值过滤/无命中提示/回溯降级

## 4. CLI 检索入口

- [x] 4.1 新增 scripts/vector_search.py：CLI 参数 --query/--dataset/--top-k/--threshold/--embed-url/--model，复用检索核心，输出命中列表
- [x] 4.2 补充 CLI 测试：命中输出/服务或数据库不可用非零退出码与可读错误

## 5. HTTP 检索服务（D5）

- [x] 5.1 新增 scripts/vector_search_server.py：FastAPI + uvicorn，GET /search?q=&k=&threshold= 返回结构化 JSON，复用检索核心
- [x] 5.2 补充 HTTP 测试：服务启动后 /search 返回正确 JSON、关闭后端口释放（含 --host/--port 参数）

## 6. 文档与端到端验证

- [x] 6.1 SKILL.md 增加"向量检索阶段"说明（前置条件：embedding 服务、pgvector、materialize 关联关系可选）
- [x] 6.2 setup-guide.md 第 3 章更新为实际可用的向量化/检索说明（含端口、阈值、回溯、回滚方式）
- [x] 6.3 端到端验证：pipeline_mileage chunks 向量化入 pgvector → CLI 与 HTTP 双入口检索中文问题 → 命中结果含回溯信息
- [x] 6.4 运行既有测试套件确认无回归（SQLite 路径与流水线解析逻辑不受影响）
