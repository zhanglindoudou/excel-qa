# 前端架构

Vue 3（`<script setup>`）+ Vite 5 + Element Plus + Vue Router（hash 模式）+ markdown-it。SPA 经 Nginx 反代后端（见 [deployment.md](deployment.md)）。

## 1. 目录结构

```
docker/frontend/src/
  main.js                 # 入口：ElementPlus + router + 样式
  router.js               # / → /ingest；/ingest /ask /stats
  App.vue                 # 应用壳：侧边栏（可折叠）+ 主区域 + 路由过渡
  api.js                  # axios 实例 + ingest/ask/stats/dataset 四组 API 封装
  stages.js               # 阶段定义（入库 9 态 / 问答 7 态）+ computeStageTags 状态机
  tableRows.js            # rowsToObjects：数组的数组 → 对象数组
  markdown.js             # markdown-it 渲染（html:false，XSS 安全）
  views/
    IngestPage.vue        # 上传 + 入库历史（展开看表、说明书/Chunk 弹窗、删除）
    AskPage.vue           # 三栏：历史/对话/详情（流水线、SQL、结果、来源）
    StatsPage.vue         # 统计卡片 + 数据集明细 + 任务统计
  components/
    IngestProgress.vue    # 入库阶段竖向进度条（节点 + 连线状态）
    MarkdownText.vue      # Markdown 渲染组件（v-html + 样式作用域）
  composables/
    useDatasets.js        # 数据集列表 + uuid↔中文名映射
    useIngestUpload.js    # 上传任务状态机（纯状态）
    useResizable.js       # 面板拖拽调宽
    useTaskListLive.js    # 任务列表 SSE 实时刷新
  styles/
    variables.css         # 设计令牌（Design Tokens）+ Element Plus 主题覆写
    global.css            # 全局基础/页面/卡片/代码块/空态/动效
```

## 2. 页面与状态流

### 2.1 IngestPage（数据入库）

**上传区**：`useIngestUpload` 状态机 `idle → submitting → queued → running → success|error`，配套 stage/error/taskId/queuePos（`queuePosition`：早于自己的 pending 任务数 + 1，显示「排队中第 N 位」）。

**提交流程**（`start()`）：
1. 关闭上一个任务的 SSE/轮询句柄（`currentEs.close()` + `clearInterval`）——**防止旧任务迟到回调覆盖新任务状态**
2. `ingestApi.upload` → `onSubmitted(task_id)` → 立即 `resetForNextUpload`（清文件可继续排队）
3. 建立 SSE（`ingestApi.events(task_id)`），`stage` 事件里 `taskId.value !== myTid` 守卫丢弃旧回调
4. SSE 异常 → 5s 轮询兜底；`done` → 清句柄 + `loadHistory`

**历史列表**：`useTaskListLive(loadHistory, ingestApi.listEvents)`——SSE 全局流 `event: task` 任意任务变更刷新列表，`onopen` 也刷新（重连兜底）；`visibilitychange` 可见时刷新。行内 `_tables` 按 dataset_id 缓存（**数据集名可重复，不能按名字**），展开行懒加载表列表（`datasetApi.tables`），点表名弹窗看数据（`datasetApi.rows`）。

**操作列**：说明书 / Chunk 弹窗（`datasetApi.spec` / `datasetApi.chunks`，MarkdownText 渲染）；删除（`el-popconfirm` 确认 → `ingestApi.remove` → 刷新）。running 行禁用删除与查看。

**运行中高亮**：`row-class-name` 加 `row--running`，`:deep()` 覆盖 td 防止 stripe 盖住。

### 2.2 AskPage（智能问答）— 三栏布局

```
左侧栏（可拖宽 180-380px）：数据集下拉 + 历史问题列表
  │
中间：对话区（消息流 + 输入框）
  │
右侧栏（可拖宽 260-480px，invert）：处理流水线 + SQL 卡片（复制/存入知识库）+ 查询结果表 + 数据来源区
```

**发送流程**（`send()`）：
1. 消息入列、`askApi.ask` → 存 `lastTaskId` + localStorage `qa.last.task`
2. SSE `stage` 事件更新阶段标签；`done` → `finish(rec)`：artifacts 的 rows 经 `rowsToObjects` 转对象数组、渲染 Markdown 回答、`meta.no_data` 弹 info
3. SSE 异常 → 5s 轮询兜底（与 IngestPage 同模式）

**历史交互**：
- 点击历史项 → `applyRecord`（阶段 + 消息 + 来源区回填），`lastTaskId` 同步
- hover 删除（`createHistoryActions.deleteTask`：`ElMessageBox.confirm` → `askApi.remove` → **删的是当前任务则清空会话**并移除 localStorage）
- `+ 新建`（`newChat`）：清空会话（busy 时禁用——历史操作 busy 边界防护）
- **切窗/刷新恢复**（`restoreLastTask`）：读 `qa.last.task` 拉详情回填；**进行中任务续上 5s 轮询**（轮询覆盖视图时同步 `lastTaskId` 防保存目标错位竞态；404 → 停表）

**存入知识库**：`canSaveKnowledge(current)` = 有 SQL 且有 dataset_id → `askApi.saveKnowledge(lastTaskId)` → 「已存入知识库」。

**数据来源区**：数据集（uuid → `nameOf` 中文名）、主题、源文件、表名（`artifacts.tables`，点开弹窗看数据）、数据库说明书（`[查看]` 弹窗渲染 markdown）。

### 2.3 StatsPage（统计）

