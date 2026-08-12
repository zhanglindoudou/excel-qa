// docker/frontend/src/composables/useResizable.js
import { ref } from 'vue'

/**
 * 面板宽度拖拽调整。
 * @param {{initial: number, min: number, max: number, onPersist?: (w:number)=>void}} opts
 * @returns {{ width: import('vue').Ref<number>, startDrag: (e: MouseEvent) => void }}
 */
export function useResizable({ initial, min, max, onPersist }) {
  const width = ref(initial)
  let dragging = false
  let startX = 0
  let startWidth = 0

  function onMove(e) {
    if (!dragging) return
    const next = Math.min(max, Math.max(min, startWidth + (e.clientX - startX)))
    width.value = next
  }

  function onUp() {
    if (!dragging) return
    dragging = false
    document.removeEventListener('mousemove', onMove)
    document.removeEventListener('mouseup', onUp)
    if (onPersist) onPersist(width.value)
  }

  function startDrag(e) {
    dragging = true
    startX = e.clientX
    startWidth = width.value
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
    if (e.preventDefault) e.preventDefault()
  }

  return { width, startDrag }
}
