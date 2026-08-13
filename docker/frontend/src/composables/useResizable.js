// docker/frontend/src/composables/useResizable.js
import { ref } from 'vue'

/**
 * 面板宽度拖拽调整。
 * @param {{initial: number, min: number, max: number, invert?: boolean, onPersist?: (w:number)=>void}} opts
 *   invert: 分割线位于面板左侧时（如最右侧辅助栏）置 true——鼠标往左拉面板变宽。
 *   默认 false：分割线位于面板右侧（如左侧边栏），鼠标往左拉面板变窄。
 * @returns {{ width: import('vue').Ref<number>, startDrag: (e: MouseEvent) => void }}
 */
export function useResizable({ initial, min, max, invert = false, onPersist }) {
  const width = ref(initial)
  let dragging = false
  let startX = 0
  let startWidth = 0

  function onMove(e) {
    if (!dragging) return
    const delta = e.clientX - startX
    const next = Math.min(max, Math.max(min, startWidth + (invert ? -delta : delta)))
    width.value = next
  }

  function cleanup() {
    if (!dragging) return
    dragging = false
    document.removeEventListener('mousemove', onMove)
    document.removeEventListener('mouseup', onUp)
    if (typeof window !== 'undefined') window.removeEventListener('blur', cleanup)
    if (document.body) document.body.style.userSelect = ''
    if (onPersist) onPersist(width.value)
  }

  function onUp() {
    cleanup()
  }

  function startDrag(e) {
    dragging = true
    startX = e.clientX
    startWidth = width.value
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
    if (typeof window !== 'undefined') window.addEventListener('blur', cleanup) // 拖拽中失焦（alt-tab 等）兜底解除
    if (document.body) document.body.style.userSelect = 'none' // 拖拽期间禁止选中文本
    if (e.preventDefault) e.preventDefault()
  }

  return { width, startDrag }
}
