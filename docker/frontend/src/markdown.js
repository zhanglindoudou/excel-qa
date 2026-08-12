// Markdown 渲染：LLM 回复展示用。
// html:false 不渲染原始 HTML（XSS 安全），链接默认 target 行为由组件控制。
import MarkdownIt from 'markdown-it'

const md = new MarkdownIt({ html: false, linkify: true })

export function renderMarkdown(text) {
  if (!text) return ''
  return md.render(text)
}
