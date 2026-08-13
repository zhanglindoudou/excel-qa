# Excel 上传排队 + 文件自动替换 + 折叠侧边栏设计

日期: 2026-08-13
状态: 已获用户批准

## 背景与需求

用户提出三项改动:

1. **上传排队处理**(后端): 上传第一个 Excel 后继续上传第二、第三个,任务排队,第一个处理完再处理第二个,依次串行执行,一次只处理一个入库任务。
2. **文件自动替换**(前端): 上传第二个 Excel 时,上传区下方的文件展示自动替换成新文件,无需先手动 X 掉上一个文件。
3. **折叠侧边栏样式**(前端): 侧边栏收起后按钮看起来像"左侧半个",视觉不佳,需修复。

要求以 SDD(子代理驱动开发)+ TDD(测试驱动)方式实施。

## 现状

- `POST /api/ingest`(`app/routers/ingest.py`): 创建任务(queued/pending)→ 直接起 daemon 线程执行 `run_ingest`,无队列,多任务并发。
- `TaskStore`(`app/task_store.py`): Redis 存储 + pub/sub SSE 广播;已有 pending/queued 状态;`sweep_stale`(30min)/`sweep_after_restart` 会把 in-flight 任务标记失败。
- 前端 `IngestPage.vue`: el-upload(drag, limit=1, auto-upload=false, v-model:file-list)+ on-exceed 替换逻辑。
- 前端 `App.vue`: 折叠态 56px 轨道,`.sidebar--collapsed .nav-item { justify-content: center; padding: 10px 0 }`,按钮仅 20px 宽。

## 已确认的根因(浏览器实测)

- **上传替换失败**: el-upload 内部 `useVModel(props, "fileList", { passive: true })` 不回同步父组件 v-model 的替换。`onExceed` 中 `fileList.value = [newest]` 不生效,实测列表变为 `test1.xlsx + test2.xlsx` 两条,必须手动移除旧文件。
- **折叠侧边栏**: 计算样式确认图标实际居中(x=18, 20px 宽),但 20px 按钮悬浮在 56px 轨道中,视觉上像"半个按钮"。
- **排队现状**: 每次上传直接开线程并发处理,无任何队列概念。

## 需求 1: 后端入库队列

### 方案

**Redis List + 单 daemon 工作线程**(推荐,与 TaskStore/SSE 的 Redis 架构一致;严格 FIFO;队列可检查;测试用 db 15 隔离)。

### 数据流

```
POST /api/ingest (改动)
  ├─ 校验(不变)
  ├─ store.create("ingest", dataset, filename, upload_path=path)  ← 新增 upload_path 字段
  ├─ 保存文件到 uploads/{tid}{ext}(不变)
  └─ RPUSH qa:ingest_queue {task_id}   ← 不再直接开线程;立即返回 {task_id}

IngestWorker(新文件 app/ingest_queue.py)
  ├─ daemon 线程,app 启动时启动(幂等守卫,防测试重复启动)
  ├─ 循环: LPOP(带超时)→ store.get(task_id)
  │    ├─ 任务不存在(已被删除)或 status != pending(已被清扫标记失败)→ 跳过
  │    └─ 有效 → asyncio.run(run_ingest(tid, dataset, upload_path, filename, store))
  ├─ 心跳: 每 60s 对 pending 的 ingest 任务 touch(仅更新 updated_at,不广播),
  │         防止排队任务等待 >30min 被 sweep_stale 误杀(3 文件 × 15min 可能踩到)
  └─ stop() 供测试关闭
```

### TaskStore 扩展

- `create()` 已支持任意 `**init` 字段,`upload_path` 无需改动签名。
- 新增 `touch(task_id)`: 仅更新 `updated_at`,不触发 SSE 广播。

### 行为矩阵

| 场景 | 行为 |
|---|---|
| 上传 3 个文件 | task1 running → task2/3 pending(排队);task1 done 后 task2 开始,严格串行 |
| 排队中删除任务 | 删除 API 已允许(pending 非 running);worker pop 时 get 不到 → 跳过 |
| 服务重启 | 启动清扫把 queued 任务标失败(现有行为);队列残留 id 被 worker 跳过 |
| 队列等待 >30min | 心跳 touch 保持 updated_at 新鲜,不被 sweep 误杀 |
| 问答(ask)任务 | 不受影响,保持并发 |

