import { ref } from 'vue'

/**
 * 上传文件选择 + 任务状态机(纯状态,不含 SSE/HTTP)。
 * IngestPage 负责把 SSE 事件转成 onStage/onDone 等调用。
 * 核心需求: onNewFile 直接替换旧文件,无需先移除。
 */
export function useIngestUpload() {
  const file = ref(null)
  const dataset = ref('')
  const submitting = ref(false)
  const status = ref('idle') // idle | submitting | queued | running | success | error
  const stage = ref('')
  const error = ref('')
  const taskId = ref('')

  function resetTaskState() {
    submitting.value = false
    status.value = 'idle'
    stage.value = ''
    error.value = ''
    taskId.value = ''
  }

  function onNewFile(raw) {
    file.value = raw
    resetTaskState()
  }

  function removeFile() {
    file.value = null
    resetTaskState()
  }

  function onSubmitting() {
    submitting.value = true
  }

  function onSubmitted(tid) {
    submitting.value = false
    taskId.value = tid
    status.value = 'queued'
    stage.value = 'queued'
  }

  /** SSE stage 事件: { stage, status?, error? } */
  function onStage(d) {
    stage.value = d.stage
    if (d.status === 'running') status.value = 'running'
    if (d.error) error.value = d.error
  }

  /** 终态: { status, stage, error? } */
  function onDone(d) {
    submitting.value = false
    status.value = d.status === 'error' ? 'error' : 'success'
    stage.value = d.stage
    if (d.status === 'error' && d.error) error.value = d.error
  }

  /** 提交成功后: 清空文件(保留数据集名),准备继续排队下一个 */
  function resetForNextUpload() {
    file.value = null
  }

  return {
    file, dataset, submitting, status, stage, error, taskId,
    onNewFile, removeFile, onSubmitting, onSubmitted, onStage, onDone, resetForNextUpload,
  }
}

/** 排队位置: created_at 更早的 pending 任务数 + 1;任务不存在返回 null */
export function queuePosition(tasks, taskId) {
  const target = tasks.find((t) => t.task_id === taskId)
  if (!target) return null
  return tasks.filter((t) => t.status === 'pending' && t.created_at < target.created_at).length + 1
}
