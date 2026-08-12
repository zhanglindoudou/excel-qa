# 临时数据清理 / 任务级联删除 / 可拖拽布局 / 统计页面 设计文档

- 日期：2026-08-13
- 状态：已批准
- 执行方式：spec → plan → SDD/TDD

## 1. 背景与目标

四个需求：
1. **临时数据清理**：入库成功/失败后 /work、/assets、uploads 的临时数据管理（现状：从不清理）
2. **任务删除**：入库历史支持删除，级联删除数据集全部数据（PG schema+向量、MinIO、asset 记录、目录、任务记录）
3. **可拖拽布局**：问答页三栏分隔线可拖拽；最左侧菜单可收缩为小图标按钮
4. **统计页面**：新增 /stats 页面，简单列表统计

## 2. 需求 1：临时数据清理

### 现状（已核实）
- `ingest_service.run_ingest` 无任何清理逻辑；/work 中间产物、uploads 文件、/assets 渲染产物均永久保留

### 行为定义

| 场景 | 清理内容 | 保留 |
|---|---|---|
| 入库**成功** | `/work/{dataset}/` 中间产物（分析 JSON 等）、`/work/uploads/{task_id}.{ext}` 上传文件 | /assets/{dataset}（数据集列表展示来源，必须保留）、MinIO（数据本体） |
| 入库**失败** | `/work/{dataset}/`、`/assets/{dataset}/`（不完整资产，避免半成品数据集出现在列表） | `/work/uploads/{task_id}.{ext}` 原始 excel（供将来重试，本次不做重试按钮） |

### 实现
- 位置：`ingest_service.run_ingest` 收尾（finally 分支按 status 清理）
- 路径安全：dataset 已被 routers/ingest.py 校验（`^[\w一-鿿-]+$`，无路径字符）；路径用 `os.path.join(settings.work_dir, dataset)` 构造
- 目录不存在时静默跳过（`shutil.rmtree(ignore_errors=True)`）

## 3. 需求 2：任务删除（级联）

### 后端
- `TaskStore.delete(task_id)`：删除 data_key + task_index_key（新接口）
- `DELETE /api/ingest/{task_id}`：
  1. 任务不存在 → 404
  2. 取 `dataset`（任务记录的 dataset 字段）
  3. PG：`DROP SCHEMA IF EXISTS {dataset} CASCADE`（Identifier 引用）+ `DELETE FROM asset_* WHERE dataset_id=...`（asset_datasets/tables/files/chunks/chunk_vectors）
  4. MinIO：删除 `excel-assets` 中 `{dataset}/` 前缀全部对象
  5. 目录：`/work/{dataset}`、`/assets/{dataset}`（rmtree ignore_errors）
  6. `TaskStore.delete(task_id)`
  7. 返回 204
- 幂等：各步 IF EXISTS / 空删安全；重复删除已删数据集的任务记录 → 404

### 前端
- `api.js`：`ingestApi.remove(task_id)`
- IngestPage 历史表格加"操作"列（删除按钮 + `el-popconfirm` 二次确认）
- 删除成功 → 刷新列表（复用 useTaskListLive 的 refresh）

## 4. 需求 3：可拖拽布局

### App.vue 左侧菜单收缩
- 现状：sidebar 含"数据入库""智能问答"两个导航项（需求 4 会增加"统计"）
- 收缩：折叠按钮切换 `collapsed` 状态；收缩后 sidebar 变窄（~56px），显示**小图标按钮**（每个导航一个 icon，点击跳转）；展开恢复完整菜单
- 状态持久化 localStorage（`qa.sidebar.collapsed`）

### AskPage 三栏拖拽
- 历史列表 | 对话 | 附属信息：两处分隔线（历史↔对话、对话↔附属）可拖拽调整宽度
- 宽度限制：历史列表 180-380px、附属信息 260-480px；对话区自适应剩余
- 宽度持久化 localStorage（`qa.pane.history`、`qa.pane.detail`）
- 实现：通用 composable `useResizable`（mousedown/mousemove/mouseup + min/max + 持久化回调），vitest 可测（mock 鼠标事件）

### 明确不做
- IngestPage 单列布局不改；统计页面是单列页面不拖拽

## 5. 需求 4：统计页面（简单列表统计）

### 后端 `GET /api/stats`（新 router `app/routers/stats.py`）
返回：
```json
{
  "overview": {"datasets": 3, "tables": 5, "rows": 1200, "ingest_success": 2, "ingest_failed": 1, "ask_count": 8},
  "datasets": [
    {"dataset_id": "...", "dataset_name": "...", "source_file": "...", "table_count": 2, "row_count": 300}
  ]
}
```
- 数据集统计：`asset_datasets` LEFT JOIN `asset_tables` 聚合（GROUP BY dataset_id）
- 任务统计：TaskStore.list("ingest") / list("ask") 聚合（Redis 近 7 天记录）

### 前端
- 新路由 `/stats` + `StatsPage.vue`：概览卡片（数据集数/总表数/总行数/任务数）+ 数据集明细表 + 入库/问答任务统计表
- App.vue 菜单加"统计"导航项（收缩态对应小图标按钮）

## 6. 测试策略（TDD）

| 层 | 测试 |
|---|---|
| 后端 | TaskStore.delete 删除 key；DELETE /api/ingest/{id} 级联（真实 PG/MinIO/目录——用测试数据集验证后清理）；stats 端点聚合正确性；run_ingest 清理逻辑（成功/失败路径） |
| 前端 | useResizable 拖拽逻辑（mousedown→move→宽度变化→up 停止/持久化）；Api 方法存在性；StatsPage 渲染（可选） |

## 7. 明确不做（YAGNI）
- 失败任务的"重试"按钮（本次只保留原始 excel）
- 统计图表（确认简单列表）
- 拖拽持久化的防抖/多端同步
- ask 任务删除

## 8. 验收标准
1. 入库成功：/work 与 uploads 无残留；失败：/work 与 /assets 无该数据集残留、uploads 保留原始文件
2. 删除任务：PG schema/向量、MinIO 对象、目录、任务记录全部消失；二次确认生效
3. 三栏可拖拽（宽度限制与记忆生效）；菜单收缩后显示小图标按钮且可展开
4. /stats 页面数据与库内实际一致
5. 全部测试通过（后端 pytest + 前端 vitest）