`statsApi.get` 一次拉全（overview 卡片 ×6 + 数据集明细 + 任务统计合并 ingest/ask），失败保持空统计。

## 3. 关键实现细节与踩坑记录（代码注释沉淀）

| 问题 | 解决方案 |
|---|---|
| 拖拽面板宽度失效（`[object Object]px`） | `useResizable` 返回的 `{width: Ref}` **必须解构到顶层**——模板中 `historyResize.width` 不会被自动解包（编译器只 unref 顶层绑定），SSR 回归测试锁定 |
| 问答完成但「完成」按钮持续闪烁 | `computeStageTags`：done 与最后标签 order 相等曾被算成 process；规则改为 done → 全部 success |
| 表数据弹窗「0 行」、说明书「暂无内容」 | axios 响应要解包 `.data`（`createAskSourceDialogs` 内 `.then(r => r.data)`），SSR/纯函数测试用 mock 真实验证 |
| 上传必须先 X 掉旧文件才能选新文件 | 自绘 file-chip：`onNewFile` 直接替换（on-change 覆盖），SSR fixture 回归测试 |
| 旧任务 SSE 回调覆盖新任务「排队中」 | 提交前关旧句柄 + 回调里 `taskId.value !== myTid` 守卫（ingest/ask 双处） |
| 轮询覆盖视图导致保存目标错位 | restoreLastTask 轮询回调同步 `lastTaskId` |
| 切窗后旧任务轮询泄漏 | onUnmounted/stop 幂等 + visibilitychange 刷新 |
| 历史删除后当前会话残留 | 删的是 `lastTaskId` 则清空会话 + localStorage |

## 4. composables 契约（供测试与复用）

- **useDatasets(listFn)**：`normalizeDatasets` 兼容新旧格式（新 `[{dataset_id,name,name_en}]` / 旧 `["name"]`）；`nameOf(uuid)` 未知回退原值
- **useIngestUpload()**：纯状态机无 HTTP/SSE（页面负责接线）；`onStage({stage,status?,error?})`、`onDone({status,stage,error?})`
- **useResizable({initial,min,max,invert,onPersist})**：`invert` 用于分割线在面板左侧（右栏）；拖拽中失焦（alt-tab）兜底解除；persist 回调
- **useTaskListLive(listFn, eventsFn)**：`event: task` + `onopen` 双刷新；`getCurrentInstance()` 守卫——非组件环境（vitest）不注册 onUnmounted

## 5. 阶段状态机（stages.js）

- **入库 STAGES**：parsing 结构解析 → analyzing1 业务分析 → validating1 逻辑校验 → analyzing2 深度建模 → validating2 一致性校验 → materializing 落地入库 → vectorizing 向量化 → done 就绪（+failed 失败），`IngestProgress` 节点态：success/process/error/wait + 连线态（line--done/active/idle）；failed 时 `failedStage` 精确定位失败节点（其余已完成标 success、未到标 wait）
- **问答 Q_STAGES**：rewriting 改写 → retrieving 检索 → reranking 精排 → generating_sql 生成SQL → executing_sql 执行 → summarizing 总结 → done 完成；`computeStageTags` 输出每步 success/process/wait/error（见上表）

## 6. 样式系统（Design Tokens）

- `variables.css` 定义全套令牌：色板（ink/stone/surface 中性系 + indigo-violet accent `#5B4FCF` + 语义 success/warning/danger + 4 个数据可视化色）、阴影（4 级）、圆角、字体（Inter + JetBrains Mono）、字号/行高/字重/字距、间距（4px 步进）、动效（ease 曲线 + 时长）
- **Element Plus 主题覆写**：`:root` 中把 `--el-color-primary` 等 30+ 个变量映射到设计令牌，组件风格统一
- `global.css`：reset、滚动条、focus 态、`prefers-reduced-motion` 降级、Vue 过渡（slide-up 弹簧）、页面布局（page-root/header/body）、card、code-block（SQL 角标）、empty-state、tag-pill、pulse-dot、shimmer
- 品牌名：Data Atelier（侧边栏 brand + 标题）

## 7. 数据流与 API 对应

| 前端数据 | API | 备注 |
|---|---|---|
| 数据集下拉 | `GET /api/datasets` | value=uuid, label=中文名 |
| 提交入库 | `POST /api/ingest` | FormData(file + dataset) |
| 入库进度 | `GET /api/ingest/{id}/events`（SSE）+ 5s 轮询兜底 | |
| 入库历史 | `GET /api/ingest/tasks` + `GET /api/ingest/events`（广播） | |
| 发起问答 | `POST /api/ask` | |
| 问答进度/结果 | `GET /api/ask/{id}/events`（SSE）+ 5s 轮询兜底 | done 事件带完整 artifacts |
| 历史问答 | `GET /api/ask/tasks` | |
| 保存知识 | `POST /api/ask/{id}/knowledge` | |
| 表数据弹窗 | `GET /api/datasets/{uuid}/tables[/{table}/rows]` | |
| 说明书/Chunk | `GET /api/datasets/{uuid}/spec` / `/chunks` | |
| 统计 | `GET /api/stats` | |

## 8. 构建与测试

- `npm run build`（vite build → dist）；`npm test`（vitest run，node 环境）
- 测试策略：**刻意不用 jsdom**，采用 SSR `renderToString(createSSRApp(Fixture))` 验证模板编译产物 + 纯函数单测（状态机/工厂）+ 内存桩（localStorage/EventSource/FakeMouseEvent）；详见 [testing.md](testing.md) §3
- vite dev：`/api` 代理到 `http://qa-backend:8000`
