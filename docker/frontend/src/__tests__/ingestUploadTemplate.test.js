// 回归测试: useIngestUpload 的 file ref 必须渲染为最新选中文件
// (防止选择新文件后 chip 仍显示旧文件——即"必须先 X 掉旧文件"问题的回归)
import { describe, it, expect } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import Fixture from './IngestUploadFixture.vue'

describe('useIngestUpload 模板集成', () => {
  it('连续选择两个文件后 chip 渲染为新文件', async () => {
    const html = await renderToString(createSSRApp(Fixture))
    expect(html).toContain('b.xlsx')
    expect(html).not.toContain('a.xlsx')
  })
})
