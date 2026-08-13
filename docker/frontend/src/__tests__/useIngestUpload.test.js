import { describe, it, expect } from 'vitest'
import { useIngestUpload, queuePosition } from '../composables/useIngestUpload'
import { STATUS_LABELS } from '../stages'

describe('useIngestUpload 文件选择', () => {
  it('选择新文件直接替换旧文件(无需先移除)', () => {
    const u = useIngestUpload()
    u.onNewFile({ name: 'a.xlsx', size: 10 })
    u.onNewFile({ name: 'b.xlsx', size: 20 })
    expect(u.file.value.name).toBe('b.xlsx')
    expect(u.file.value.size).toBe(20)
  })

  it('替换后清空任务状态', () => {
    const u = useIngestUpload()
    u.onNewFile({ name: 'a.xlsx' })
    u.onSubmitted('t1')
    u.onStage({ stage: 'parsing', status: 'running' })
    u.onNewFile({ name: 'b.xlsx' })
    expect(u.status.value).toBe('idle')
    expect(u.taskId.value).toBe('')
    expect(u.stage.value).toBe('')
  })

  it('removeFile 清除文件与状态', () => {
    const u = useIngestUpload()
    u.onNewFile({ name: 'a.xlsx' })
    u.removeFile()
    expect(u.file.value).toBeNull()
    expect(u.status.value).toBe('idle')
  })
})

describe('useIngestUpload 任务状态机', () => {
  it('onSubmitted 进入排队状态', () => {
    const u = useIngestUpload()
    u.onNewFile({ name: 'a.xlsx' })
    u.onSubmitting()
    expect(u.submitting.value).toBe(true)
    u.onSubmitted('t1')
    expect(u.submitting.value).toBe(false)
    expect(u.status.value).toBe('queued')
    expect(u.taskId.value).toBe('t1')
  })

  it('onStage 切到 running', () => {
    const u = useIngestUpload()
    u.onSubmitted('t1')
    u.onStage({ stage: 'parsing', status: 'running' })
    expect(u.status.value).toBe('running')
    expect(u.stage.value).toBe('parsing')
  })

  it('onDone 成功/失败', () => {
    const u = useIngestUpload()
    u.onSubmitted('t1')
    u.onDone({ status: 'success', stage: 'done' })
    expect(u.status.value).toBe('success')
    const v = useIngestUpload()
    v.onSubmitted('t2')
    v.onDone({ status: 'error', stage: 'failed', error: 'boom' })
    expect(v.status.value).toBe('error')
    expect(v.error.value).toBe('boom')
  })

  it('resetForNextUpload 清空文件保留数据集', () => {
    const u = useIngestUpload()
    u.dataset.value = 'ds1'
    u.onNewFile({ name: 'a.xlsx' })
    u.resetForNextUpload()
    expect(u.file.value).toBeNull()
    expect(u.dataset.value).toBe('ds1')
  })
})

describe('queuePosition 队位计算', () => {
  const mk = (id, status, created) => ({ task_id: id, status, created_at: created })

  it('排队中的任务返回正确位置', () => {
    const tasks = [mk('a', 'running', 1), mk('b', 'pending', 2), mk('c', 'pending', 3)]
    expect(queuePosition(tasks, 'b')).toBe(1)
    expect(queuePosition(tasks, 'c')).toBe(2)
  })

  it('无序列表按 created_at 计算', () => {
    const tasks = [mk('c', 'pending', 3), mk('a', 'pending', 1), mk('b', 'pending', 2)]
    expect(queuePosition(tasks, 'c')).toBe(3)
  })

  it('已完成任务不影响位置', () => {
    const tasks = [mk('a', 'success', 1), mk('b', 'pending', 2), mk('c', 'pending', 3)]
    expect(queuePosition(tasks, 'c')).toBe(2)
  })

  it('未知 task_id 返回 null', () => {
    expect(queuePosition([], 'nope')).toBeNull()
  })
})

describe('STATUS_LABELS', () => {
  it('覆盖四种状态', () => {
    expect(STATUS_LABELS.pending).toBe('排队中')
    expect(STATUS_LABELS.running).toBe('处理中')
    expect(STATUS_LABELS.success).toBe('完成')
    expect(STATUS_LABELS.error).toBe('失败')
  })
})
