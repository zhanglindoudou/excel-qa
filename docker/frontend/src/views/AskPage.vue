<template>
  <div class="page-root">
    <header class="page-header">
      <h1 class="page-title">智能查数</h1>
      <p class="page-subtitle">用自然语言提问，AI 自动生成 SQL 返回数据（单次查询，无多轮对话）</p>
    </header>

    <div class="qa-layout">
      <!-- Left: Datasets + History -->
      <aside class="qa-sidebar" :style="{ width: historyWidth + 'px' }">
        <div class="card">
          <div class="card-body" style="padding: var(--sp-4)">
            <label class="field-label">数据集</label>
            <el-select
              v-model="dataset"
              placeholder="自动识别"
              clearable
              style="width:100%"
              size="large"
              popper-class="custom-popper"
            >
              <el-option v-for="d in activeDatasets" :key="d.dataset_id" :label="d.name" :value="d.dataset_id" />
            </el-select>
          </div>
        </div>

        <div class="card" style="flex:1; overflow:hidden; display:flex; flex-direction:column;">
          <div class="card-header">
            <span>历史问题</span>
            <span class="history-count" v-if="history.length">{{ history.length }}</span>
            <el-button text size="small" class="custom-btn-ghost hist-new" @click="newChat" :disabled="busy">
              + 新建
            </el-button>
          </div>
          <div class="card-body history-list" style="padding: 0; flex:1; overflow-y: auto;">
            <div
              v-for="h in history"
              :key="h.task_id"
              class="hist-item"
              @click="viewHistory(h)"
            >
              <div class="hist-question">{{ h.question }}</div>
              <div class="hist-meta">{{ formatHistoryTime(h.created_at) }}{{ h.dataset_id ? ' · ' + h.dataset_id : '' }}</div>
              <span class="hist-del" title="删除" @click.stop="deleteHistory(h)">
                <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
                  <path d="M3 4h10M6.5 4V3h3v1M5 4l.5 9h5L11 4M6.5 6.5v4M9.5 6.5v4"
                    stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>
                </svg>
              </span>
            </div>
            <div v-if="history.length === 0" class="empty-state" style="padding: var(--sp-8) var(--sp-4)">
              <div class="empty-state-desc">提出问题后会自动记录</div>
            </div>
          </div>
        </div>
      </aside>

      <div class="pane-resizer" @mousedown="historyDrag"></div>

      <!-- Center: Chat -->
      <section class="qa-chat">
        <div class="card" style="flex:1; display:flex; flex-direction:column; overflow:hidden;">
          <div class="card-body chat-body" ref="chatRef">
            <div v-if="messages.length === 0" class="empty-state" style="height:100%">
              <div class="empty-state-icon">
                <svg width="56" height="56" viewBox="0 0 56 56" fill="none">
                  <circle cx="28" cy="22" r="12" stroke="currentColor" stroke-width="1.6"/>
                  <path d="M14 44c0-7.7 6.3-14 14-14s14 6.3 14 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
                  <path d="M28 10v5M16 16l4 3M40 16l-4 3" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
                </svg>
              </div>
              <div class="empty-state-title">开始提问吧</div>
              <div class="empty-state-desc">例如："今年管输里程有多少公里？" 或 "上月销量最高的产品是什么？"</div>
              <div class="empty-state-desc hist-tip">提示：每次提问相互独立，系统不记忆上下文，请完整描述问题。</div>
            </div>

            <div
              v-for="(m, i) in messages"
              :key="i"
              class="chat-msg"
              :class="'chat-msg--' + m.role"
            >
              <div class="msg-avatar">
                <template v-if="m.role === 'user'">
                  <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
                    <circle cx="9" cy="7" r="3.5" stroke="currentColor" stroke-width="1.5"/>
                    <path d="M4 16c0-2.8 2.2-5 5-5s5 2.2 5 5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
                  </svg>
                </template>
                <template v-else>
                  <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
                    <rect x="2" y="2" width="14" height="14" rx="3.5" stroke="currentColor" stroke-width="1.5"/>
                    <path d="M5.5 7.5l2.5 2.5 4.5-4.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
                  </svg>
                </template>
              </div>
              <div class="msg-bubble">
                <!-- 中间窗口只展示 LLM 回复（Markdown），SQL/查询结果在右侧栏 -->
                <MarkdownText v-if="m.text" :text="m.text" />
              </div>
            </div>

            <!-- Typing indicator -->
            <div v-if="busy" class="chat-msg chat-msg--assistant">
              <div class="msg-avatar">
                <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
                  <rect x="2" y="2" width="14" height="14" rx="3.5" stroke="currentColor" stroke-width="1.5"/>
                  <path d="M5.5 7.5l2.5 2.5 4.5-4.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
                </svg>
              </div>
              <div class="msg-bubble typing-indicator">
                <span></span><span></span><span></span>
              </div>
            </div>
          </div>

          <!-- Input bar -->
          <div class="chat-input-bar">
            <el-input
              v-model="question"
              placeholder="输入问题，按回车发送…"
              size="large"
              @keyup.enter="send"
              :disabled="busy"
              class="chat-input"
            >
              <template #suffix>
                <el-button
                  type="primary"
                  :disabled="!question.trim() || busy"
                  @click="send"
                  circle
                  size="small"
                  class="send-btn"
                >
                  <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                    <path d="M2 8l12-6-6 12-2-4-4-2z" fill="currentColor"/>
                  </svg>
                </el-button>
              </template>
            </el-input>
          </div>
        </div>
      </section>

      <div class="pane-resizer" @mousedown="detailDrag"></div>

      <!-- Right: Status / SQL / Results / Sources -->
      <aside class="qa-detail" :style="{ width: detailWidth + 'px' }">
        <!-- Stage pipeline -->
        <div class="card">
          <div class="card-header">处理流水线</div>
          <div class="card-body">
            <div class="pipeline-mini">
              <div
                v-for="s in stageTags"
                :key="s.key"
                class="pipeline-step"
                :class="'pipeline-step--' + s.state"
              >
                <div class="step-dot"></div>
                <span class="step-label">{{ s.label }}</span>
              </div>
            </div>
          </div>
        </div>

        <!-- SQL -->
        <div class="card" style="margin-top: var(--sp-4)">
          <div class="card-header">
            <span>SQL</span>
            <el-button
              v-if="canSaveKnowledge(current)"
              text
              size="small"
              class="custom-btn-ghost"
              @click="saveKnowledge"
            >存入知识库</el-button>
            <el-button
              v-if="current.sql"
              text
              size="small"
              class="custom-btn-ghost"
              @click="copySQL"
            >复制</el-button>
          </div>
          <div class="card-body" style="padding: 0">
            <pre v-if="current.sql" class="code-block" style="margin:var(--sp-4); max-height:220px;">{{ current.sql }}</pre>
            <div v-else class="empty-state" style="padding: var(--sp-6)">
              <div class="empty-state-desc">等待 SQL 生成</div>
            </div>
          </div>
        </div>

        <!-- Results table -->
        <div class="card" style="margin-top: var(--sp-4)">
          <div class="card-header">
            <span>查询结果</span>
            <span v-if="current.rows" class="result-count">{{ current.rows.length }} 行</span>
          </div>
          <div class="card-body" style="padding: 0">
            <el-table
              v-if="current.columns && current.columns.length"
              :data="current.rows || []"
              size="small"
              max-height="320"
              class="custom-table"
              empty-text=" "
            >
              <el-table-column
                v-for="c in current.columns"
                :key="c"
                :prop="c"
                :label="c"
                show-overflow-tooltip
              />
            </el-table>
            <div v-else class="empty-state" style="padding: var(--sp-6)">
              <div class="empty-state-desc">等待查询结果</div>
            </div>
          </div>
        </div>

        <!-- Sources -->
        <div class="card" style="margin-top: var(--sp-4)">
          <div class="card-header">数据来源</div>
          <div class="card-body">
            <div class="source-list">
              <div class="source-item">
                <span class="source-key">数据集</span>
                <span class="source-val">{{ current.dataset_id ? nameOf(current.dataset_id) : '—' }}</span>
              </div>
              <div class="source-item">
                <span class="source-key">主题</span>
                <span class="source-val">{{ current.topic || '—' }}</span>
              </div>
              <div class="source-item">
                <span class="source-key">源文件</span>
                <span class="source-val">{{ current.source_excel || '—' }}</span>
              </div>
              <div class="source-item">
                <span class="source-key">表</span>
                <template v-if="sourceTableRow">
                  <span class="source-val source-tables">
                    <span
                      v-for="t in sourceTableRow.names"
                      :key="t"
                      class="table-link"
                      @click="openTableData(sourceTableRow.datasetId, nameOf(current.dataset_id), t)"
                    >{{ t }}</span>
                  </span>
                </template>
                <span v-else class="source-val">—</span>
              </div>
              <div class="source-item">
                <span class="source-key">数据库说明书</span>
                <span
                  v-if="canViewSpec(current.dataset_id)"
                  class="spec-link"
                  @click="openSpec(current.dataset_id, nameOf(current.dataset_id))"
                >[查看]</span>
                <span v-else class="source-val">—</span>
              </div>
            </div>
          </div>
        </div>
      </aside>

      <!-- 表数据弹窗: 点击数据来源区表名打开, rows 数组的数组已在 openTableData 转为对象 -->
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

      <!-- 数据库说明书弹窗: 渲染 spec API 返回的 markdown -->
      <el-dialog
        v-model="specDialog.visible"
        :title="specDialog.title"
        width="70%"
        top="5vh"
        class="data-dialog"
        destroy-on-close
      >
        <div v-if="specDialog.loading" class="empty-state" style="padding: var(--sp-12)">
          <div class="shimmer" style="width:200px; height:16px;"></div>
        </div>
        <div v-else-if="specDialog.error">
          <el-alert type="error" :title="specDialog.error" :closable="false" show-icon />
        </div>
        <MarkdownText v-else :text="specDialog.spec || '暂无说明书内容'" />
      </el-dialog>
    </div>
  </div>
