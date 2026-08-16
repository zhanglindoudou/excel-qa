<template>
  <div class="page-root">
    <header class="page-header">
      <h1 class="page-title">数据入库</h1>
      <p class="page-subtitle">上传 Excel 文件，自动解析入库并构建知识索引</p>
    </header>

    <div class="page-body">
      <!-- Upload Card -->
      <div class="card" style="margin-bottom: var(--sp-6)">
        <div class="card-header">上传文件</div>
        <div class="card-body">
          <el-upload
            drag
            :auto-upload="false"
            :show-file-list="false"
            accept=".xlsx,.xls"
            :on-change="onFile"
            class="custom-upload"
          >
            <!-- upload-zone 内容保持不变 -->
            <div class="upload-zone">
              <div class="upload-icon">
                <svg width="40" height="40" viewBox="0 0 40 40" fill="none">
                  <rect x="4" y="4" width="32" height="32" rx="7" stroke="currentColor" stroke-width="1.8" stroke-dasharray="5 3"/>
                  <path d="M16 20l4-5 4 5" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
                  <path d="M20 15v12" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
                </svg>
              </div>
              <div class="upload-text">
                <span class="upload-primary">拖拽 .xlsx / .xls 文件到此处</span>
                <span class="upload-secondary">或点击选择文件</span>
              </div>
            </div>
          </el-upload>

          <!-- 自绘文件 chip: 选择新文件自动替换,无需先 X 掉旧文件 -->
          <div v-if="file" class="file-chip">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
              <path d="M3 2.5h6l3 3v8H3z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
              <path d="M9 2.5v3h3" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
            </svg>
            <span class="file-chip-name">{{ file.name }}</span>
            <span class="file-chip-size">{{ fmtSize(file.size) }}</span>
            <button class="file-chip-remove" aria-label="移除文件" @click="removeFile">×</button>
          </div>

          <el-form label-position="top" style="margin-top: var(--sp-5)">
            <el-form-item label="数据集名称（中文或英文均可）">
              <el-input
                v-model="dataset"
                placeholder="如：计算机周边设备销售 或 computer_peripherals_sales"
                size="large"
                class="custom-input"
              />
            </el-form-item>
          </el-form>

          <el-button
            type="primary"
            size="large"
            :disabled="!file || !dataset || submitting"
            @click="start"
            :loading="submitting"
            class="custom-btn-primary"
          >
            <span v-if="!submitting">开始入库</span>
            <span v-else>提交中…</span>
          </el-button>

          <template v-if="taskId">
            <div style="margin-top: var(--sp-5)">
              <el-alert
                v-if="status === 'queued'"
                type="info"
                :title="queuePos ? `已提交，排队中（第 ${queuePos} 位）` : '已提交，排队中'"
                :closable="false"
                show-icon
              />
              <el-alert
                v-else-if="status === 'success'"
                type="success"
                :title="`入库完成「${dataset}」`"
                :closable="false"
                show-icon
              />
              <el-alert
                v-else-if="status === 'error'"
                type="error"
                :title="error || '入库过程中出现异常'"
                :closable="false"
                show-icon
              />
            </div>
            <IngestProgress
              v-if="status === 'running'"
              :stage="stage"
              :failed-stage="failedStage"
              style="margin-top: var(--sp-5)"
            />
          </template>
        </div>
      </div>

      <!-- History Card -->
      <div class="card">
        <div class="card-header">
          <span>入库历史</span>
          <div class="hist-filters">
            <el-input
              v-model="histKeyword" placeholder="搜索数据集/文件/ID" clearable size="small"
              class="hist-filter-input" @input="onHistFilter"
            />
            <el-select v-model="histStatus" placeholder="状态" clearable size="small" class="hist-filter-select" @change="onHistFilter">
              <el-option :label="STATUS_LABELS.pending" value="pending" />
              <el-option :label="STATUS_LABELS.running" value="running" />
              <el-option :label="STATUS_LABELS.success" value="success" />
              <el-option :label="STATUS_LABELS.error" value="error" />
            </el-select>
            <el-select v-model="histActive" placeholder="是否失效" clearable size="small" class="hist-filter-select" @change="onHistFilter">
              <el-option label="有效" value="active" />
              <el-option label="已失效" value="inactive" />
            </el-select>
          </div>
          <el-button text size="small" @click="loadHistory" class="custom-btn-ghost">
            刷新
          </el-button>
        </div>
        <div class="card-body" style="padding: 0">
          <el-table
            :data="filteredHistory"
            stripe
            style="width: 100%"
            class="custom-table"
            empty-text=" "
            @expand-change="onExpand"
            row-key="task_id"
            :row-class-name="rowClass"
          >
            <el-table-column type="expand">
              <template #default="{ row }">
                <div class="expand-area" v-loading="row._loadingTables">
                  <template v-if="row._tablesError">
                    <el-alert type="warning" :title="row._tablesError" :closable="false" show-icon />
                  </template>
                  <template v-else-if="row._tables && row._tables.length">
                    <div class="tables-header">
                      <span class="tables-count">{{ row._tables.length }} 张表</span>
                      <span class="tables-hint">点击表名查看全部数据</span>
                    </div>
                    <div class="tables-grid">
                      <div
                        v-for="t in row._tables"
                        :key="t"
                        class="table-chip"
                        @click="viewTableData(row, t)"
                      >
                        <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
                          <rect x="1.5" y="1.5" width="11" height="11" rx="1.5" stroke="currentColor" stroke-width="1.2"/>
                          <path d="M1.5 5h11M5 1.5v11" stroke="currentColor" stroke-width="1.2"/>
                        </svg>
                        <span>{{ t }}</span>
                        <svg width="12" height="12" viewBox="0 0 12 12" fill="none" class="chip-arrow">
                          <path d="M4.5 2.5l3.5 3.5-3.5 3.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
                        </svg>
                      </div>
                    </div>
                  </template>
                  <div v-else-if="!row._loadingTables" class="empty-state" style="padding: var(--sp-4)">
                    <div class="empty-state-desc">该数据集暂无表</div>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="dataset" label="数据集" min-width="140" sortable>
              <template #default="{ row }">
                <span class="table-dataset">{{ row.dataset }}</span>
              </template>
            </el-table-column>
            <el-table-column label="是否失效" width="90" sortable :sort-method="sortByActive">
              <template #default="{ row }">
                <span class="tag-pill" :class="row._isActive === false ? 'tag-pill--error' : 'tag-pill--done'">
                  {{ row._isActive === false ? '已失效' : '有效' }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="失效原因" min-width="200">
              <template #default="{ row }">
                <span :title="row._inactiveReason">{{ row._inactiveReason || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="filename" label="源文件" min-width="160" sortable />
            <el-table-column label="阶段" width="110">
              <template #default="{ row }">
                <span v-if="row.status === 'running' && row.stage" class="stage-pill">{{ STAGE_LABELS[row.stage] || row.stage }}</span>
                <span v-else-if="row.status === 'pending'" class="stage-pill">排队中</span>
                <span v-else class="stage-idle">—</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <span
                  class="tag-pill"
                  :class="{
                    'tag-pill--done': row.status === 'success',
                    'tag-pill--error': row.status === 'error',
                    'tag-pill--active': row.status === 'running',
                    'tag-pill--wait': row.status && row.status !== 'success' && row.status !== 'error' && row.status !== 'running'
                  }"
                >{{ STATUS_LABELS[row.status] || row.status }}</span>
              </template>
            </el-table-column>
            <el-table-column label="修正轮次" width="100" sortable :sort-method="sortByRounds">
              <template #default="{ row }">{{ row.meta?.fix_rounds ?? 0 }}</template>
            </el-table-column>
            <el-table-column label="时间" width="170" sortable :sort-method="sortByTime">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="300">
              <template #default="{ row }">
                <el-button text type="primary" size="small"
                           :disabled="row.status === 'running' || !(row.dataset_id || row.dataset)"
                           @click="openSpec(row.dataset_id || row.dataset, row.dataset)">
                  说明书
                </el-button>
                <el-button text type="primary" size="small"
                           :disabled="row.status === 'running' || !(row.dataset_id || row.dataset)"
                           @click="openChunks(row.dataset_id || row.dataset, row.dataset)">
                  Chunk
                </el-button>
                <el-popconfirm
                  title="删除该数据集全部数据（PG 向量、MinIO、文件）？"
                  confirm-button-text="删除"
                  cancel-button-text="取消"
                  @confirm="removeTask(row)"
                >
                  <template #reference>
                    <el-button text type="danger" size="small" :disabled="row.status === 'running'">删除</el-button>
                  </template>
                </el-popconfirm>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="history.length === 0" class="empty-state">
            <div class="empty-state-icon">
              <svg width="48" height="48" viewBox="0 0 48 48" fill="none">
                <rect x="8" y="10" width="32" height="28" rx="4" stroke="currentColor" stroke-width="1.5"/>
                <path d="M16 24h16M16 30h10" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
              </svg>
            </div>
            <div class="empty-state-title">还没有入库记录</div>
            <div class="empty-state-desc">上传一份 Excel 文件开始使用，系统会自动完成解析与入库</div>
          </div>
        </div>
      </div>

      <!-- Data Preview Dialog -->
      <el-dialog
        v-model="dataDialog.visible"
        :title="dataDialog.title"
        width="80%"
        top="5vh"
        class="data-dialog"
        destroy-on-close
      >
        <div v-if="dataDialog.loading" class="empty-state" style="padding: var(--sp-12)">
          <div class="shimmer" style="width:200px; height:16px;"></div>
        </div>
        <div v-else-if="dataDialog.error">
          <el-alert type="error" :title="dataDialog.error" :closable="false" show-icon />
        </div>
        <div v-else>
          <div class="data-meta">
            <span>{{ dataDialog.total }} 行</span>
            <span>{{ dataDialog.columns?.length || 0 }} 列</span>
          </div>
          <el-table
            :data="dataDialog.rows"
            stripe
            border
            max-height="60vh"
            class="data-table"
            empty-text="无数据"
          >
            <el-table-column
              v-for="c in dataDialog.columns"
              :key="c"
              :prop="c"
              :label="c"
              show-overflow-tooltip
            />
          </el-table>
        </div>
      </el-dialog>

      <!-- 数据库说明书弹窗 -->
      <el-dialog v-model="specDialog.visible" :title="specDialog.title" width="720px" top="6vh">
        <div v-if="specDialog.loading" class="empty-state" style="padding: var(--sp-12)">
          加载中…
        </div>
        <div v-else-if="specDialog.error">
          <el-alert type="error" :title="specDialog.error" :closable="false" show-icon />
        </div>
        <div v-else class="spec-body">
          <MarkdownText :text="specDialog.spec" />
        </div>
      </el-dialog>

      <!-- Chunk 查看弹窗 -->
      <el-dialog v-model="chunkDialog.visible" :title="chunkDialog.title" width="720px" top="6vh">
        <div v-if="chunkDialog.loading" class="empty-state" style="padding: var(--sp-12)">
          加载中…
        </div>
        <div v-else-if="chunkDialog.error">
          <el-alert type="error" :title="chunkDialog.error" :closable="false" show-icon />
        </div>
        <div v-else-if="chunkDialog.chunks.length === 0" class="empty-state" style="padding: var(--sp-12)">
          暂无 Chunk
        </div>
        <div v-else class="chunk-list">
          <div v-for="c in chunkDialog.chunks" :key="c.topic" class="chunk-item">
            <div class="chunk-title">{{ c.topic }}<span class="chunk-count">（{{ (c['可回答问题'] || []).length }} 个可回答问题）</span></div>
            <div class="chunk-content">{{ c['内容'] }}</div>
            <div v-if="(c['可回答问题'] || []).length" class="chunk-qa">
              <span v-for="q in c['可回答问题']" :key="q" class="chunk-q">「{{ q }}」</span>
            </div>
          </div>
        </div>
      </el-dialog>
    </div>
  </div>
</template>

<script setup>
import { onMounted, onUnmounted, computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { datasetApi, ingestApi } from '../api'
import { filterHistory } from '../historyFilter'
import { useTaskListLive } from '../composables/useTaskListLive'
import { useIngestUpload, queuePosition } from '../composables/useIngestUpload'
import { STAGE_LABELS, STATUS_LABELS } from '../stages'
import IngestProgress from '../components/IngestProgress.vue'
import MarkdownText from '../components/MarkdownText.vue'

// SSE 实时刷新：listFn 复用 loadHistory（其 _tables 缓存逻辑保持不变）。
// 注意：组件已有 `async function start()`（上传流程，绑定 @click="start"），
// 故此处将 composable 返回的 start 重命名为 startLive，避免同名遮蔽/声明冲突。
const { refresh, start: startLive, stop } = useTaskListLive(loadHistory, ingestApi.listEvents)

function onVisibility() {
  if (document.visibilityState === 'visible') refresh()
}

// 上传文件选择 + 任务状态机: file/dataset/submitting/status/stage/error/taskId
const {
  file, dataset, submitting, status, stage, error, taskId,
  onNewFile, removeFile, onSubmitting, onSubmitted, onStage, onDone, resetForNextUpload,
} = useIngestUpload()

// 当前任务的 SSE/轮询句柄(setup 作用域): 提交新任务前必须关闭旧句柄,
// 否则旧任务的 SSE stage/done 事件与 5s 轮询回调会覆盖新任务的「排队中」状态
let currentEs = null
let currentPoll = null

const history = ref([])
const datasetMeta = ref({})
const failedStage = ref('')

// 历史列表过滤（关键字/状态/版本），filterHistory 为可测纯函数
const histKeyword = ref('')
const histStatus = ref('')
const histActive = ref('')
const filteredHistory = computed(() => filterHistory(history.value, {
  keyword: histKeyword.value,
  status: histStatus.value,
  active: histActive.value,
}))
function onHistFilter() { /* v-model 已驱动 computed，占位保持事件签名一致 */ }
function sortByActive(a, b) {
  return Number(a._isActive === false) - Number(b._isActive === false)
}
// 自定义模板列（无 prop）排序：修正轮次按 meta.fix_rounds、时间按 created_at 时间戳
function sortByRounds(a, b) {
  return (a.meta?.fix_rounds ?? 0) - (b.meta?.fix_rounds ?? 0)
}
function sortByTime(a, b) {
  return (a.created_at ?? 0) - (b.created_at ?? 0)
}
const lastActiveStage = ref('')

const queuePos = computed(() =>
  status.value === 'queued' ? queuePosition(history.value, taskId.value) : null,
)

const dataDialog = reactive({
  visible: false,
  title: '',
  columns: [],
  rows: [],
  total: 0,
  loading: false,
  error: '',
})

// 数据库说明书弹窗（spec API + MarkdownText 渲染）
const specDialog = reactive({ visible: false, title: '', loading: false, error: '', spec: '' })
async function openSpec(datasetId, name) {
  specDialog.visible = true
  specDialog.title = `数据库说明书 · ${name}`
  specDialog.loading = true
  specDialog.error = ''
  specDialog.spec = ''
  try {
    const { data: d } = await datasetApi.spec(datasetId)
    specDialog.spec = d.spec || '暂无说明书内容'
  } catch (e) {
    specDialog.error = e?.response?.data?.detail || '说明书加载失败'
  } finally {
    specDialog.loading = false
  }
}

// Chunk 查看弹窗（topic/内容/可回答问题）
const chunkDialog = reactive({ visible: false, title: '', loading: false, error: '', chunks: [] })
async function openChunks(datasetId, name) {
  chunkDialog.visible = true
  chunkDialog.title = `检索 Chunk · ${name}`
  chunkDialog.loading = true
  chunkDialog.error = ''
  chunkDialog.chunks = []
  try {
    const { data: d } = await datasetApi.chunks(datasetId)
    chunkDialog.chunks = d.chunks || []
  } catch (e) {
    chunkDialog.error = e?.response?.data?.detail || 'Chunk 加载失败'
  } finally {
    chunkDialog.loading = false
  }
}

function onFile(uploadFile) {
  onNewFile(uploadFile.raw)
}

function fmtSize(bytes) {
  if (bytes == null) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function fmtTime(ts) {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

async function start() {
  if (!file.value || !dataset.value || submitting.value) return
  // 关闭/清理上一次任务的 SSE 与轮询,防止其迟到回调覆盖新任务状态
  if (currentEs) currentEs.close()
  if (currentPoll) { clearInterval(currentPoll); currentPoll = null }
  onSubmitting()
  try {
    const { data } = await ingestApi.upload(file.value, dataset.value)
    const myTid = data.task_id
    onSubmitted(myTid)
    resetForNextUpload() // 清空文件,可继续选下一个排队
    const es = ingestApi.events(myTid)
    currentEs = es
    es.addEventListener('stage', (e) => {
      if (taskId.value !== myTid) return // 旧任务回调: 不覆盖新任务状态
      const d = JSON.parse(e.data)
      lastActiveStage.value = d.stage
      onStage({ stage: d.stage, status: d.status, error: d.error })
    })
    es.addEventListener('done', (e) => {
      finish(JSON.parse(e.data))
    })
    es.onerror = () => {
      console.warn('SSE 连接异常，启用轮询兜底')
    }
    const pollTimer = setInterval(async () => {
      if (taskId.value !== myTid) return
      try {
        const { data: rec } = await ingestApi.get(myTid)
        if (rec && taskId.value === myTid) { // await 期间可能已切换任务
          onStage({ stage: rec.stage, status: rec.status })
          if (rec.stage === 'done' || rec.stage === 'failed') finish(rec)
        }
      } catch (e) { /* 忽略 */ }
    }, 5000)
    currentPoll = pollTimer
    function finish(d) {
      if (taskId.value !== myTid) return
      if (d.status === 'error') {
        failedStage.value = d.stage === 'failed' ? lastActiveStage.value : d.stage
      }
      onDone({ status: d.status, stage: d.stage, error: d.error })
      if (currentPoll) { clearInterval(currentPoll); currentPoll = null }
      if (currentEs) { currentEs.close(); currentEs = null }
      loadHistory()
    }
  } catch (e) {
    // 同名版本校验 409：detail 为 {message, existing:{dataset_name,dataset_id,source_file}}
    const detail = e.response?.data?.detail
    if (e.response?.status === 409 && detail?.existing) {
      const ex = detail.existing
      const msg = `${detail.message || '相同文件已存在'}（数据集：${ex.dataset_name}，ID：${ex.dataset_id}，文件：${ex.source_file}）`
      ElMessage.warning(msg)
      onDone({ status: 'error', stage: '', error: msg })
    } else {
      ElMessage.error('上传失败: ' + e.message)
      onDone({ status: 'error', stage: '', error: e.message })
    }
  }
}

async function loadHistory() {
  const { data } = await ingestApi.list()
  // 数据集版本状态（is_active/失效原因/md5）：datasets API 返回，按 dataset_id 关联
  let metaMap = {}
  try {
    const { data: ds } = await datasetApi.list()
    metaMap = Object.fromEntries(
      (ds || []).map(d => [d.dataset_id, d]),
    )
  } catch (e) { /* 列表失败不影响历史展示 */ }
  datasetMeta.value = metaMap
  // 保留之前已加载的 _tables 数据（按 dataset_id 缓存——数据集名字可重复，不能按名字）
  const oldMap = Object.fromEntries(
    history.value.filter(h => h._tables).map(h => [h.dataset_id || h.task_id, h._tables]),
  )
  history.value = (data || []).map(h => {
    const key = h.dataset_id || h.task_id
    if (oldMap[key]) {
      h._tables = oldMap[key]
    }
    const meta = h.dataset_id ? metaMap[h.dataset_id] : null
    h._isActive = meta ? meta.is_active !== false : true
    h._inactiveReason = meta ? meta.inactive_reason : ''
    return h
  })
}

async function removeTask(row) {
  try {
    await ingestApi.remove(row.task_id)
    ElMessage.success(`已删除数据集「${row.dataset}」`)
    refresh()
  } catch (e) {
    ElMessage.error('删除失败: ' + (e.response?.data?.detail || e.message))
  }
}

function rowClass({ row }) {
  return row.status === 'running' ? 'row--running' : ''
}

async function onExpand(row, expandedRows) {
  // 判断是展开还是收起
  if (!expandedRows.some(r => r.task_id === row.task_id)) return
  if (row._tables !== undefined) return // 已加载过

  row._loadingTables = true
  try {
    // 表列表/数据预览用 dataset_id(uuid) 定位 schema；旧记录无 dataset_id 时回退名字
    const { data } = await datasetApi.tables(row.dataset_id || row.dataset)
    row._tables = data.tables || []
    if (data.error) row._tablesError = data.error
  } catch (e) {
    row._tablesError = '加载表列表失败: ' + e.message
    row._tables = []
  } finally {
    row._loadingTables = false
  }
}

async function viewTableData(row, tableName) {
  dataDialog.visible = true
  dataDialog.title = `${row.dataset} › ${tableName}`
  dataDialog.loading = true
  dataDialog.error = ''
  dataDialog.columns = []
  dataDialog.rows = []
  dataDialog.total = 0
  try {
    const { data } = await datasetApi.rows(row.dataset_id || row.dataset, tableName)
    dataDialog.columns = data.columns || []
    dataDialog.rows = (data.rows || []).map(r => {
      // 把数组 rows 转为对象（el-table 按 prop 取值）
      const obj = {}
      ;(data.columns || []).forEach((c, i) => { obj[c] = r[i] })
      return obj
    })
    dataDialog.total = data.total || 0
    if (data.error) dataDialog.error = data.error
  } catch (e) {
    dataDialog.error = '加载数据失败: ' + e.message
  } finally {
    dataDialog.loading = false
  }
}

onMounted(() => {
  startLive()  // start() 内部已调用 refresh()（即 loadHistory），不要重复调用
  document.addEventListener('visibilitychange', onVisibility)
})
onUnmounted(() => {
  stop()  // composable 内 onUnmounted 已调 stop，此处幂等可留可不留；组件负责移除 visibility 监听
  document.removeEventListener('visibilitychange', onVisibility)
})
</script>

<style scoped>
/* ── Upload ───────────────────────────────────── */

.custom-upload :deep(.el-upload) {
  width: 100%;
}

.custom-upload :deep(.el-upload-dragger) {
  width: 100%;
  min-height: 140px;
  border: 2px dashed var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-raised);
  transition: all var(--duration-normal) var(--ease-out);
  padding: var(--sp-8) var(--sp-6);
}

.custom-upload :deep(.el-upload-dragger:hover) {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.upload-zone {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-4);
}

.upload-icon {
  color: var(--muted-light);
  transition: color var(--duration-normal) var(--ease-out);
}

.custom-upload :deep(.el-upload-dragger):hover .upload-icon {
  color: var(--accent);
}

.upload-text {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-1);
}

.upload-primary {
  font-size: var(--text-base);
  font-weight: var(--weight-medium);
  color: var(--ink);
}

.upload-secondary {
  font-size: var(--text-sm);
  color: var(--muted-light);
}

/* ── Input ───────────────────────────────────── */

.custom-input :deep(.el-input__wrapper) {
  border-radius: var(--radius-sm);
  box-shadow: none;
  border: 1px solid var(--border);
  transition: all var(--duration-fast) var(--ease-out);
  background: var(--surface);
}

.custom-input :deep(.el-input__wrapper:hover) {
  border-color: var(--muted-light);
}

.custom-input :deep(.el-input__wrapper.is-focus) {
  border-color: var(--accent);
  box-shadow: var(--shadow-glow);
}

.custom-input :deep(.el-form-item__label) {
  font-weight: var(--weight-medium);
  font-size: var(--text-sm);
  color: var(--ink-soft);
}

/* ── Buttons ─────────────────────────────────── */

.custom-btn-primary {
  width: 100%;
  height: 44px;
  font-weight: var(--weight-semibold);
  font-size: var(--text-base);
  border-radius: var(--radius-sm);
  letter-spacing: var(--tracking-normal);
  transition: all var(--duration-normal) var(--ease-out);
}

.custom-btn-primary:not(:disabled):hover {
  transform: translateY(-1px);
  box-shadow: 0 4px 16px var(--accent-glow);
}

.custom-btn-primary:not(:disabled):active {
  transform: translateY(0);
}

.custom-btn-ghost {
  color: var(--muted);
  font-weight: var(--weight-medium);
}

.custom-btn-ghost:hover {
  color: var(--accent);
}

/* ── Table ──────────────────────────────────── */

.custom-table {
  --el-table-border-color: transparent;
  --el-table-header-bg-color: var(--surface-raised);
  --el-table-tr-bg-color: transparent;
  --el-table-row-hover-bg-color: var(--accent-soft);
}

.custom-table :deep(th.el-table__cell) {
  font-size: var(--text-xs);
  font-weight: var(--weight-semibold);
  color: var(--muted);
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.custom-table :deep(td.el-table__cell) {
  font-size: var(--text-sm);
}

.table-dataset {
  font-weight: var(--weight-medium);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--ink);
  background: var(--border-light);
  padding: 3px 8px;
  border-radius: var(--radius-xs);
}

/* ── Expand area ─────────────────────────────── */

.expand-area {
  padding: var(--sp-4) var(--sp-6) var(--sp-5);
  background: var(--stone);
  border-top: 1px solid var(--border-light);
}

.tables-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--sp-3);
}

.tables-count {
  font-size: var(--text-xs);
  font-weight: var(--weight-semibold);
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.tables-hint {
  font-size: var(--text-xs);
  color: var(--muted-light);
}

.tables-grid {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
}

.table-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: var(--text-sm);
  font-family: var(--font-mono);
  color: var(--ink-soft);
  cursor: pointer;
  transition: all var(--duration-fast) var(--ease-out);
  user-select: none;
}

.table-chip:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
  transform: translateY(-1px);
  box-shadow: var(--shadow-sm);
}

