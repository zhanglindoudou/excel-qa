# 数据集标识 uuid 化改造设计

日期: 2026-08-13
状态: 已获用户批准(3 个决策已确认)

## 背景与根因(实测证据)

用户连续上传同名数据集「十五五期间原油管网项目规划表」: 任务 8c51f1d73e88 上传后,删除同名旧 err 任务 42d27e240bd9,级联删除把 `/work/十五五期间原油管网项目规划表/` 目录整体删除,新任务随即 `analysis1.json 不存在` 失败(日志实证)。

**根因**: 「数据集名称」被当作程序标识。后台的临时目录、资产目录、PG schema、MinIO 前缀、chunk 的 dataset_id 全部以「名字」为 key——同名任务共享一切,删除旧任务会级联摧毁新任务的数据。名字只是给人看的,不该被程序使用。

## 目标

1. 上传时自动生成 `dataset_id`(uuid),后台一切程序操作使用 uuid
2. 「数据集名称」仅用于展示: 历史表、数据集列表、说明书内容、SQL 结果
3. 同名重新上传 = 全新 uuid,互不干扰;删除按 uuid,无级联误伤
4. SQL 中的 schema 为 uuid(如 `FROM "{uuid}".gas_demand_forecast`)

## 已确认决策

1. **旧数据集**: 删除后重新上传,改造只对新上传生效(不做旧数据兼容)
2. **展示名映射**: 存 PG `asset_datasets` 表(dataset_id=uuid, dataset_name=名字, 已有表结构);datasets API 改查 PG,不再遍历目录名
3. **前端下拉**: AskPage 数据集下拉 value=uuid、label=名字,直接传 uuid

## 核心设计

```
上传: 前端传 dataset(展示名)+ 文件
  → 后端生成 dataset_id = uuid4().hex[:16]
  → 任务记录: dataset=名字(展示), dataset_id=uuid(程序)
  → 流水线全部用 uuid:
      /work/{uuid}/         临时目录(解析/分析/校验产物)
      /assets/{uuid}/       资产目录(说明书/chunks/校验报告)
      PG schema {uuid}      materialize 建表
      MinIO {uuid}/         对象前缀
      chunk.dataset_id = uuid
      asset_datasets: dataset_id=uuid, dataset_name=名字, source_file=文件名
删除: 按任务记录 dataset_id(uuid)级联删除
问答: RAG 自动路由用 chunk.dataset_id(uuid);显式选择用前端传的 uuid
datasets API: 查 PG asset_datasets → [{dataset_id, name, name_en, source_file}]
```

### 展示名在产物中的保留(名字仍是人读信息)

- 说明书 `database-spec.md` 的「数据集 / Dataset」标题显示**展示名**
- `database_metadata.json` / `database_schema.json` 的 `database_name` 字段显示展示名
- assets-index.json 的「数据集」显示展示名
- 历史表、数据集列表、问答数据来源区显示展示名
- SQL 里的 schema 用 uuid(用户明确要求)

## 逐文件改动清单

### 后端 docker/backend

| 文件 | 改动 |
|---|---|
| `app/routers/ingest.py` | `create_ingest`: 生成 `dataset_id=uuid4().hex[:16]`;`store.create("ingest", dataset=名字, dataset_id=uuid, filename=...)`;校验保持(展示名合法性)。`delete_ingest`: 改用 `rec["dataset_id"]` 级联删除;兼容无 dataset_id 的旧记录(回退 dataset) |
| `app/ingest_service.py` | `run_ingest` 增加 `dataset_id` 参数(或从任务记录读): `work=/work/{uuid}`、`assets=/assets/{uuid}`;parse_excel `--name {uuid}` + 展示名另传;materialize/render 等脚本 `--name {uuid}`,展示名参数 `--dataset-name {名字}`(新增,渲染用);清理 `_cleanup_ingest_temp` 路径同步 |
| `app/routers/datasets.py` | `list`: 改查 PG asset_datasets(dataset_id, dataset_name, source_file),返回 `[{dataset_id, name, name_en}]`;`tables`/`rows`: 参数为 uuid schema,逻辑不变 |
| `app/ask_service.py` | artifacts 的 `dataset_id` = uuid;多数据集路径的 detected 为 uuid 列表;无逻辑大改 |
| `app/config.py` | 无改动(确认) |

### skill excel-smart-qa(.opencode/skills/excel-smart-qa/scripts/)