</template>

<script>
// 数据来源区装配逻辑(纯函数, 供 vitest 直接导入测试)。
// 与 <script setup> 共享模块作用域, setup 内可直接调用。
import { reactive } from 'vue'
import { rowsToObjects } from '../tableRows'

/** 表名列表规范化: artifacts.tables 可能缺失(旧任务)或非数组 → 兜底为空数组 */
export function sourceTables(tables) {
  if (!Array.isArray(tables)) return []
  return tables.filter((t) => typeof t === 'string' && t.trim().length > 0)
}

/** 保存知识按钮可用性：有 SQL 且有数据集归属才可保存 */
export function canSaveKnowledge(current) {
  return Boolean(current && current.sql && current.dataset_id)
}

/** 说明书/表数据入口可用性: 无 dataset_id(uuid)时无法定位数据集 → 显示 — */
export function formatHistoryTime(ts) {
  // 任务记录 created_at 为秒级时间戳 → 本地时区 YYYY-MM-DD HH:mm
  if (!ts) return ''
  const d = new Date(Number(ts) * 1000)
  if (Number.isNaN(d.getTime())) return ''
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

export function canViewSpec(datasetId) {
  return Boolean(datasetId)
}

/**
 * 两个数据来源弹窗的状态机: 表数据弹窗 + 数据库说明书弹窗。
 * loadRows/loadSpec 由调用方注入(生产用 datasetApi.rows/spec, 测试传 mock)。
 * 表数据 rows 为数组的数组, 需转为对象数组供 el-table 按 prop 取值
 * (参照 IngestPage viewTableData 的转换)。
 */
export function createSourceDialogs({ loadRows, loadSpec }) {
  const dataDialog = reactive({
    visible: false, title: '', columns: [], rows: [], total: 0, loading: false, error: '',
  })
  const specDialog = reactive({
    visible: false, title: '', spec: '', loading: false, error: '',
  })

  async function openTableData(datasetId, datasetName, table) {
    dataDialog.visible = true
    dataDialog.title = `${datasetName || datasetId} › ${table}`
    dataDialog.loading = true
    dataDialog.error = ''
    dataDialog.columns = []
    dataDialog.rows = []
    dataDialog.total = 0
    try {
      const { columns, rows, total, error } = await loadRows(datasetId, table)
      dataDialog.columns = columns || []
      // rows 数组的数组 → 对象数组(复用 tableRows.rowsToObjects, 与右侧查询结果区同一转换)
      dataDialog.rows = rowsToObjects(dataDialog.columns, rows || [])
      dataDialog.total = total || 0
      if (error) dataDialog.error = error
    } catch (e) {
      dataDialog.error = '加载数据失败: ' + e.message
    } finally {
      dataDialog.loading = false
    }
  }

  async function openSpec(datasetId, datasetName) {
    specDialog.visible = true
    specDialog.title = datasetName ? `「${datasetName}」数据库说明书` : '数据库说明书'
    specDialog.loading = true
    specDialog.error = ''
    specDialog.spec = ''
    try {
      const { spec, error } = await loadSpec(datasetId)
      specDialog.spec = spec || ''
      if (error) specDialog.error = error
    } catch (e) {
      specDialog.error = '加载说明书失败: ' + e.message
    } finally {
      specDialog.loading = false
    }
  }

  return { dataDialog, specDialog, openTableData, openSpec }
}

/**
 * 生产接线(与 <script setup> 实际使用一致, 测试同样走此路径):
 * 解包 axios 响应的 .data —— datasetApi.rows/spec 返回 { data: payload, status, ... },
 * payload 在 .data 上。若不去 .data, 弹窗将拿到顶层 axios 包装对象,
 * columns/rows/spec 恒为 undefined → 表数据弹窗"0 行"、说明书"暂无内容"(静默失败)。
 */
export function createAskSourceDialogs(api) {
  return createSourceDialogs({
    loadRows: (datasetId, table) => api.rows(datasetId, table).then((r) => r.data),
    loadSpec: (datasetId) => api.spec(datasetId).then((r) => r.data),
  })
}

/**
 * 历史列表操作工厂：删除（确认后调 API，删除当前任务时清空视图）与新建（清空会话）。
 * api/confirm/getState/setState/lastTaskKey/onChanged 全部注入，供 vitest 测试。
 * 清空会话 = messages/current/stage/lastTaskId 置空 + localStorage 移除。
 */
export function createHistoryActions({ api, confirm, getState, setState, lastTaskKey, onChanged }) {
  function clearSession() {
    setState({ messages: [], current: {}, stage: '', lastTaskId: '' })
    if (lastTaskKey) localStorage.removeItem(lastTaskKey)
  }

  async function deleteTask(h) {
    const ok = await confirm()
    if (!ok) return false
    await api.remove(h.task_id)
    const state = getState()
    if (h.task_id === state.lastTaskId) clearSession()
    if (onChanged) onChanged()
    return true
  }

  function newChat() {
    clearSession()
    if (onChanged) onChanged()
  }

  return { deleteTask, newChat }
}
</script>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { askApi, datasetApi } from '../api'
import { rowsToObjects } from '../tableRows'
import MarkdownText from '../components/MarkdownText.vue'
import { useDatasets } from '../composables/useDatasets'
import { useResizable } from '../composables/useResizable'

// 数据集下拉: value=dataset_id(uuid)、label=name(中文展示名)；nameOf 把 uuid 映射回展示名
// 版本管理：已失效数据集（同名新版本已上传）不出现在下拉——避免直连旧版本数据
const { datasets, loadDatasets, nameOf } = useDatasets(datasetApi.list)
const activeDatasets = computed(() => datasets.value.filter((d) => d.is_active !== false))
const dataset = ref('')
const question = ref('')
const busy = ref(false)
const messages = ref([])
const history = ref([])
const current = ref({})
const stage = ref('')
const chatRef = ref(null)

// 数据来源区两个弹窗(表数据 / 数据库说明书): 生产接线自动解包 axios 响应的 .data
const { dataDialog, specDialog, openTableData, openSpec } = createAskSourceDialogs(datasetApi)

// 「表」行装配: 无 dataset_id 或无量名时兜底显示 —
// (current.tables 可能缺失——旧任务 artifacts 无该字段, sourceTables 兜底为空)
const sourceTableRow = computed(() => {
  const names = sourceTables(current.value.tables)
  if (!current.value.dataset_id || names.length === 0) return null
  return { datasetId: current.value.dataset_id, names }
})

// 注意：必须解构到顶层再用于模板。useResizable 返回普通对象 { width: Ref, ... }，
// 模板中 `historyResize.width` 不会被自动解包（编译器只 unref 顶层绑定），
// 会拼出 "[object Object]px" 无效宽度，导致面板无宽度、拖拽无响应。
const { width: historyWidth, startDrag: historyDrag } = useResizable({
  initial: Number(localStorage.getItem('qa.pane.history')) || 240,
  min: 180,
  max: 380,
  onPersist: (w) => localStorage.setItem('qa.pane.history', String(w)),
})
// 右侧辅助栏：分割线在其左侧，往左拉面板应变宽 → invert: true
const { width: detailWidth, startDrag: detailDrag } = useResizable({
  initial: Number(localStorage.getItem('qa.pane.detail')) || 310,
  min: 260,
  max: 480,
  invert: true,
  onPersist: (w) => localStorage.setItem('qa.pane.detail', String(w)),
})

function scrollToBottom() {
  nextTick(() => {
    if (chatRef.value) {
      chatRef.value.scrollTop = chatRef.value.scrollHeight
    }
  })
}
watch(() => messages.value.length, () => scrollToBottom())
watch(() => busy.value, () => scrollToBottom())

import { computeStageTags } from '../stages'

// 流水线状态：computeStageTags 处理 done→全部 success（完成按钮不闪）、
// failed→全 error、进行中→前 success/当前 process/后 wait
const stageTags = computed(() => computeStageTags(stage.value))

async function send() {
  if (!question.value.trim() || busy.value) return
  busy.value = true
  messages.value.push({ role: 'user', text: question.value })
  const q = question.value
  question.value = ''
  current.value = {}
  let pollTimer = null
  try {
    const { data } = await askApi.ask(q, dataset.value || null)
    lastTaskId.value = data.task_id
    localStorage.setItem(LAST_TASK_KEY, data.task_id)
    const es = askApi.events(data.task_id)
    es.addEventListener('stage', (e) => {
      const d = JSON.parse(e.data)
      stage.value = d.stage
      if (d.error) {
        ElMessage.warning('阶段异常: ' + d.error)
      }
    })
    es.addEventListener('done', (e) => {
      finish(JSON.parse(e.data))
    })
    es.onerror = () => {
      console.warn('SSE 连接异常，启用轮询兜底')
    }
    pollTimer = setInterval(async () => {
      try {
        const { data: rec } = await askApi.get(data.task_id)
        if (rec && (rec.stage === 'done' || rec.stage === 'failed')) {
          finish(rec)
        }
      } catch (e) { /* 忽略 */ }
    }, 5000)
    function finish(d) {
      stage.value = d.stage
      const arts = { ...(d.artifacts || {}) }
      // 后端 rows 是数组的数组，转为对象数组供右侧查询结果表格渲染
      if (arts.columns && arts.rows) arts.rows = rowsToObjects(arts.columns, arts.rows)
      current.value = arts
      const ans = arts.answer || (d.error ? '错误：' + d.error : '（无结果）')
      const msg = { role: 'assistant', text: ans }
      messages.value.push(msg)
      if (d.meta && d.meta.no_data) {
        ElMessage.info('未找到相关数据')
      }
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
      es.close()
      busy.value = false
      loadHistory()
    }
  } catch (e) {
    messages.value.push({ role: 'assistant', text: '请求失败：' + e.message })
    busy.value = false
  }
}

function copySQL() {
  if (current.value.sql) {
    navigator.clipboard.writeText(current.value.sql).then(() => {
      ElMessage.success('SQL 已复制')
    }).catch(() => {
      ElMessage.error('复制失败')
    })
  }
}

// 最近完成任务 id（发送或点击历史后指向的保存对象）
const lastTaskId = ref('')

// 存入知识库: 问题+SQL 交给后端生成向量库 chunk
function saveKnowledge() {
  if (!lastTaskId.value) return
  askApi.saveKnowledge(lastTaskId.value).then(() => {
    ElMessage.success('已存入知识库')
  }).catch((e) => {
    ElMessage.error('保存失败：' + (e?.response?.data?.detail || e.message))
  })
}

async function loadHistory() {
  const { data } = await askApi.list()
  history.value = data
}

// 最近查看的任务（切窗/刷新后恢复会话用）
const LAST_TASK_KEY = 'qa.last.task'

// 历史列表操作：删除（确认→API→当前任务则清空视图）/ 新建（清空会话）
const historyActions = createHistoryActions({
  api: askApi,
  confirm: () => ElMessageBox.confirm('确定删除该历史问题？', '删除确认', { type: 'warning' })
    .then(() => true)
    .catch(() => false),
  getState: () => ({ messages: messages.value, current: current.value, stage: stage.value, lastTaskId: lastTaskId.value }),
  setState: (s) => {
    messages.value = s.messages
    current.value = s.current
    stage.value = s.stage
    lastTaskId.value = s.lastTaskId
  },
  lastTaskKey: LAST_TASK_KEY,
  onChanged: loadHistory,
})

async function deleteHistory(h) {
  if (busy.value) return
  try {
    const ok = await historyActions.deleteTask(h)
    if (ok) ElMessage.success('已删除')
  } catch (e) {
    ElMessage.error('删除失败：' + (e?.response?.data?.detail || e.message))
  }
}

function newChat() {
  historyActions.newChat()
  ElMessage.info('已新建查数窗口')
}

// 把任务记录应用到视图：流水线阶段 + 消息区 + 数据来源区
// （历史点击与切窗恢复共用；rows 转对象数组供查询结果表格）
function applyRecord(rec) {
  stage.value = rec.stage || ''
  const arts = { ...(rec.artifacts || {}) }
  if (arts.columns && arts.rows) arts.rows = rowsToObjects(arts.columns, arts.rows)
  current.value = arts
  messages.value = [
    { role: 'user', text: rec.question || '' },
    { role: 'assistant', text: arts.answer || '' },
  ]
}

function viewHistory(h) {
  applyRecord(h)
  if (h.task_id) {
    lastTaskId.value = h.task_id
    localStorage.setItem(LAST_TASK_KEY, h.task_id)
  }
}

// 切窗/刷新后恢复最近任务：拉详情回填视图；进行中任务续上轮询监听
async function restoreLastTask() {
  const tid = localStorage.getItem(LAST_TASK_KEY)
  if (!tid) return
  try {
    const { data: rec } = await askApi.get(tid)
    if (!rec) return
    lastTaskId.value = tid
    applyRecord(rec)
    if (rec.stage !== 'done' && rec.stage !== 'failed') {
      const timer = setInterval(async () => {
        try {
          const { data: r2 } = await askApi.get(tid)
          if (!r2) return
          applyRecord(r2)
          lastTaskId.value = tid // 轮询覆盖视图时同步保存目标, 防止与 viewHistory 切换的目标错位
          if (r2.stage === 'done' || r2.stage === 'failed') {
            clearInterval(timer)
            loadHistory()
          }
        } catch (e) {
          if (e?.response?.status === 404) { clearInterval(timer); return }
          /* 忽略其他 */
        }
      }, 5000)
    }
  } catch (e) { /* 忽略 */ }
}

onMounted(() => { loadDatasets(); loadHistory(); restoreLastTask() })
</script>

<style scoped>
/* ── Layout ──────────────────────────────────── */

.qa-layout {
  display: flex;
  gap: var(--sp-5);
  flex: 1;
  padding: 0 var(--sp-10) var(--sp-8);
  height: calc(100% - 90px);
  overflow: hidden;
}

.qa-sidebar {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  overflow: hidden;
  flex-shrink: 0; /* 固定宽度面板禁止被内容 min-content 挤压 */
}

.qa-chat {
  flex: 1;
  min-width: 0; /* 允许聊天窗口收缩到 min-content 以下，防止被右侧栏撑破 */
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.qa-detail {
  overflow: auto; /* 双轴滚动：长 SQL 行横向滚动，不撑大面板 */
  display: flex;
  flex-direction: column;
  gap: 0;
  flex-shrink: 0; /* 固定宽度面板禁止被内容 min-content 挤压 */
  min-width: 0;
}

.pane-resizer {
  width: 6px;
  cursor: col-resize;
  flex-shrink: 0;
  transition: background var(--duration-instant) var(--ease-out);
}
.pane-resizer:hover,
.pane-resizer:active {
  background: var(--accent-soft);
}

/* ── Field label ────────────────────────────── */

.field-label {
  display: block;
  font-size: var(--text-xs);
  font-weight: var(--weight-semibold);
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.05em;
  margin-bottom: var(--sp-2);
}

/* ── History list ───────────────────────────── */

.history-count {
  font-size: var(--text-xs);
  font-family: var(--font-mono);
  color: var(--muted-light);
  background: var(--border-light);
  padding: 1px 7px;
  border-radius: var(--radius-full);
}

.hist-item {
  position: relative; /* 供 hover 删除按钮绝对定位 */
  padding: var(--sp-3) var(--sp-4);
  cursor: pointer;
  border-bottom: 1px solid var(--border-light);
  transition: background var(--duration-instant) var(--ease-out);
}

.hist-item:hover {
  background: var(--accent-soft);
}

.hist-item:last-child {
  border-bottom: none;
}

.hist-question {
  font-size: var(--text-sm);
  font-weight: var(--weight-medium);
  color: var(--ink);
  line-height: var(--leading-normal);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.hist-meta {
  font-size: var(--text-xs);
  color: var(--muted-light);
  margin-top: var(--sp-1);
}

.hist-del {
  position: absolute;
  right: var(--sp-3);
  top: 50%;
  transform: translateY(-50%);
  color: var(--muted-light);
  cursor: pointer;
  opacity: 0;
  transition: opacity var(--duration-instant) var(--ease-out), color var(--duration-instant) var(--ease-out);
  padding: 2px;
}

.hist-item:hover .hist-del {
  opacity: 1;
}

.hist-del:hover {
  color: var(--danger);
}

.hist-tip {
  margin-top: var(--sp-2);
  color: var(--muted-light);
}

.hist-new {
  margin-left: auto;
}

/* ── Chat ───────────────────────────────────── */

.chat-body {
  flex: 1;
  overflow-y: auto;
  padding: var(--sp-5);
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.chat-msg {
  display: flex;
  gap: var(--sp-3);
  max-width: 90%;
}

.chat-msg--user {
  align-self: flex-end;
  flex-direction: row-reverse;
}

.chat-msg--assistant {
  align-self: flex-start;
}

.msg-avatar {
  width: 34px;
  height: 34px;
  min-width: 34px;
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.chat-msg--user .msg-avatar {
  background: var(--accent-soft);
  color: var(--accent);
}

.chat-msg--assistant .msg-avatar {
  background: var(--border-light);
  color: var(--muted);
}

.msg-bubble {
  padding: var(--sp-3) var(--sp-4);
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
  line-height: var(--leading-relaxed);
  word-break: break-word;
}

.chat-msg--user .msg-bubble {
  background: var(--accent);
  color: #FFFFFF;
  border-bottom-right-radius: var(--radius-xs);
}

.chat-msg--assistant .msg-bubble {
  background: var(--surface-raised);
  border: 1px solid var(--border-light);
  color: var(--ink);
  border-bottom-left-radius: var(--radius-xs);
}

/* Typing indicator */
.typing-indicator {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: var(--sp-3) var(--sp-5);
}

.typing-indicator span {
  display: block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--muted-light);
  animation: typing-bounce 1.2s ease-in-out infinite;
}

.typing-indicator span:nth-child(2) { animation-delay: 0.15s; }
.typing-indicator span:nth-child(3) { animation-delay: 0.3s; }

@keyframes typing-bounce {
  0%, 60%, 100% { transform: translateY(0); opacity: 0.4; }
  30% { transform: translateY(-6px); opacity: 1; }
}

/* ── Input ──────────────────────────────────── */

.chat-input-bar {
  padding: var(--sp-4);
  border-top: 1px solid var(--border-light);
  background: var(--surface);
}

.chat-input :deep(.el-input__wrapper) {
  border-radius: var(--radius-full);
  box-shadow: none;
  border: 1px solid var(--border);
  background: var(--stone);
  padding-right: 6px;
  transition: all var(--duration-fast) var(--ease-out);
}

.chat-input :deep(.el-input__wrapper:hover) {
  border-color: var(--muted-light);
}

.chat-input :deep(.el-input__wrapper.is-focus) {
  border-color: var(--accent);
  box-shadow: var(--shadow-glow);
  background: var(--surface);
}

.send-btn {
  width: 36px;
  height: 36px;
  color: #FFFFFF;
  border: none;
  transition: all var(--duration-fast) var(--ease-out);
}

.send-btn:not(:disabled):hover {
  transform: scale(1.06);
}

.send-btn:not(:disabled):active {
  transform: scale(0.96);
}

/* ── Pipeline mini ──────────────────────────── */

.pipeline-mini {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}

.pipeline-step {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  font-size: var(--text-xs);
  color: var(--muted-light);
  padding: 5px 8px;
  border-radius: var(--radius-xs);
  transition: all var(--duration-fast) var(--ease-out);
}

.step-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--border);
  transition: all var(--duration-normal) var(--ease-out);
}

.pipeline-step--process {
  color: var(--accent);
  font-weight: var(--weight-semibold);
  background: var(--accent-soft);
}

.pipeline-step--process .step-dot {
  background: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-glow);
  animation: pulse-dot 1.8s ease-in-out infinite;
}

.pipeline-step--success {
  color: var(--success);
}

.pipeline-step--success .step-dot {
  background: var(--success);
}

.pipeline-step--error {
  color: var(--danger);
  font-weight: var(--weight-semibold);
}

.pipeline-step--error .step-dot {
  background: var(--danger);
}

/* ── Source list ────────────────────────────── */

.source-list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.source-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: var(--text-sm);
}

