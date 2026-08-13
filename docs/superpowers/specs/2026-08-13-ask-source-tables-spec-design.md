# 问答数据来源区增强:表名 + 表数据预览 + 说明书查看

日期: 2026-08-13
状态: 已获用户批准(设计已确认,SDD 执行)

## 需求

问答页面最右侧「数据来源」区(现为: 数据集/主题/源文件)增强:
1. 增加**表名**展示
2. **点表名打开看表数据**(与入库页面展开表查看一致)
3. **数据库说明书可打开查看**(便于用户检查字段说明/枚举值/口径规则,判断是否需要优化)

用户已确认: 表数据与说明书均用**弹窗**展示,不跳新页面。

## 设计

### 后端(2 处)

**1. artifacts 增加 tables 字段**
- 位置: `docker/backend/app/ask_service.py`(单/多数据集路径)+ `rag_pipeline.py`
- 实现: SQL 执行成功后,从执行的 SQL 提取 FROM/JOIN 的表名(复用 `rag_pipeline._TABLE_REF_RE` 思路或简单正则),写入 `artifacts.tables = ["lng_import_forecast", ...]`
- 单数据集: 最终 artifacts 加 tables;多数据集: 每个 schema 结果记录 tables,最终合并(主 SQL 的表)
- 历史问答记录同样受益(artifacts 持久化)

**2. 说明书 API**
- 位置: `docker/backend/app/routers/datasets.py`
- 新增 `GET /api/datasets/{dataset_id}/spec` → 返回 `{"dataset_id", "name", "spec": "<database-spec.md 全文>"}`
- 读取: 优先 `/assets/{dataset_id}/database-spec.md`(本地资产目录),未找到回退 MinIO `{bucket}/{dataset_id}/database-spec.md`,均无 → 404
- dataset_id 为 uuid(新数据);旧数据集(中文名)也兼容(目录名=名字)

### 前端(AskPage.vue)

```
数据来源区(数据集/主题/源文件之后)增加:
├─ 表: lng_import_forecast(表名,可点击,多个用逗号分隔每个可点)
│    └─ 点击 → specDialog 弹窗(参照 IngestPage dataDialog 样式):
│         el-table 展示 datasetApi.rows(dataset_id, table) 数据
└─ 数据库说明书: [查看] 按钮
     └─ 点击 → specDialog 弹窗: MarkdownText 渲染 spec API 返回的 md 全文
```

- `current.tables`(artifacts.tables)驱动表行;`current.dataset_id`(uuid)驱动 rows/spec 请求
- 历史问答(viewHistory)同样生效(artifacts 里有 tables)

### 测试

- 后端: SQL 表名提取(单表/多表/JOIN)、spec API(存在/404/旧数据集)、ask 流程 artifacts 含 tables
- 前端: 数据来源区渲染表名(SSR 或逻辑测试)、specDialog 打开逻辑
- 回归: 后端全量、前端 vitest、build

## 部署

- 后端: 重建 docker-qa-backend 镜像 + compose up(与前端同批)
- 前端: 重建 docker-qa-frontend 镜像 + compose up
- 记忆教训: 前后端必须同批重建
