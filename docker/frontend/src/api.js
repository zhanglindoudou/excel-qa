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
}

export const statsApi = {
  get: () => http.get('/stats'),
}

export const datasetApi = {
  list: () => http.get('/datasets'),
  tables: (dataset) => http.get(`/datasets/${encodeURIComponent(dataset)}/tables`),
  rows: (dataset, table, limit = 500) =>
    http.get(`/datasets/${encodeURIComponent(dataset)}/tables/${encodeURIComponent(table)}/rows`, { params: { limit } }),
}