| 文件 | 改动 |
|---|---|
| `parse_excel.py` | `--name` 为标识(uuid);`--original-name` 已存在(文件名)——展示名传递需新增/复用参数,确认 parse_excel 输出结构里不依赖中文名做路径 |
| `materialize.py` | `dataset_id = args.dataset`(uuid,不再 normalize);PG schema/MinIO 前缀用 uuid;警告逻辑(has_cjk)删除或改为对展示名提示 |
| `save_relationships.py` | asset_datasets 写入 `dataset_id=uuid, dataset_name=展示名, source_file=文件名` |
| `render_assets.py` | `_render_database_spec_md`/`_render_database_schema`/`_render_index` 的 dataset_name 用展示名(说明书标题、datasets-mapping 查询、database_name 字段);`--name` 传 uuid |
| `validate_*.py` / `merge_analysis2.py` / `load_to_db.py` 等 | `--name` 透传 uuid,路径/schema 一致 |
| `db_utils.normalize_dataset_id` | 不再被 materialize/删除使用;保留函数(兼容旧引用),新代码不调用 |
| `prompts/*.md`(7 个模板)+ ingest_service 拼装点 | **双字段模型写入提示词**(用户明确要求): ① 凡涉及**查数据库/SQL/程序相关**一律用 **uuid**(schema 名=uuid);② 「数据集名称」字段填**中文名**(代码注入,禁止从路径猜);③ 映射由系统维护(uuid↔中文名一一对应存任务记录+asset_databases),LLM 不需自己建立对应。**路径占位 `work/<数据集名>/...`**: 核对每个拼装点(build_analysis_prompt/_build_fix_context 等),保证 LLM 看到的路径描述与实际 `work/{uuid}/...` 一致(模板保持符号化或注入真实路径)。**不改的**: chunks 实体名/主题拆分/修正策略/英文映射 |

### skill excel-smart-qa-search(.opencode/skills/excel-smart-qa-search/scripts/)

| 文件 | 改动 |
|---|---|
| `rag_pipeline.py` | 无逻辑改动(dataset_id 为抽象字段,chunk 数据一致即可);确认 `locate_spec` 的 MinIO 对象路径 `{bucket}/{dataset_id}/database-spec.md` 与入库落点一致(uuid) |

### 前端 docker/frontend

| 文件 | 改动 |
|---|---|
| `src/api.js` | `datasetApi.tables/rows` 参数为 dataset_id(uuid) |
| `src/views/IngestPage.vue` | 历史表「数据集」列显示名字(任务记录 dataset);展开表列表/数据预览用 `row.dataset_id`;上传后卡片显示名字 |
| `src/views/AskPage.vue` | 数据集下拉 value=uuid、label=名字(loadDatasets 解析新格式);数据来源区 dataset_id 显示名字(从数据集列表映射) |

## 兼容与注意

1. **旧任务记录**(Redis 无 dataset_id): worker/删除 API 兼容——`rec.get("dataset_id") or rec.get("dataset")`;旧数据已决定删除重传
2. **normalize_dataset_id 引用点清理**: 删除 API、materialize 不再调用;确认无其他引用(测试内引用同步处理)
3. **datasets API 新格式**: 前端 loadDatasets 已有新旧格式兼容逻辑,需扩展支持 `{dataset_id, name, name_en}` 格式
4. **数据集重名**: 上传同名不再报错(展示名可重复),每个任务独立 uuid;datasets 列表按 uuid 去重展示(同名多次上传显示多条?——设计: 列表按 asset_datasets 返回,同名多条并列,展示名相同但 uuid 不同,前端可加提示;或列表按名字去重取最新——**按 uuid 全列,名字相同并排,由用户区分**)
5. **uuid 长度**: `uuid4().hex[:16]`(16 字符,PG schema 长度无限制,可读性适中);任务记录/资产均用同一 uuid
6. **清理路径**: `_cleanup_ingest_temp` 的 work/assets/excel 路径用 uuid

## 测试策略

- **后端**: 
  - `test_ingest_queue.py`: 上传返回任务含 `dataset_id`(uuid 格式);worker 用 uuid 跑流水线
  - `test_ingest_delete_api.py`: 删除按 uuid 级联(目录/schema/MinIO/asset 记录);**同名两个任务互删不干扰(回归用户 bug 场景)**
  - `test_api.py`: 上传含 dataset_id;datasets 列表新格式
  - `test_ask_service.py`: schema=uuid 的 SQL 生成/执行路径
- **skill**: test_materialize.py(schema 用 uuid、asset_datasets 写入)、test_render_assets.py(说明书标题用展示名)、test_parse_excel.py(--name=uuid 路径)
- **回归**: 后端全量、skill 双套件、前端 vitest
- **手动验收**: 上传同名两个 Excel → 删除第一个 → 第二个正常完成;SQL 展示 `FROM "{uuid}".表`

## 部署

- 重建 `docker-qa-backend:latest` 镜像 + `docker-compose up -d qa-backend`(用户 compose,LOG_LEVEL=debug 保留)
- skill 改动走挂载,重启生效
- 旧 3 个数据集删除后重新上传(新逻辑入库)

## 实施顺序(建议任务划分)

1. 后端: 上传生成 uuid + 任务记录 + 删除按 uuid(核心,先落地防误删)
2. ingest_service 流水线 uuid 化(目录/脚本参数)
3. skill 脚本 uuid 化(materialize/save_relationships/render_assets 等)
4. datasets API + 前端(api.js/IngestPage/AskPage)
5. 测试对齐 + 全量回归 + 手动验收(同名删除场景)
