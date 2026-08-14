import axios from 'axios'

const http = axios.create({ baseURL: '/api', timeout: 30000 })

export const ingestApi = {
  upload: (file, dataset) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('dataset', dataset)
    return http.post('/ingest', fd)
  },
  get: (id) => http.get(`/ingest/${id}`),
  events: (id) => new EventSource(`/api/ingest/${id}/events`),
  list: () => http.get('/ingest/tasks'),
  listEvents: () => new EventSource('/api/ingest/events'),
  remove: (id) => http.delete(`/ingest/${id}`),
}

export const askApi = {
  ask: (query, dataset) => http.post('/ask', { query, dataset }),
  get: (id) => http.get(`/ask/${id}`),
  events: (id) => new EventSource(`/api/ask/${id}/events`),
  list: () => http.get('/ask/tasks'),
  // 人工问答知识保存（问题+SQL → 向量库 chunk）
  saveKnowledge: (id) => http.post(`/ask/${encodeURIComponent(id)}/knowledge`),
  // 删除历史问答任务记录（无级联）
  remove: (id) => http.delete(`/ask/${encodeURIComponent(id)}`),
}

export const statsApi = {
  get: () => http.get('/stats'),
}

export const datasetApi = {
  list: () => http.get('/datasets'),
  // dataset_id 为 uuid（程序标识），直接作为后端 schema 参数
  tables: (datasetId) => http.get(`/datasets/${encodeURIComponent(datasetId)}/tables`),
  rows: (datasetId, table, limit = 500) =>
    http.get(`/datasets/${encodeURIComponent(datasetId)}/tables/${encodeURIComponent(table)}/rows`, { params: { limit } }),
  // 数据库说明书全文 ({dataset_id, name, spec}), spec 为 markdown
  spec: (datasetId) => http.get(`/datasets/${encodeURIComponent(datasetId)}/spec`),
  // 检索 Chunk 列表 ({dataset_id, name, chunks: [{topic, 标题, 内容, 用途说明, 可回答问题}]})
  chunks: (datasetId) => http.get(`/datasets/${encodeURIComponent(datasetId)}/chunks`),
}
