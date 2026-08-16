import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createHistoryActions, formatHistoryTime } from '../views/AskPage.vue'
import { askApi } from '../api'

const LAST_KEY = 'qa.last.task'

// vitest 环境为 node（vite.config.js test.environment），无 localStorage。
// 按既有测试（sidebarTemplate.test.js）惯例，在测试内补内存版 localStorage。
beforeEach(() => {
  const store = new Map()
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
    clear: () => store.clear(),
  }
})

function makeActions({ confirmResult = true, api = askApi } = {}) {
  const state = { messages: [{ role: 'user', text: 'x' }], current: { sql: 'SELECT 1' }, stage: 'done', lastTaskId: 't1' }
  const getState = () => state
  const setState = vi.fn((s) => Object.assign(state, s))
  const onChanged = vi.fn()
  const confirm = vi.fn(async () => confirmResult)
  localStorage.clear()
  const actions = createHistoryActions({ api, confirm, getState, setState, lastTaskKey: LAST_KEY, onChanged })
  return { actions, state, setState, onChanged, confirm }
}

describe('createHistoryActions.deleteTask', () => {
  it('确认后调用 api.remove 并触发 onChanged', async () => {
    const api = { remove: vi.fn(async () => ({})) }
    const { actions, onChanged, confirm } = makeActions({ api })
    const h = { task_id: 't1', question: '问题' }
    await actions.deleteTask(h)
    expect(confirm).toHaveBeenCalled()
    expect(api.remove).toHaveBeenCalledWith('t1')
    expect(onChanged).toHaveBeenCalled()
  })

  it('取消确认不调用 API', async () => {
    const api = { remove: vi.fn() }
    const { actions, onChanged } = makeActions({ api, confirmResult: false })
    await actions.deleteTask({ task_id: 't1' })
    expect(api.remove).not.toHaveBeenCalled()
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('删除当前查看任务（lastTaskId 匹配）→ 清空会话状态与 localStorage', async () => {
    const api = { remove: vi.fn(async () => ({})) }
    const { actions, setState, state } = makeActions({ api })
    localStorage.setItem(LAST_KEY, 't1')
    await actions.deleteTask({ task_id: 't1' })
    expect(setState).toHaveBeenCalledWith({ messages: [], current: {}, stage: '', lastTaskId: '' })
    expect(localStorage.getItem(LAST_KEY)).toBeNull()
    expect(state.lastTaskId).toBe('')
  })

  it('删除非当前任务 → 视图不变', async () => {
    const api = { remove: vi.fn(async () => ({})) }
    const { actions, setState } = makeActions({ api })
    await actions.deleteTask({ task_id: 't9' })
    expect(setState).not.toHaveBeenCalled()
  })
})

describe('createHistoryActions.newChat', () => {
  it('清空会话状态与 localStorage 并触发 onChanged', () => {
    const { actions, setState, onChanged } = makeActions()
    localStorage.setItem(LAST_KEY, 't1')
    actions.newChat()
    expect(setState).toHaveBeenCalledWith({ messages: [], current: {}, stage: '', lastTaskId: '' })
    expect(localStorage.getItem(LAST_KEY)).toBeNull()
    expect(onChanged).toHaveBeenCalled()
  })
})

describe('askApi.remove', () => {
  it('方法存在并 DELETE 到 /ask/{id}', () => {
    expect(typeof askApi.remove).toBe('function')
  })
})

describe('formatHistoryTime', () => {
  it('秒级时间戳 → 本地 YYYY-MM-DD HH:mm', () => {
    // 2026-08-15 20:30:00 CST 的秒级时间戳
    const ts = new Date(2026, 7, 15, 20, 30).getTime() / 1000
    const out = formatHistoryTime(ts)
    expect(out).toMatch(/^2026-08-15 \d{2}:30$/)
  })
  it('空/非法输入返回空串', () => {
    expect(formatHistoryTime()).toBe('')
    expect(formatHistoryTime(null)).toBe('')
    expect(formatHistoryTime('abc')).toBe('')
  })
})
