# 数据集标识 uuid 化 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 「数据集名称」仅用于展示,后台一切程序操作(目录/schema/MinIO/chunk/删除)改用上传时生成的 uuid;同名任务互不干扰,删除不再误伤。

**Architecture:** 上传时生成 `dataset_id=uuid4().hex[:16]`,任务记录存双字段(`dataset`=中文名展示,`dataset_id`=uuid 程序);流水线全链路用 uuid;展示名映射存 PG `asset_databases` 表;提示词写入双字段规则(数据库/程序用 uuid,名称字段用注入的中文名);datasets API 查 PG;前端下拉传 uuid。

**Tech Stack:** Python 3.12 / FastAPI / 两个 skill / Vue 3 / pytest / vitest。

## Global Constraints

- **后端测试命令**(从 `/data/excel-smart-qa/docker/backend`):
```bash
MINIO_IP=$(docker inspect my_minio --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa \
SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search \
PGHOST=localhost PGUSER=vector_admin PGPASSWORD='MySecurePassword123!' PGDATABASE=excel_qa \
MINIO_ENDPOINT=$MINIO_IP:9001 MINIO_ACCESS_KEY=superadmin MINIO_SECRET_KEY='137305zhang..' \
REDIS_URL=redis://localhost:6379/15 WORK_DIR=/tmp/qa_work ASSETS_DIR=/tmp/qa_assets \
PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/<文件> -q
```
- **skill 测试命令**(excel-smart-qa,干净 env):
```bash
cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa
env -u PGHOST -u PGUSER -u PGPASSWORD -u PGDATABASE -u MINIO_ENDPOINT -u MINIO_ACCESS_KEY \
  -u MINIO_SECRET_KEY -u REDIS_URL -u WORK_DIR -u ASSETS_DIR \
  PYTHONPATH=/data/excel-smart-qa/docker/backend/.pylib:. \
  /data/excel-smart-qa/docker/backend/.venv/bin/python -m pytest tests/test_<文件> -q
```
- **search skill 测试命令**:
```bash
cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa-search
PYTHONPATH=/data/excel-smart-qa/docker/backend/.pylib:. \
  /data/excel-smart-qa/docker/backend/.venv/bin/python -m pytest tests/test_rag_pipeline.py -q
```
- **前端测试**: `cd /data/excel-smart-qa/docker/frontend && npm test`
- **基线**(如实记录,不改断言): 后端 139/0、search skill 120/0、excel-smart-qa 183/9(9 个为 env/E2E/漂移)、前端 42/42
- **commit 信息**: 末尾带 `Co-Authored-By: Claude <noreply@anthropic.com>`
- **git add 纪律**: 只精确 add 本任务文件;`.opencode/skills/*` 在 git 管理内
- **双字段模型(用户明确要求,贯穿所有任务)**: 数据库/SQL/程序相关一律 uuid;「数据集名称」字段一律中文名(注入,禁止从路径推断);uuid↔中文名映射由系统维护(任务记录 + asset_databases 表)
- 不新增依赖;每个任务先红后绿再 commit

---

### Task 1: 后端核心 — 上传生成 uuid + 删除按 uuid

**Files:**
- Modify: `docker/backend/app/routers/ingest.py`
- Test: `docker/backend/tests/test_api.py`、`docker/backend/tests/test_ingest_delete_api.py`

**Interfaces:**
- Consumes: 现有 `store.create("ingest", dataset=..., filename=...)`、`store.get`
- Produces:
  - `create_ingest` 生成 `dataset_id = uuid.uuid4().hex[:16]`,任务记录含 `dataset`(中文名)+ `dataset_id`(uuid)
  - `delete_ingest` 按 `rec.get("dataset_id") or rec.get("dataset")` 级联删除(兼容旧记录)
