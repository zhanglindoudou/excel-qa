import { describe, it, expect } from 'vitest'
import { renderMarkdown, stripMarkdown } from '../markdown'

describe('renderMarkdown', () => {
  it('渲染标题与加粗', () => {
    const html = renderMarkdown('# 标题\n\n**加粗**文本')
    expect(html).toContain('<h1>标题</h1>')
    expect(html).toContain('<strong>加粗</strong>')
  })

  it('渲染列表', () => {
    const html = renderMarkdown('- 第一项\n- 第二项')
    expect(html).toContain('<li>第一项</li>')
    expect(html).toContain('<li>第二项</li>')
  })

  it('渲染代码块', () => {
    const html = renderMarkdown('```python\nprint(1)\n```')
    expect(html).toContain('<pre><code class="language-python">')
    expect(html).toContain('print(1)')
  })

  it('渲染表格', () => {
    const html = renderMarkdown('| a | b |\n| - | - |\n| 1 | 2 |')
    expect(html).toContain('<table>')
    expect(html).toContain('<td>1</td>')
  })

  it('不渲染原始 HTML（XSS 安全）', () => {
    const html = renderMarkdown('<script>alert(1)</script>')
    expect(html).not.toContain('<script>')
    expect(html).toContain('&lt;script&gt;')
  })

  it('空文本返回空字符串', () => {
    expect(renderMarkdown('')).toBe('')
    expect(renderMarkdown(null)).toBe('')
  })

  it('普通段落渲染为 p', () => {
    const html = renderMarkdown('一段普通文字')
    expect(html).toContain('<p>一段普通文字</p>')
  })
})

describe('stripMarkdown', () => {
  it('标题/加粗/链接 → 纯文本', () => {
    expect(stripMarkdown('# 标题\n\n**加粗**文本')).toBe('标题\n加粗文本')
    expect(stripMarkdown('[链接](https://example.com)')).toBe('链接')
  })

  it('代码块内容保留为文本', () => {
    expect(stripMarkdown('```python\nprint(1)\n```')).toContain('print(1)')
  })

  it('表格内容保留为文本', () => {
    const out = stripMarkdown('| a | b |\n| - | - |\n| 1 | 2 |')
    expect(out).toContain('a')
    expect(out).toContain('1')
  })

  it('特殊字符实体正确解码', () => {
    expect(stripMarkdown('a < b & c')).toBe('a < b & c')
  })

  it('空/非法输入返回空串', () => {
    expect(stripMarkdown('')).toBe('')
    expect(stripMarkdown(null)).toBe('')
  })
})
