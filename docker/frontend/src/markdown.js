// Markdown 渲染：LLM 回复展示用。
// html:false 不渲染原始 HTML（XSS 安全），链接默认 target 行为由组件控制。
import MarkdownIt from 'markdown-it'

const md = new MarkdownIt({ html: false, linkify: true })

export function renderMarkdown(text) {
  if (!text || typeof text !== 'string') return ''
  return md.render(text)
}

// 纯文本剥离：渲染为 HTML(html:false) 后剥标签 + 解码实体，供「复制回答」用。
// 解码顺序注意：&amp; 必须最后解（否则 &amp;lt; 会被误解为 '<'）。
export function stripMarkdown(text) {
  if (!text || typeof text !== 'string') return ''
  const html = renderMarkdown(text)
  return html
    .replace(/<[^>]*>/g, '')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(Number(n)))
    .replace(/&amp;/g, '&')
    .trim() // markdown-it 块级标签后带换行，剥标签后统一 trim 掉首尾空白
}
