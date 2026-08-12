import { onUnmounted, getCurrentInstance } from 'vue'

/**
 * 任务列表实时刷新：连接 SSE 事件流，事件/重连时刷新列表。
 * @param {() => Promise<Array>} listFn 拉取列表
 * @param {() => EventSource} eventsFn 创建事件源（addEventListener('task') / onopen / close）
 * @returns {{ refresh: Function, start: Function, stop: Function }}
 */
export function useTaskListLive(listFn, eventsFn) {
  let es = null

  async function refresh() {
    try {
      await listFn()
    } catch (e) {
      // 拉取失败保留旧数据（SSE 连接不受影响）
    }
  }

  function start() {
    refresh()
    if (es) stop()
    es = eventsFn()
    es.addEventListener('task', refresh)
    es.onopen = refresh
  }

  function stop() {
    if (es) {
      es.close()
      es = null
    }
  }

  // 非组件 setup 环境（如 vitest node 环境）下没有 active instance，
  // 直接调用 onUnmounted 会产生 Vue 警告；守卫仅在组件上下文中注册生命周期钩子。
  if (getCurrentInstance()) onUnmounted(stop)
  return { refresh, start, stop }
}
