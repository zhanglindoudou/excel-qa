<template>
  <div class="page-root">
    <header class="page-header">
      <h1 class="page-title">智能问答</h1>
      <p class="page-subtitle">用自然语言提问，AI 自动生成 SQL 并返回结果</p>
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
              <el-option v-for="d in datasets" :key="d" :label="d" :value="d" />
            </el-select>
          </div>
        </div>

        <div class="card" style="flex:1; overflow:hidden; display:flex; flex-direction:column;">
          <div class="card-header">
            <span>历史问题</span>
            <span class="history-count" v-if="history.length">{{ history.length }}</span>
          </div>
          <div class="card-body history-list" style="padding: 0; flex:1; overflow-y: auto;">
            <div
              v-for="h in history"
              :key="h.task_id"
              class="hist-item"
              @click="viewHistory(h)"
            >
              <div class="hist-question">{{ h.question }}</div>
              <div class="hist-meta">{{ h.dataset_id || '—' }}</div>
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
                <span class="source-val">{{ current.dataset_id || '—' }}</span>
              </div>
              <div class="source-item">
                <span class="source-key">主题</span>
                <span class="source-val">{{ current.topic || '—' }}</span>
              </div>
              <div class="source-item">
                <span class="source-key">源文件</span>
                <span class="source-val">{{ current.source_excel || '—' }}</span>
              </div>
            </div>
          </div>
        </div>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { askApi, datasetApi } from '../api'
import { rowsToObjects } from '../tableRows'
import MarkdownText from '../components/MarkdownText.vue'
import { useResizable } from '../composables/useResizable'

const datasets = ref([])
const dataset = ref('')
const question = ref('')
const busy = ref(false)
const messages = ref([])
const history = ref([])
const current = ref({})
const stage = ref('')
const chatRef = ref(null)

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

const STAGES = [
  { key: 'rewriting', label: '改写' },
  { key: 'retrieving', label: '检索' },
  { key: 'reranking', label: '精排' },
  { key: 'generating_sql', label: '生成SQL' },
  { key: 'executing_sql', label: '执行' },
  { key: 'summarizing', label: '总结' },
  { key: 'done', label: '完成' },
]
const order = Object.fromEntries(STAGES.map((s, i) => [s.key, i]))

const stageTags = computed(() =>
  STAGES.map(s => ({
    ...s,
    state:
      stage.value === 'failed'
        ? 'error'
        : order[stage.value] > order[s.key]
          ? 'success'
          : order[stage.value] === order[s.key]
            ? 'process'
            : 'wait',
  }))
)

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

async function loadDatasets() {
  const { data } = await datasetApi.list()
  // 兼容新旧格式：新格式 [{name, name_en, ...}]，旧格式 ["name1", "name2"]
  if (Array.isArray(data)) {
    if (data.length > 0 && typeof data[0] === 'object') {
      datasets.value = data.map(d => d.name)
    } else {
      datasets.value = data
    }
  }
}
async function loadHistory() {
  const { data } = await askApi.list()
  history.value = data
}
function viewHistory(h) {
  const arts = { ...(h.artifacts || {}) }
  // 历史记录 rows 同样转为对象数组（右侧查询结果表格用）
  if (arts.columns && arts.rows) arts.rows = rowsToObjects(arts.columns, arts.rows)
  current.value = arts
  messages.value = [
    { role: 'user', text: h.question },
    {
      role: 'assistant',
      text: arts.answer || '',
    },
  ]
}

onMounted(() => { loadDatasets(); loadHistory() })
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

/* ── Select overrides ───────────────────────── */

:deep(.el-select .el-input__wrapper) {
  border-radius: var(--radius-sm);
  box-shadow: none;
  border: 1px solid var(--border);
  background: var(--surface);
}
</style>
