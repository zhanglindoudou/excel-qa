<template>
  <el-row :gutter="12" style="height:100%">
    <!-- 左栏：数据集选择 + 历史 -->
    <el-col :span="5">
      <el-select v-model="dataset" placeholder="自动识别" clearable style="width:100%">
        <el-option v-for="d in datasets" :key="d" :label="d" :value="d" />
      </el-select>
      <div style="margin-top:12px">
        <div v-for="h in history" :key="h.task_id" class="hist-item" @click="viewHistory(h)">
          {{ h.question }}
        </div>
      </div>
    </el-col>

    <!-- 中栏：对话流 -->
    <el-col :span="12">
      <div ref="chatRef" class="chat-area">
        <div v-for="(m, i) in messages" :key="i" class="chat-msg" :class="m.role">
          <div class="bubble">{{ m.text }}</div>
        </div>
      </div>
      <div style="display:flex;gap:8px">
        <el-input v-model="question" placeholder="输入问题，回车发送" @keyup.enter="send" />
        <el-button type="primary" @click="send" :disabled="!question.trim() || busy">发送</el-button>
      </div>
    </el-col>

    <!-- 右栏：状态/SQL/结果/来源 -->
    <el-col :span="7">
      <el-card header="状态">
        <el-tag v-for="s in stageTags" :key="s.key" :type="stageTagType(s)"
                size="small" style="margin-right:6px">{{ s.label }}</el-tag>
      </el-card>
      <el-card header="SQL" style="margin-top:8px">
        <pre class="sql-block">{{ current.sql || '（等待生成）' }}</pre>
      </el-card>
      <el-card header="查询结果" style="margin-top:8px">
        <el-table :data="current.rows || []" size="small" max-height="300"
                  v-if="current.columns && current.columns.length">
          <el-table-column v-for="c in current.columns" :key="c" :prop="c" :label="c" />
        </el-table>
        <div v-else>（等待查询结果）</div>
      </el-card>
      <el-card header="来源" style="margin-top:8px">
        <div>数据集：{{ current.dataset_id || '—' }}</div>
        <div>Topic：{{ current.topic || '—' }}</div>
        <div>文件：{{ current.source_excel || '—' }}</div>
      </el-card>
    </el-col>
  </el-row>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { askApi, datasetApi } from '../api'

const datasets = ref([])
const dataset = ref('')
const question = ref('')
const busy = ref(false)
const messages = ref([])
const history = ref([])
const current = ref({})
const stage = ref('')
const chatRef = ref(null)

function scrollToBottom() {
  nextTick(() => {
    if (chatRef.value) {
      chatRef.value.scrollTop = chatRef.value.scrollHeight
    }
  })
}
watch(() => messages.value.length, () => scrollToBottom())

const STAGES = [
  { key: 'rewriting', label: '改写' }, { key: 'retrieving', label: '检索' },
  { key: 'reranking', label: '精排' }, { key: 'generating_sql', label: 'SQL' },
  { key: 'executing_sql', label: '执行' }, { key: 'summarizing', label: '总结' },
  { key: 'done', label: '完成' },
]
const order = Object.fromEntries(STAGES.map((s, i) => [s.key, i]))
const stageTags = computed(() => STAGES.map(s => ({
  ...s,
  state: stage.value === 'failed' ? 'error'
        : order[stage.value] > order[s.key] ? 'success'
        : order[stage.value] === order[s.key] ? 'process' : 'wait',
})))
const stageTagType = (s) => ({ success: 'success', process: 'primary', error: 'danger', wait: 'info' }[s.state])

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
    // SSE 异常不关闭（EventSource 自动重连），轮询兜底确保最终状态
    es.onerror = () => {
      console.warn('SSE 连接异常，启用轮询兜底')
    }
    pollTimer = setInterval(async () => {
      try {
        const { data: rec } = await askApi.get(data.task_id)
        if (rec && (rec.stage === 'done' || rec.stage === 'failed')) {
          finish(rec)
        }
      } catch (e) { /* 轮询失败忽略 */ }
    }, 5000)
    function finish(d) {
      stage.value = d.stage
      current.value = d.artifacts || {}
      const ans = (d.artifacts && d.artifacts.answer) || (d.error ? '错误：' + d.error : '（无结果）')
      messages.value.push({ role: 'assistant', text: ans })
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

async function loadDatasets() {
  const { data } = await datasetApi.list()
  datasets.value = data
}
async function loadHistory() {
  const { data } = await askApi.list()
  history.value = data
}
function viewHistory(h) {
  current.value = h.artifacts || {}
  messages.value.push({ role: 'user', text: h.question })
  messages.value.push({ role: 'assistant', text: (h.artifacts && h.artifacts.answer) || '' })
}

onMounted(() => { loadDatasets(); loadHistory() })
</script>

<style scoped>
.chat-area { height: calc(100vh - 220px); overflow-y: auto; border: 1px solid #eee; padding: 12px; margin-bottom: 8px; }
.chat-msg { margin-bottom: 8px; }
.bubble { display: inline-block; max-width: 80%; padding: 8px 12px; border-radius: 8px; background: #f4f4f5; white-space: pre-wrap; }
.chat-msg.user { text-align: right; }
.chat-msg.user .bubble { background: #409eff; color: #fff; }
.sql-block { white-space: pre-wrap; word-break: break-all; font-size: 12px; max-height: 200px; overflow-y: auto; }
.hist-item { padding: 4px 8px; cursor: pointer; border-bottom: 1px solid #f0f0f0; font-size: 13px; }
.hist-item:hover { background: #f5f7fa; }
</style>
