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
}

export const askApi = {
  ask: (query, dataset) => http.post('/ask', { query, dataset }),
  get: (id) => http.get(`/ask/${id}`),
  events: (id) => new EventSource(`/api/ask/${id}/events`),
  list: () => http.get('/ask/tasks'),
}

export const datasetApi = {
  list: () => http.get('/datasets'),
}
