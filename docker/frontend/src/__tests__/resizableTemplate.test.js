// 回归测试：useResizable 的 width ref 必须解构到顶层后再用于模板。
// useResizable 返回普通对象 { width: Ref, startDrag }——模板编译只对顶层绑定
// 做 unref，`obj.width + 'px'` 会拼出 "[object Object]px"（无效宽度，面板
// 无宽度、拖拽无响应、右侧栏 min-content 挤爆聊天窗口）。
// SSR 渲染真实 SFC 验证模板编译产物输出有效 px 宽度。
import { describe, it, expect } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import Fixture from './ResizableFixture.vue'

describe('useResizable 模板集成', () => {
  it('解构到顶层的 ref 渲染为有效 px 宽度', async () => {
    const html = await renderToString(createSSRApp(Fixture))
    expect(html).toContain('width:240px')
    expect(html).not.toContain('[object Object]')
  })
})
