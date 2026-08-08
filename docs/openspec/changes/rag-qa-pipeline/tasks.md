## 1. 基础设施与配置

- [x] 1.1 config.example.json 增加 llm（url=http://localhost:8000/model=temperature）与 rerank（url=http://localhost:8081/model=bge-reranker-v2-m3-q8_0/top_k）段；db_utils.py 增加 llm_params/rerank_params 读取
- [x] 1.2 rerank_client.py：OpenAI 兼容 /rerank 调用（query + documents → scores 排序），失败抛可捕获异常

## 2. 流水线核心 rag_qa.py

- [x] 2.1 rewrite_query：LLM 改写（system prompt 保留业务语义），失败回退原始 query 并标记
- [x] 2.2 retrieve_top5：复用 vector_search_core.search（top_k=5）
- [x] 2.3 rerank_top1：rerank 可用时取 top-1，否则降级向量 top-1（标记 rerank_used）
- [x] 2.4 locate_spec：按命中 chunk 的关联说明书从资产目录读 database-spec.md
- [x] 2.5 generate_sql：LLM + 说明书生成 SQL；SELECT-only 校验（禁 DML/DDL）
- [x] 2.6 execute_query：在 excel_qa 库执行（超时+错误捕获），失败返回可理解错误
- [x] 2.7 summarize_answer：LLM 整理自然语言回答，附带支撑信息（topic/来源Excel/SQL/结果）
- [x] 2.8 rag_qa 主函数串联 + CLI 入口（--query/--dataset）

## 3. HTTP 端点

- [x] 3.1 vector_search_server.py 新增 /ask 端点（query/dataset → 问答结果 JSON）

## 4. 测试

- [x] 4.1 test_rag_qa.py：改写失败回退、rerank 降级、无命中提示、SQL 黑名单拒绝、执行错误回退（mock LLM/rerank/DB）
- [x] 4.2 test_rerank_client.py：正常排序、服务错误抛异常
- [ ] 4.3 既有测试回归（test_vector_search* 全绿）
