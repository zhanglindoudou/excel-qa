import { createRouter, createWebHashHistory } from 'vue-router'
import IngestPage from './views/IngestPage.vue'
import AskPage from './views/AskPage.vue'
import StatsPage from './views/StatsPage.vue'

const routes = [
  { path: '/', redirect: '/ingest' },
  { path: '/ingest', name: 'ingest', component: IngestPage },
  { path: '/ask', name: 'ask', component: AskPage },
  { path: '/stats', name: 'stats', component: StatsPage },
]

export default createRouter({
  history: createWebHashHistory(),
  routes,
})