.source-key {
  color: var(--muted);
  font-weight: var(--weight-medium);
}

.source-val {
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  max-width: 180px;
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.result-count {
  font-size: var(--text-xs);
  font-family: var(--font-mono);
  color: var(--muted-light);
}

/* ── Source area: tables + spec entry ────────── */

/* 表名容器: 覆盖 .source-val 的单行省略约束, 多表并列可换行 */
.source-tables {
  max-width: 220px;
  white-space: normal;
  overflow: visible;
  display: inline-flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.table-link {
  color: var(--accent);
  background: var(--accent-soft);
  padding: 1px 7px;
  border-radius: var(--radius-xs);
  font-family: var(--font-mono);
  cursor: pointer;
  white-space: nowrap;
  transition: all var(--duration-fast) var(--ease-out);
}

.table-link:hover {
  color: var(--accent);
  background: var(--accent-glow);
}

.spec-link {
  color: var(--accent);
  font-family: var(--font-mono);
  text-decoration: underline;
  cursor: pointer;
  transition: color var(--duration-fast) var(--ease-out);
}

.spec-link:hover {
  color: var(--ink);
}

/* ── Source dialogs (表数据 / 说明书) ────────── */

.data-dialog :deep(.el-dialog__header) {
  border-bottom: 1px solid var(--border-light);
  padding: var(--sp-5) var(--sp-6);
}

.data-dialog :deep(.el-dialog__body) {
  padding: var(--sp-5) var(--sp-6);
}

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

/* ── Select overrides ───────────────────────── */

:deep(.el-select .el-input__wrapper) {
  border-radius: var(--radius-sm);
  box-shadow: none;
  border: 1px solid var(--border);
  background: var(--surface);
}
</style>
