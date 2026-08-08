# RAG 问答端到端验证报告（rag-qa-pipeline 归档后补充验证）

- 日期: 2026-08-08
- 范围: `excel-smart-qa-search` skill 问答管线端到端实测
- 前置: rag-qa-pipeline change 已归档（commit 06080b6），本报告为归档后按用户要求补充的真实数据端到端验证

## 验证目标

1. 数据库说明书（database-spec.md）必须从 **MinIO** 读取（用户指正：chunk 的 files 字段记录的是 MinIO 对象路径，不是本地文件）
2. 用已入库的真实测试数据（`智能问数测试数据_随机`，15 chunks，800 笔订单）跑通全 6 阶段问答

## 验证环境

- PG: wenshu@127.0.0.1:5432/excel_qa，schema `智能问数测试数据_随机`（5 张表）
- MinIO: admin@127.0.0.1:9000，bucket `excel-assets`，对象 `智能问数测试数据_随机/database-spec.md`（12928B）存在；skill 本地 `data/` 目录不存在
- 服务在线: embedding :8006 (bge-m3) / LLM :8000 (qwen3:32b) / rerank :8081 (bge-reranker-v2-m3-q8_0)
- 配置: search skill 根目录新建 `config.json`（真实凭据；`load_config()` 读 skill 根目录，此前缺失）

## 修复的缺陷（E2E 暴露）

| # | 缺陷 | 现象 | 修复 |
|---|------|------|------|
| 1 | `locate_spec` 仅读本地 `data/` | 说明书永远找不到（本地无 data 目录） | 改为 MinIO 优先 `{bucket}/{dataset_id}/database-spec.md`，异常/空内容回退本地（前一轮已修） |
| 2 | 裸表名无 schema 限定 | LLM 生成 `FROM 订单事实表`，真实表在 dataset schema 下 → `UndefinedTable` | `generate_sql` 注入 schema 提示（`"schema"."表名"` 格式）；`execute_query` 新增 `tables/schema` 参数，执行前 `qualify_table_names` 兜底限定 |
| 3 | LLM 误用 Sheet 名当表名 | 说明书正文"订单明细（800 笔订单）"是 Sheet 名，LLM 生成 `FROM 订单明细` → `UndefinedTable` | `generate_sql` 新增 `tables` 参数，注入 chunk 可用表名清单（5 张表），强制只用清单内表名 |

## 端到端实测结果

### Q003「哪个地区的确认收入最高？」— 通过（stage=done, answer_ok=true）

```sql
SELECT "地区", SUM("确认收入") AS "确认收入"
FROM "智能问数测试数据_随机"."订单事实表"
GROUP BY "地区" ORDER BY "确认收入" DESC
```

- 西北 6065150.90 > 华中 5323941.70 > 西南 4157434.48 > 华南 3391518.77 > 华东 2054969.83 > 华北 1787034.50
- 说明书确从 MinIO 读取（本地无 data 目录，schema 限定与字段名均与说明书一致）

### Q009「战略客户确认收入及占比？」— 管线通过，暴露数据资产问题

- 管线正常跑完：SQL 正确 JOIN `订单事实表`×`客户维度表`、schema 限定正确、stage=done
- **答案数据错误**：战略客户确认收入 = 0
- **根因：说明书取值描述与真实数据不一致**
  - 说明书/metadata 写：`客户分级（战略/重点/普通/潜力）`（简写）
  - 数据库实际值：`战略客户/重点客户/普通客户/潜力客户`（13/11/22/4）
  - LLM 忠实按说明书生成 `WHERE c."客户等级" = '战略'` → 0 行命中
- 定性：旧 excel-smart-qa skill 生成说明书时的取值简写问题（chunk 文本中为完整"战略客户…四档"），**非问答管线缺陷**

## 测试与改动

- 全量单测: `pytest .opencode/skills/excel-smart-qa-search/tests/`（排除 test_quality_regression.py）→ **166 passed**
- 新增用例: `qualify_table_names` 4 个（裸表名限定/已限定跳过/字符串列名不受影响/空列表 noop）+ `execute_query` schema 限定执行 1 个；更新 `test_rag_qa.py` 2 处断言
- 改动文件:
  - `scripts/rag_pipeline.py`（`generate_sql` +schema/tables、`execute_query` +tables/schema、新增 `qualify_table_names`）
  - `scripts/rag_qa.py`、`scripts/vector_search_server.py`（all_tables 并集 + schema 传入）
  - `tests/test_rag_pipeline.py`、`tests/test_rag_qa.py`
  - `.opencode/skills/excel-smart-qa-search/config.json`（新建，真实凭据，未跟踪）

## 遗留问题（用户裁定：仅记录，暂不处理）

1. 说明书枚举取值简写（战略/重点/普通/潜力）与数据库全称（战略客户/重点客户/普通客户/潜力客户）不一致，导致枚举类过滤问题答案可能为 0——属旧 skill 说明书生成风格问题，修复对象在数据资产而非问答管线
2. search skill 根目录此前无 `config.json`（本次为验证新建本地凭据文件，未纳入 git）；换机部署需按 config.example.json 提供
