<template>
  <div class="page-root">
    <header class="page-header">
      <h1 class="page-title">数据统计</h1>
      <p class="page-subtitle">数据集与任务概览</p>
    </header>
    <div class="page-body">
      <div class="stats-cards">
        <div class="card stat-card" v-for="c in cards" :key="c.label">
          <div class="stat-value">{{ c.value }}</div>
          <div class="stat-label">{{ c.label }}</div>
        </div>
      </div>

      <div class="card" style="margin-top: var(--sp-6)">
        <div class="card-header">数据集明细</div>
        <div class="card-body" style="padding: 0">
          <el-table :data="datasets" stripe empty-text="暂无数据集">
            <el-table-column prop="dataset_id" label="数据集" min-width="140" />
            <el-table-column prop="source_file" label="源文件" min-width="160" />
            <el-table-column prop="table_count" label="表数" width="80" />
            <el-table-column prop="row_count" label="总行数" width="100" />
          </el-table>
        </div>
      </div>

      <div class="card" style="margin-top: var(--sp-6)">
        <div class="card-header">任务统计</div>
        <div class="card-body" style="padding: 0">
          <el-table :data="taskRows" stripe empty-text="暂无任务记录">
            <el-table-column prop="kind" label="类型" width="100" />
            <el-table-column prop="status" label="状态" width="100" />
            <el-table-column prop="dataset" label="数据集/问题" min-width="160" />
            <el-table-column prop="stage" label="阶段" width="110" />
          </el-table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { statsApi } from '../api'

const data = ref({ overview: {}, datasets: [], tasks: { ingest: [], ask: [] } })

const cards = computed(() => [
  { label: '数据集', value: data.value.overview.datasets ?? 0 },
  { label: '总表数', value: data.value.overview.tables ?? 0 },
  { label: '总行数', value: data.value.overview.rows ?? 0 },
  { label: '入库成功', value: data.value.overview.ingest_success ?? 0 },
  { label: '入库失败', value: data.value.overview.ingest_failed ?? 0 },
  { label: '问答次数', value: data.value.overview.ask_count ?? 0 },
])

const datasets = computed(() => data.value.datasets ?? [])

const taskRows = computed(() => [
  ...data.value.tasks.ingest.map(r => ({ ...r, kind: '入库' })),
  ...data.value.tasks.ask.map(r => ({ ...r, kind: '问答', dataset: r.question })),
])

onMounted(async () => {
  try {
    const { data: d } = await statsApi.get()
    data.value = d
  } catch (e) {
    /* 接口失败时保持空统计 */
  }
})
</script>

<style scoped>
.stats-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: var(--sp-4);
}
.stat-card {
  padding: var(--sp-5);
  text-align: center;
}
.stat-value {
  font-size: 26px;
  font-weight: var(--weight-bold);
  color: var(--accent);
  font-family: var(--font-mono);
}
.stat-label {
  font-size: var(--text-xs);
  color: var(--muted);
  margin-top: var(--sp-1);
}
</style>
