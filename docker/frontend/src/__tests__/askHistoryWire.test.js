import { describe, it, expect, vi } from 'vitest'
import { createHistoryActions } from '../views/AskPage.vue'

describe('组件接线冒烟（逻辑由 askHistory.test.js 覆盖，此处验证工厂可组装）', () => {
  it('用 ElMessageBox.confirm 风格 stub 组装工厂并删除成功', async () => {
    const api = { remove: vi.fn(async () => ({})) }
    const state = { query: { question: '', answer: '' }, current: {}, stage: '', lastTaskId: '' }
    const actions = createHistoryActions({
      api,
      confirm: () => Promise.resolve(true),
      getState: () => state,
      setState: (s) => Object.assign(state, s),
      lastTaskKey: 'qa.last.task',
      onChanged: () => {},
    })
    await actions.deleteTask({ task_id: 't1' })
    expect(api.remove).toHaveBeenCalledWith('t1')
  })
})