.table-chip:hover .chip-arrow {
  color: var(--accent);
  transform: translateX(2px);
}

.chip-arrow {
  color: var(--muted-light);
  transition: all var(--duration-fast) var(--ease-out);
}

/* ── Data dialog ─────────────────────────────── */

.data-meta {
  display: flex;
  gap: var(--sp-4);
  margin-bottom: var(--sp-4);
  font-size: var(--text-xs);
  font-family: var(--font-mono);
  color: var(--muted);
}

.data-meta span {
  background: var(--border-light);
  padding: 2px 8px;
  border-radius: var(--radius-xs);
}

.data-table {
  --el-table-border-color: var(--border-light);
  --el-table-header-bg-color: var(--stone-warm);
  font-size: var(--text-sm);
}

.data-table :deep(th.el-table__cell) {
  font-size: var(--text-xs);
  font-weight: var(--weight-semibold);
  color: var(--muted);
  letter-spacing: 0.03em;
}

.data-dialog :deep(.el-dialog__header) {
  border-bottom: 1px solid var(--border-light);
  padding: var(--sp-5) var(--sp-6);
}

.data-dialog :deep(.el-dialog__body) {
  padding: var(--sp-5) var(--sp-6);
}

/* ── Running row highlight & stage pill ─────── */

/* row-class-name 加在 el-table 内部渲染的 <tr> 上（无本组件 data-v 属性），须用 :deep；
   同时覆盖 td，避免 stripe 的行底色盖住高亮 */
