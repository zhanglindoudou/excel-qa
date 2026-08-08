<!-- docker/frontend/src/views/IngestPage.vue -->
<template>
  <el-tabs v-model="tab">
    <el-tab-pane label="上传与入库" name="upload">
      <el-upload drag :auto-upload="false" :limit="1" accept=".xlsx,.xls"
                 :on-change="onFile" :file-list="fileList">
        <el-icon><UploadFilled /></el-icon>
        <div>拖拽 .xlsx/.xls 到此处，或点击选择</div>
      </el-upload>
      <el-form label-width="80px" style="margin-top:16px">
        <el-form-item label="数据集名">
          <el-input v-model="dataset" placeholder="英文小写下划线，如 pipeline_mileage" />
        </el-form-item>
      </el-form>
      <el-button type="primary" :disabled="!file || !dataset || running" @click="start">
        {{ running ? '入库中…' : '开始入库' }}
      </el-button>

      <template v-if="taskId">
        <el-alert v-if="status === 'success'" type="success" title="入库完成" style="margin-top:12px" />
        <el-alert v-else-if="status === 'error'" type="error" :title="error" style="margin-top:12px" />
        <IngestProgress :stage="stage" :failed-stage="failedStage" style="margin-top:16px" />
      </template>
    </el-tab-pane>

    <el-tab-pane label="入库历史" name="history">
      <el-table :data="history" stripe>
        <el-table-column prop="dataset" label="数据集名" />
        <el-table-column prop="filename" label="输入文件" />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="row.status === 'success' ? 'success' : row.status === 'error' ? 'danger' : 'info'">
              {{ row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="修正轮次" width="90">
          <template #default="{ row }">{{ row.meta?.fix_rounds ?? 0 }}</template>
        </el-table-column>
        <el-table-column label="时间" width="180">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
      </el-table>
      <el-button style="margin-top:8px" @click="loadHistory">刷新</el-button>
    </el-tab-pane>
  </el-tabs>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { UploadFilled } from '@element-plus/icons-vue'
import { ingestApi } from '../api'
import IngestProgress from '../components/IngestProgress.vue'

const tab = ref('upload')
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

function onFile(f) { file.value = f.raw }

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
      const d = JSON.parse(e.data)
      status.value = d.status
      stage.value = d.stage
      if (d.status === 'error') {
        failedStage.value = d.stage === 'failed' ? lastActiveStage.value : d.stage
      }
      es.close()
      running.value = false
      loadHistory()
    })
    es.onerror = () => {
      ElMessage.error('SSE 连接异常，请检查后端服务')
      running.value = false
      es.close()
    }
  } catch (e) {
    ElMessage.error('上传失败: ' + e.message)
    running.value = false
  }
}

async function loadHistory() {
  const { data } = await ingestApi.list()
  history.value = data
}

onMounted(loadHistory)
</script>
