import { createRouter, createWebHashHistory } from 'vue-router'
import IngestPage from './views/IngestPage.vue'
import AskPage from './views/AskPage.vue'

const routes = [
  { path: '/', redirect: '/ingest' },
  { path: '/ingest', name: 'ingest', component: IngestPage },
  { path: '/ask', name: 'ask', component: AskPage },
]

export default createRouter({
  history: createWebHashHistory(),
  routes,
})
