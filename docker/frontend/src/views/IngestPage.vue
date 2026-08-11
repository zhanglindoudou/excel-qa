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
            :limit="1"
            accept=".xlsx,.xls"
            v-model:file-list="fileList"
            :on-change="onFile"
            :on-exceed="onExceed"
            class="custom-upload"
          >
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
            :disabled="!file || !dataset || running"
            @click="start"
            :loading="running"
            class="custom-btn-primary"
          >
            <span v-if="!running">开始入库</span>
            <span v-else>正在入库…</span>
          </el-button>

          <template v-if="taskId">
            <div style="margin-top: var(--sp-5)">
              <el-alert
                v-if="status === 'success'"
                type="success"
                title="入库完成"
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
          <el-button text size="small" @click="loadHistory" class="custom-btn-ghost">
            刷新
          </el-button>
        </div>
        <div class="card-body" style="padding: 0">
          <el-table
            :data="history"
            stripe
            style="width: 100%"
            class="custom-table"
            empty-text=" "
            @expand-change="onExpand"
            row-key="task_id"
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
            <el-table-column prop="dataset" label="数据集" min-width="140">
              <template #default="{ row }">
                <span class="table-dataset">{{ row.dataset }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="filename" label="源文件" min-width="160" />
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
                >{{ row.status }}</span>
              </template>
            </el-table-column>
            <el-table-column label="修正轮次" width="100">
              <template #default="{ row }">{{ row.meta?.fix_rounds ?? 0 }}</template>
            </el-table-column>
            <el-table-column label="时间" width="170">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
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
    </div>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { datasetApi, ingestApi } from '../api'
import IngestProgress from '../components/IngestProgress.vue'

const fileList = ref([])
const file = ref(null)
const dataset = ref('')
const taskId = ref('')
const stage = ref('')
const status = ref('')
const error = ref('')
const running = ref(false)
const history = ref([])
const failedStage = ref('')
const lastActiveStage = ref('')

const dataDialog = reactive({
  visible: false,
  title: '',
  columns: [],
  rows: [],
  total: 0,
  loading: false,
  error: '',
})

function onFile(f) {
  file.value = f.raw
  if (fileList.value.length > 1) {
    fileList.value = [f]
  }
  status.value = ''
  error.value = ''
  taskId.value = ''
  failedStage.value = ''
  lastActiveStage.value = ''
}

function onExceed(files) {
  const newest = files[files.length - 1]
  fileList.value = [newest]
  file.value = newest.raw
  status.value = ''
  error.value = ''
  taskId.value = ''
  failedStage.value = ''
  lastActiveStage.value = ''
}

function fmtTime(ts) {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

async function start() {
  status.value = ''
  error.value = ''
  taskId.value = ''
  failedStage.value = ''
  lastActiveStage.value = ''
  running.value = true
  stage.value = 'queued'
  let pollTimer = null
  try {
    const { data } = await ingestApi.upload(file.value, dataset.value)
    taskId.value = data.task_id
    const es = ingestApi.events(data.task_id)
    es.addEventListener('stage', (e) => {
      const d = JSON.parse(e.data)
      stage.value = d.stage
      lastActiveStage.value = d.stage
      if (d.error) error.value = d.error
    })
    es.addEventListener('done', (e) => {
      finish(JSON.parse(e.data))
    })
    es.onerror = () => {
      console.warn('SSE 连接异常，启用轮询兜底')
    }
    pollTimer = setInterval(async () => {
      try {
        const { data: rec } = await ingestApi.get(data.task_id)
        if (rec && (rec.stage === 'done' || rec.stage === 'failed')) {
          finish(rec)
        }
      } catch (e) { /* 忽略 */ }
    }, 5000)
    function finish(d) {
      status.value = d.status
      stage.value = d.stage
      if (d.status === 'error') {
        failedStage.value = d.stage === 'failed' ? lastActiveStage.value : d.stage
        error.value = d.error || error.value
      }
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
      es.close()
      running.value = false
      loadHistory()
    }
  } catch (e) {
    ElMessage.error('上传失败: ' + e.message)
    running.value = false
  }
}

async function loadHistory() {
  const { data } = await ingestApi.list()
  // 保留之前已加载的 _tables 数据
  const oldMap = Object.fromEntries(history.value.filter(h => h._tables).map(h => [h.dataset, h._tables]))
  history.value = (data || []).map(h => {
    if (oldMap[h.dataset]) {
      h._tables = oldMap[h.dataset]
    }
    return h
  })
}

async function onExpand(row, expandedRows) {
  // 判断是展开还是收起
  if (!expandedRows.some(r => r.task_id === row.task_id)) return
  if (row._tables !== undefined) return // 已加载过

  row._loadingTables = true
  try {
    const { data } = await datasetApi.tables(row.dataset)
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
    const { data } = await datasetApi.rows(row.dataset, tableName)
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

onMounted(loadHistory)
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
</style>
