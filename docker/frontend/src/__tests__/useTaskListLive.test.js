import { describe, it, expect, vi, beforeEach } from 'vitest'
import { useTaskListLive } from '../composables/useTaskListLive'

class MockEventSource {
  constructor(url) {
    this.url = url
    this.listeners = {}
    this.onopen = null
    this.closed = false
    MockEventSource.instances.push(this)
  }
  addEventListener(type, cb) { this.listeners[type] = cb }
  emit(type, data) { if (this.listeners[type]) this.listeners[type]({ data }) }
  close() { this.closed = true }
}
MockEventSource.instances = []

beforeEach(() => { MockEventSource.instances = [] })

describe('useTaskListLive', () => {
  it('start 时立即刷新一次并建立连接', async () => {
    const listFn = vi.fn().mockResolvedValue([])
    const eventsFn = vi.fn(() => new MockEventSource('/api/ingest/events'))
    const { start, stop } = useTaskListLive(listFn, eventsFn)
    start()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(1))
    expect(eventsFn).toHaveBeenCalledTimes(1)
    stop()
  })

  it('task 事件触发刷新', async () => {
    const listFn = vi.fn().mockResolvedValue([])
    const { start, stop } = useTaskListLive(listFn, () => new MockEventSource('/e'))
    start()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(1))
    const es = MockEventSource.instances[0]
    es.emit('task', '{"task_id":"x","stage":"parsing"}')
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(2))
    stop()
  })

  it('onopen 触发刷新（重连兜底）', async () => {
    const listFn = vi.fn().mockResolvedValue([])
    const { start, stop } = useTaskListLive(listFn, () => new MockEventSource('/e'))
    start()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(1))
    const es = MockEventSource.instances[0]
    es.onopen()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalledTimes(2))
    stop()
  })

  it('stop 关闭事件源且幂等', () => {
    const { start, stop } = useTaskListLive(() => [], () => new MockEventSource('/e'))
    start()
    const es = MockEventSource.instances[0]
    stop()
    expect(es.closed).toBe(true)
    stop() // 幂等，不抛错
  })

  it('列表拉取失败保留旧数据不抛错', async () => {
    const listFn = vi.fn().mockRejectedValue(new Error('net'))
    const { start, stop, refresh } = useTaskListLive(listFn, () => new MockEventSource('/e'))
    await expect(refresh()).resolves.toBeUndefined()
    start()
    await vi.waitFor(() => expect(listFn).toHaveBeenCalled())
    stop()
  })
})