- 中间状态说明: 本任务只落地「记录双字段 + 删除按 uuid」,流水线仍用 dataset 名(Task 2 接上)——删除按 uuid 后,同名任务删除已不再误伤目录(目录仍按名字,但删除只按本任务的 uuid 级联……注意: 此时目录还是名字,删除按 uuid 会删 `/work/{dataset}` 还是 `/work/{uuid}`?——**本任务删除仍删名字目录(Task 2 才改目录为 uuid)**,但删除前检查「该 dataset 是否被其他任务使用」?——不需要: Task 2 目录改 uuid 后天然隔离;本任务与 Task 2 必须**同一次发布**,中间态只存在于本地开发。因此本任务删除按 uuid 删**名字目录 + normalize schema**,Task 2 改为删 uuid 目录/schema——两次提交功能上都是"按本任务 dataset 删",同名任务删除仍会误伤直到 Task 2 落地。**为保持每个提交可用,Task 1 的删除逻辑改为「按 uuid 删 + 仅当无其他任务使用该 dataset 时才删目录/schema」**?——过度设计。**决定: Task 1+2 合并为一个提交(后端 uuid 化完整落地)**,避免中间态。见 Task 2 说明。

- [ ] **Step 1: 写失败测试**(合并任务,测试覆盖完整后端 uuid 化)

在 `tests/test_api.py` 追加:

```python
def test_ingest_creates_dataset_id(monkeypatch, tmp_path):
    """上传任务必须生成 uuid 格式的 dataset_id(16 位 hex)。"""
    from app import config
    monkeypatch.setattr(config.settings, "work_dir", str(tmp_path))
    r = _ingest_post("数据集A")
    assert r.status_code == 200
    tid = r.json()["task_id"]
    from app.task_store import TaskStore
    rec = TaskStore("redis://localhost:6379/15").get(tid)
    assert rec["dataset"] == "数据集A"
    assert re.fullmatch(r"[0-9a-f]{16}", rec["dataset_id"])
```

在 `tests/test_ingest_delete_api.py` 追加(用户 bug 回归):

```python
def test_delete_same_name_task_does_not_break_other(monkeypatch, tmp_path):
    """同名两个任务: 删除一个,另一个的任务记录/数据集不被级联误伤。"""
    # 造两个同名 dataset 的任务(一个 error 一个 pending),uuid 不同
    # 删除 error 的 → pending 的记录仍在、其 work/assets 目录仍在
    # 详细造数参照 _setup_test_dataset 模式,dataset 同名,dataset_id 不同
    ...
```

- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**(见 Task 2)
- [ ] **Step 4: 跑测试确认通过**
- [ ] **Step 5: 提交**(与 Task 2 合并)

---

### Task 2: ingest_service 流水线 uuid 化(与 Task 1 合并提交)

**Files:**
- Modify: `docker/backend/app/routers/ingest.py`(create/delete)
- Modify: `docker/backend/app/ingest_service.py`(run_ingest + 清理路径)
- Modify: `docker/backend/app/ingest_queue.py`(worker 传参)
- Test: 上述 + `tests/test_ingest_queue.py`、`tests/test_ingest_cleanup.py`

**Interfaces:**
- Consumes: Task 1 的任务记录 `dataset_id`
- Produces:
  - `run_ingest(task_id, dataset_id, dataset_name, excel_path, upload_name, store)`(签名变化,dataset 拆分)
  - `work=/work/{dataset_id}`、`assets=/assets/{dataset_id}`
  - 脚本调用: parse_excel `--name {dataset_id} --original-name {upload_name}`;materialize/render 等 `--name {dataset_id}` + 展示名参数(Task 3 接脚本侧,本任务先传 uuid 并确认脚本兼容——**注意脚本侧改动在 Task 3,本任务调用点先改,脚本必须已支持或同步改**——实际上 Task 2/3 有依赖: 脚本 `--name` 语义变 uuid 是 Task 3。**为保持每提交可测: Task 2 只改目录与传参(work/assets 用 uuid),`--name` 仍传 uuid;脚本 materialize 的 normalize(dataset_id) 会把 uuid normalize 成自身(小写 hex 无变化)→ 兼容!** normalize_dataset_id 对纯小写 hex 无操作,所以 Task 2 传 uuid 给脚本,脚本行为不变(仍产出 normalize 后的 uuid 作 schema)——**schema 自动变 uuid!** 唯一要同步的是 asset_databases 写入的 dataset_name(Task 3)。)
  - 删除: DROP SCHEMA {dataset_id}、MinIO {dataset_id}/、rmtree /work/{dataset_id}、/assets/{dataset_id}
- 展示名传递: 说明书中「数据集」标题仍用 dataset_name(Task 3 渲染侧)

- [ ] **Step 1-4: TDD 循环**(与 Task 1 一起)
- [ ] **Step 5: 提交**(合并 Task 1+2)

```bash
cd /data/excel-smart-qa
git add docker/backend/app/routers/ingest.py docker/backend/app/ingest_service.py \
        docker/backend/app/ingest_queue.py \
        docker/backend/tests/test_api.py docker/backend/tests/test_ingest_delete_api.py \
        docker/backend/tests/test_ingest_queue.py docker/backend/tests/test_ingest_cleanup.py
git commit -m "$(cat <<'EOF'
feat: 数据集标识uuid化 — 上传生成dataset_id,后台目录/schema/删除全用uuid

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 3: skill 脚本 uuid 化(asset_databases 写入 + 渲染展示名)

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/materialize.py`、`save_relationships.py`、`render_assets.py`
- Modify(透传确认): `parse_excel.py`、`validate_*.py`、`merge_analysis2.py`、`load_to_db.py`
- Test: `tests/test_materialize.py`、`tests/test_render_assets.py` 等

**Interfaces:**
- Consumes: Task 2 的 `--name {dataset_id}`;新参数 `--dataset-name {中文名}`(展示名,render_assets/save_relationships 需要)
- Produces:
  - `materialize.py`: `dataset_id = args.dataset`(uuid,不再 normalize;纯小写 hex normalize 恒等,删除 has_cjk 警告逻辑)
  - `save_relationships.py`: asset_databases 写 `dataset_id=uuid, dataset_name=中文名, source_file=文件名`
  - `render_assets.py`: `--name {uuid}`(路径/schema/MinIO/chunk dataset_id),`--dataset-name {中文名}`(说明书标题「数据集」、database_name 字段、datasets-mapping 查询)
  - `assets-index.json` / chunks 的 dataset_id = uuid
- 展示名从哪来: ingest_service 调用 render_assets/save_relationships 时传 `--dataset-name {dataset_name}`(任务记录 dataset)

- [ ] **Step 1: 写失败测试**

`tests/test_materialize.py` / `tests/test_render_assets.py` 更新:
1. materialize: 传 `--name 3f9a8fe712c24e79`(uuid)→ PG schema 名 = uuid;不输出 has_cjk 警告
2. save_relationships: asset_databases 写入 dataset_id=uuid + dataset_name=中文名
3. render_assets: `--name uuid --dataset-name 中文名` → 说明书「数据集 / Dataset」标题为中文名、database_name=中文名、chunk 的 dataset_id=uuid

- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**(按上述原则;脚本入口参数以实际代码为准,实现者先读脚本 main/入口)
- [ ] **Step 4: 跑测试确认通过**(目标文件全绿;全量 183/9 基线不新增)
- [ ] **Step 5: 提交**

---

### Task 4: 提示词层 — 双字段规则 + 路径占位对齐

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/prompts/*.md`(分析1、分析2 及 part 提示词)
- Modify: `docker/backend/app/ingest_service.py`(拼装点: 展示名注入)
- Test: `tests/test_ingest_service.py`(prompt 内容断言)、skill 测试

**Interfaces:**
- Consumes: Task 2 的 dataset_name 可用
- Produces: 提示词规则(用户明确要求):
  - **双字段模型**: 查数据库/SQL/程序相关一律 uuid;「数据集名称」字段填中文名(代码注入,禁止从路径推断);映射由系统维护
  - **路径占位对齐**: `work/<数据集名>/...` 拼装后与实际 `work/{uuid}/...` 一致(模板符号化或注入真实路径)
  - 说明书「数据集」字段: 中文名(LLM 填写,代码注入上下文)

- [ ] **Step 1: 写失败测试**

`tests/test_ingest_service.py` 追加:

```python
def test_prompts_contain_dual_field_rule():
    """提示词必须包含双字段规则: 数据库用uuid,数据集名称字段用中文名。"""
    # 检查分析2/分析1 提示词(经 ingest_service 拼装后)含:
    # 「uuid」「数据集名称」相关规则文本(具体断言按实现后的规则文本)
    ...
```

- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**(提示词加规则段落 + 拼装点注入展示名;`work/<数据集名>` 占位核对)
- [ ] **Step 4: 跑测试确认通过**
- [ ] **Step 5: 提交**

---

### Task 5: datasets API + 前端 + search skill 查询侧 normalize 清理

**Files:**
- Modify: `docker/backend/app/routers/datasets.py`
- Modify: `docker/frontend/src/api.js`、`src/views/IngestPage.vue`、`src/views/AskPage.vue`
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/rag_qa.py`、`vector_search_core.py`、`vector_search_server.py`(审查发现的计划缺口: 查询侧 3 处 `normalize_dataset_id` 必须清理——写入侧已全用 uuid,查询侧还 normalize 会导致数字开头 uuid 检索 0 命中)
- Test: 后端 `tests/test_api.py`(datasets 新格式)、search skill 测试、前端 vitest(有则加)

**Files:**
- Modify: `docker/backend/app/routers/datasets.py`
- Modify: `docker/frontend/src/api.js`、`src/views/IngestPage.vue`、`src/views/AskPage.vue`
- Test: 后端 `tests/test_api.py`(datasets 新格式)、前端 vitest(有则加)

**Interfaces:**
- Consumes: asset_databases 表(dataset_id, dataset_name, source_file)
- Produces:
  - `GET /api/datasets` → 查 PG asset_databases → `[{dataset_id, name, name_en, source_file}]`(说明书存在性可从 MinIO/目录确认,保持旧字段 name_en)
  - `GET /api/datasets/{dataset_id}/tables`、`/rows`: 参数为 uuid schema(逻辑不变)
  - 前端: loadDatasets 解析新格式(value=dataset_id, label=name);IngestPage 历史行展示 dataset(名字),展开用 row.dataset_id;AskPage 下拉 value=uuid;数据来源区名字映射

- [ ] **Step 1: 写失败测试**(后端 datasets API 返回含 dataset_id;前端 SSR/逻辑测试有则加)
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现**
- [ ] **Step 4: 跑测试确认通过**(后端 test_api、前端 npm test)
- [ ] **Step 5: 提交**

---

### Task 6: 全量回归 + 手动验收

**Files:** 无代码改动

- [ ] **Step 1**: 后端全量(基线 139/0 + 新测试)、skill 双套件、前端 npm test + build
- [ ] **Step 2**: 手动验收脚本(控制者/实现者执行):
  1. 上传同名 Excel 两次(如「测试数据集」×2)→ 两个任务,dataset_id 不同
  2. 删除第一个(含运行中场景)→ 第二个任务正常完成,目录/schema 完好
  3. 检查 PG: schema 名为 uuid;asset_databases 有 dataset_id=uuid + dataset_name=中文名
  4. 检查说明书: 「数据集」标题为中文名;chunk dataset_id=uuid
  5. 问答: 问数据 → SQL 里 `FROM "{uuid}".表`;数据来源区显示中文名
  6. 数据集列表: 返回 [{dataset_id, name}]
- [ ] **Step 3**: 汇总验证结论,失败项如实说明

---

## Self-Review 记录

- **Spec 覆盖**: 双字段模型(Task 2/4)、删除按 uuid 与同名回归(Task 1/2)、asset_databases 映射(Task 3/5)、datasets API(Task 5)、前端下拉 uuid(Task 5)、提示词层(Task 4)、旧数据重传(Task 6 验收)、部署(提交后重建镜像)
- **占位符**: 无 TBD;每个任务含 TDD 步骤与验收;测试代码的具体断言以实现者对照实际代码为准(标注了「具体断言按实现后的规则文本」处为可调整项,非占位)
- **类型一致性**: `run_ingest(task_id, dataset_id, dataset_name, excel_path, upload_name, store)` 在 Task 2 定义、worker 调用一致;`--dataset-name` 参数在 Task 3 脚本侧、Task 2 调用侧一致;datasets API 新格式在 Task 5 后端/前端一致
- **已知风险**: Task 1+2 合并提交避免中间态;Task 2 传 uuid 给脚本依赖 normalize 恒等(纯小写 hex)——实现者需验证 `normalize_dataset_id` 对 uuid 确实恒等,否则调整
