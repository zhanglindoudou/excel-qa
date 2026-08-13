// 回归测试: 折叠态侧边栏渲染 nav-item 且隐藏文字标签。
// CSS 尺寸(40×40 居中)在 node 环境无法断言,由 Task 6 的浏览器计算样式验证兜底。
import { describe, it, expect, beforeAll } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import ElementPlus, { ID_INJECTION_KEY } from 'element-plus'
import App from '../App.vue'

beforeAll(() => {
  globalThis.localStorage = { getItem: () => '1', setItem: () => {} }
})

describe('侧边栏折叠渲染', () => {
  it('折叠态渲染 nav-item 且不含文字标签', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/ingest', component: { template: '<div/>' } }],
    })
    const app = createSSRApp(App)
    app.provide(ID_INJECTION_KEY, { prefix: 100, current: 0 })
    app.use(router)
    app.use(ElementPlus)
    router.push('/ingest')
    await router.isReady()
    const html = await renderToString(app)
    expect(html).toContain('sidebar--collapsed')
    expect(html).toContain('nav-item')
    expect(html).not.toContain('nav-label')
  })
})