### 后端测试(TDD)

新建 `tests/test_ingest_queue.py`:
1. FIFO 顺序: 伪造 `run_ingest` 记录执行顺序,断言 = 上传顺序。
2. 严格串行: 伪造 run_ingest 记录时间窗,断言任意时刻最多 1 个任务 running。
3. 跳过逻辑: 排队任务被删除/被标记失败后,worker 跳过不执行。
4. 心跳: 排队任务长时间等待不被 sweep_stale 标记失败。
5. 上传 API: 上传 3 个文件,初始状态均为 pending/queued,文件已落盘。

测试注意事项:
- TestClient 不触发 startup,worker 需在测试中手动 start/stop。
- `run_ingest` 通过 monkeypatch `app.ingest_queue.run_ingest` 伪造。
- 现有 `test_ingest_events_api.py`(真实 uvicorn 子进程)需兼容: 启动后 worker 自动运行,不影响其断言。

## 需求 2: 上传文件自动替换

### 方案

```
el-upload 改造 (IngestPage.vue)
  ├─ :show-file-list="false"        ← 隐藏内置文件列表,X 按钮问题消失
  ├─ 去掉 :limit="1" 和 on-exceed   ← 每次选择都走 on-change,不再有 limit 拦截
  └─ on-change → 始终取最新文件写入自己的 file ref(替换,无需先删旧文件)

自绘文件 chip(上传区下方)
  ├─ 文件名 + 大小 + X(仍可显式移除)
  └─ 选择新文件 → 自动替换 chip(核心需求)

提交后: 清空 chip(保留数据集名),按钮立即解锁 → 可马上选择下一个文件继续排队
```

### 上传卡片状态机(满足"显示状态 + 队位")

```
Idle → 提交中(loading)→ 排队中(第 N 位)→ 正在入库…(stage 进度)→ 完成/失败 alert
       按钮解锁 ↑(提交成功即可继续传下一个)  └ 队位: 历史列表 created_at 更早的 pending 任务数 + 1
```

- 状态切换信号: 现有 per-task SSE + 5s 轮询兜底保持不变;SSE 首次 stage 事件 = 已开始处理。轮询兜底在现有"仅 done/failed 收尾"基础上,增加对 `status === 'running'` 的检测,使无 SSE 环境下也能从「排队中」切换到「正在入库…」。
- 历史表: 状态列 pending→「排队中」、running→「处理中」标签映射;阶段列 pending 时显示「排队中」pill。
- 队位随 SSE 全局事件刷新实时更新(useTaskListLive 已有此能力)。

### 前端测试(vitest, node 环境,沿用 composable + 纯函数模式)

1. `useIngestUpload` composable(node 直接测): 新文件替换旧文件、显式移除、提交后重置。
2. `queuePosition(tasks, taskId)` 纯函数: 队位计算正确(含边界: 自己、无 pending、乱序列表)。
3. SSR fixture 渲染: chip 文件名/排队状态文案。

## 需求 3: 折叠侧边栏样式

### 方案(用户选定"图标居中正方形按钮")

```css
.sidebar--collapsed .nav-item { width: 40px; height: 40px; padding: 0;
                                 justify-content: center; margin: 4px auto; }
.sidebar--collapsed .sidebar-nav { padding: 12px 8px; }
```

- 40px 正方形按钮居中,悬停/激活背景铺满按钮,悬停 tooltip 保留。
- 验证: Chrome CDP 截图前后对比(视觉验证,CSS 无法在 node 环境断言)。

### 前端测试

- SSR 结构测试: 折叠类名/结构存在(弱断言)。
- 截图视觉验证为主。

## 测试与验证总览

| 层 | 方式 | 范围 |
|---|---|---|
| 后端 | pytest(redis db 15 隔离)+ monkeypatch run_ingest | 队列 FIFO/串行/跳过/心跳/API |
| 前端逻辑 | vitest node 环境纯函数/composable | 替换逻辑/队位计算 |
| 前端渲染 | SSR fixture + Chrome CDP 截图 | chip 渲染/折叠样式视觉 |

## 实施顺序(SDD)

1. TDD 后端队列(测试先行 → IngestWorker → 接线 API)。
2. TDD 前端上传替换 + 状态机。
3. 前端侧边栏 CSS + 视觉验证。
4. 全量回归: 后端 pytest + 前端 vitest + 截图验证。