:deep(.row--running),
:deep(.row--running td.el-table__cell) {
  background: var(--accent-soft) !important;
}

.stage-pill {
  font-size: var(--text-xs);
  font-weight: var(--weight-semibold);
  color: var(--accent);
  background: var(--accent-soft);
  padding: 2px 8px;
  border-radius: var(--radius-xs);
}

.stage-idle {
  color: var(--muted-light);
}

/* ── File chip ─────────────────────────────────── */

.file-chip {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin-top: var(--sp-4);
  padding: 8px 12px;
  background: var(--stone);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  color: var(--ink-soft);
}

.file-chip-name {
  font-size: var(--text-sm);
  font-weight: var(--weight-medium);
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 280px;
}

.file-chip-size {
  font-size: var(--text-xs);
  font-family: var(--font-mono);
  color: var(--muted-light);
}

.file-chip-remove {
  margin-left: auto;
  border: none;
  background: transparent;
  color: var(--muted-light);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: var(--radius-xs);
  transition: color var(--duration-fast) var(--ease-out);
}

.file-chip-remove:hover {
  color: var(--danger);
  background: var(--danger-soft, rgba(220, 60, 60, 0.1));
}

/* 说明书 / Chunk 弹窗 */
.spec-body {
  max-height: 65vh;
  overflow: auto;
  line-height: 1.7;
}

.chunk-list {
  max-height: 65vh;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.chunk-item {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: var(--sp-4);
}

.chunk-title {
  font-weight: var(--weight-bold);
  margin-bottom: var(--sp-2);
}

.chunk-count {
  font-weight: normal;
  color: var(--muted);
  font-size: var(--text-xs);
}

.chunk-content {
  color: var(--muted);
  font-size: var(--text-sm);
  white-space: pre-wrap;
}

.chunk-qa {
  margin-top: var(--sp-2);
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
}

.chunk-q {
  font-size: var(--text-xs);
  color: var(--accent);
  background: var(--accent-soft);
  border-radius: 4px;
  padding: 2px 8px;
}
</style>

<style scoped>
.hist-filters {
  display: flex;
  gap: var(--sp-2);
  margin-left: var(--sp-4);
  flex: 1;
  max-width: 560px;
}
.hist-filter-input { flex: 1; min-width: 160px; }
.hist-filter-select { width: 120px; }
</style>
