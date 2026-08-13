// docker/frontend/src/__tests__/useResizable.test.js
import { describe, it, expect, vi } from 'vitest'
import { nextTick } from 'vue'
import { useResizable } from '../composables/useResizable'

// ── node 环境无 document/MouseEvent，提供最小 stub ──
class FakeMouseEvent extends Event {
  constructor(type, init = {}) { super(type); this.clientX = init.clientX ?? 0 }
}
globalThis.MouseEvent = globalThis.MouseEvent || FakeMouseEvent
globalThis.document = globalThis.document || {
  _listeners: {},
  addEventListener: (t, cb) => { globalThis.document._listeners[t] = cb },
  removeEventListener: (t) => { delete globalThis.document._listeners[t] },
  dispatchEvent: (e) => { globalThis.document._listeners?.[e.type]?.(e) },
}

function fire(el, type, clientX) {
  el.dispatchEvent(new MouseEvent(type, { clientX, bubbles: true }))
}

describe('useResizable', () => {
  it('拖动时按 delta 更新宽度', async () => {
    const { width, startDrag } = useResizable({ initial: 200, min: 100, max: 400 })
    startDrag({ clientX: 100, preventDefault() {} })
    fire(document, 'mousemove', 140) // +40
    await nextTick()
    expect(width.value).toBe(240)
    fire(document, 'mousemove', 200) // +100 → 300
    await nextTick()
    expect(width.value).toBe(300)
  })

  it('宽度限制在 min/max 内', async () => {
    const { width, startDrag } = useResizable({ initial: 200, min: 100, max: 400 })
    startDrag({ clientX: 100, preventDefault() {} })
    fire(document, 'mousemove', 30)  // -70 → 130
    await nextTick()
    expect(width.value).toBe(130)
    fire(document, 'mousemove', 0)   // -100 → 100（下限）
    await nextTick()
    expect(width.value).toBe(100)
    fire(document, 'mousemove', 600) // +500 → clamp 400
    await nextTick()
    expect(width.value).toBe(400)
  })

  it('mouseup 解除监听并持久化', () => {
    const persist = vi.fn()
    const { width, startDrag } = useResizable({ initial: 200, min: 100, max: 400, onPersist: persist })
    startDrag({ clientX: 100, preventDefault() {} })
    fire(document, 'mousemove', 160)
    expect(width.value).toBe(260)
    fire(document, 'mouseup', 160)
    // 解除后不再更新
    fire(document, 'mousemove', 200)
    expect(width.value).toBe(260)
    expect(persist).toHaveBeenCalledWith(260)
  })

  it('未拖动时 mousemove 不影响宽度', () => {
    const { width } = useResizable({ initial: 200, min: 100, max: 400 })
    fire(document, 'mousemove', 500)
    expect(width.value).toBe(200)
  })

  it('invert: 分割线在左侧的面板，往左拉变宽、往右拉变窄', () => {
    const { width, startDrag } = useResizable({ initial: 310, min: 260, max: 480, invert: true })
    startDrag({ clientX: 500, preventDefault() {} })
    fire(document, 'mousemove', 450) // 往左拉 -50 → 变宽 360
    expect(width.value).toBe(360)
    fire(document, 'mousemove', 520) // 往右拉 +20 → 变窄 290
    expect(width.value).toBe(290)
    fire(document, 'mousemove', 900) // 往右拉超出 → clamp 下限 260
    expect(width.value).toBe(260)
    fire(document, 'mousemove', 100) // 往左拉超出 → clamp 上限 480
    expect(width.value).toBe(480)
    fire(document, 'mouseup', 100)
  })
})
