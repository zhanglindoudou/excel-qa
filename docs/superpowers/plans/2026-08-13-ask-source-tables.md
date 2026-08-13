# 问答数据来源区增强 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 问答页数据来源区增加表名(点击看数据)+ 数据库说明书查看(弹窗)。

**Architecture:** 后端把执行的 SQL 的表名写入 artifacts.tables;新增 `GET /api/datasets/{dataset_id}/spec` 返回说明书全文;前端 AskPage 数据来源区加表名行与说明书入口,弹窗展示(表数据复用 datasetApi.rows,说明书用 MarkdownText 渲染)。

**Tech Stack:** FastAPI / Vue 3 / Element Plus / pytest / vitest。

## Global Constraints

- 测试命令(后端完整 env、前端 `cd /data/excel-smart-qa/docker/frontend && npm test`)见此前计划 Global Constraints
- 基线: 后端 147/0、excel-smart-qa 186/9、search skill 196/12/5、前端 48/48——不得新增失败
- commit 信息末尾带 `Co-Authored-By: Claude <noreply@anthropic.com>`;只精确 add 本任务文件
- 不新增依赖;每个任务先红后绿再 commit

---

### Task 1: 后端 — artifacts.tables + 说明书 API

**Files:**
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`(表名提取 helper)
- Modify: `docker/backend/app/ask_service.py`(artifacts 写 tables)
- Modify: `docker/backend/app/routers/datasets.py`(spec API)
- Test: search skill `tests/test_rag_pipeline.py`、后端 `tests/test_ask_service.py`、`tests/test_api.py`

**Interfaces:**
- Produces:
  - `rag_pipeline.extract_table_names(sql: str) -> list[str]`(复用/参考 `_TABLE_REF_RE`,返回去重表名,去 schema 前缀)
  - `GET /api/datasets/{dataset_id}/spec` → `{"dataset_id", "name", "spec"}`;404 时 `{"detail": "说明书不存在"}`

- [ ] **Step 1: 写失败测试**

`tests/test_rag_pipeline.py` 追加:

```python
def test_extract_table_names():
    sql = 'SELECT * FROM "3f9a8fe712c24e79"."lng_import_forecast" a JOIN "3f9a8fe712c24e79"."station" b ON a.id=b.id'
    assert rag_pipeline.extract_table_names(sql) == ["lng_import_forecast", "station"]
```

`tests/test_ask_service.py` 追加: 单数据集成功路径的最终 artifacts 含 `tables`(mock execute_query 后断言);`tests/test_api.py` 追加: spec API 返回 md 文本(在 tmp_path 造 `database-spec.md` 并 monkeypatch assets_dir)。

- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**
  - rag_pipeline: `extract_table_names(sql)` — 基于 `_TABLE_REF_RE` 提取裸表名(去引号),去重保序
  - ask_service: 单数据集路径 SQL 执行成功后 `tables = rag_pipeline.extract_table_names(sql)`,写入最终 artifacts(以及 0 行路径?——0 行也记录 tables 便于展示;重试后 sql 替换则用最终 sql);多数据集路径: 每个 schema 的 result 记 tables,最终用主 SQL 的 tables
  - datasets.py: spec API(读 /assets/{dataset_id}/database-spec.md,回退 MinIO `{bucket}/{dataset_id}/database-spec.md` 用 minio_params;均无 → 404)
- [ ] **Step 4: 跑测试确认通过**(基线不新增失败)
- [ ] **Step 5: 提交**

---

### Task 2: 前端 AskPage — 数据来源区 + 两个弹窗

**Files:**
- Modify: `docker/frontend/src/views/AskPage.vue`
- Test: `docker/frontend/src/__tests__/`(SSR/逻辑测试,参照现有模式)

**Interfaces:**
- Consumes: `current.tables`(Task 1)、`GET /api/datasets/{id}/spec`、`datasetApi.rows(id, table)`、MarkdownText 组件
- Produces: 数据来源区「表」行(点击弹窗看数据)+「数据库说明书 [查看]」入口(点击弹窗看 md)

- [ ] **Step 1: 写失败测试**

SSR 测试(参照 ingestUploadTemplate 模式): fixture 渲染含 `tables` 时显示表名;或逻辑测试(数据来源区数据装配函数)。

- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**
  - api.js 加 `datasetApi.spec(id)` → `http.get('/datasets/${id}/spec')`
  - AskPage: 数据来源区加「表」source-item(表名,点击打开表数据弹窗;多表并列);加「数据库说明书」行(查看按钮,点击打开说明书弹窗)
  - 表数据弹窗: 参照 IngestPage dataDialog(loading/error/el-table/columns 处理,rows 数组转对象)
  - 说明书弹窗: 加载 spec → `<MarkdownText :text="spec" />` 渲染
  - viewHistory 同样生效(current.tables)
- [ ] **Step 4: 跑测试确认通过**(npm test 全绿)
- [ ] **Step 5: 提交**

---

### Task 3: 全量回归 + 部署

**Files:** 无代码改动

- [ ] **Step 1**: 后端全量(147/0 基线)、前端 npm test(48/48)、build
- [ ] **Step 2**: 前后端镜像同批重建 + compose up(教训: 必须同批)
- [ ] **Step 3**: 手动验收: 问一个问题 → 数据来源区见表名 → 点表看数据 → 看说明书 → 历史问答同样可用
- [ ] **Step 4**: 汇总验证结论

---

## Self-Review 记录

- Spec 覆盖: tables 提取(Task 1)、spec API(Task 1)、前端展示+弹窗(Task 2)、回归+部署(Task 3)
- 占位符: 无 TBD;测试代码以实际代码为准(标注可调整处)
- 类型一致性: `extract_table_names(sql) -> list[str]`、spec API 返回结构前后端一致;`current.tables`/`current.dataset_id` 在 AskPage 模板与脚本一致
