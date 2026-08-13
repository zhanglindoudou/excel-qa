<template>
  <!-- 数据来源区 SSR 装配夹具: 与 AskPage.vue 数据来源区模板同构,
       直接使用 AskPage.vue 导出的纯函数, 防止模板与逻辑脱节 -->
  <div class="source-list">
    <div class="source-item">
      <span class="source-key">数据集</span>
      <span class="source-val">{{ datasetName || '—' }}</span>
    </div>
    <div class="source-item">
      <span class="source-key">表</span>
      <template v-if="tableRow">
        <span class="source-tables">
          <span v-for="t in tableRow.names" :key="t" class="table-link">{{ t }}</span>
        </span>
      </template>
      <span v-else class="source-val">—</span>
    </div>
    <div class="source-item">
      <span class="source-key">数据库说明书</span>
      <span v-if="canViewSpec(datasetId)" class="spec-link">[查看]</span>
      <span v-else class="source-val">—</span>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { canViewSpec, sourceTables } from '../views/AskPage.vue'

const props = defineProps({
  datasetId: { type: String, default: '' },
  datasetName: { type: String, default: '' },
  // 与后端 artifacts.tables 一致: 可能缺失(旧任务)或非数组
  tables: { type: [Array, String], default: null },
})

// 与 AskPage.vue 相同的装配规则: 无 dataset_id 或无量名时不渲染表名
const tableRow = computed(() => {
  const names = sourceTables(props.tables)
  if (!props.datasetId || names.length === 0) return null
  return { datasetId: props.datasetId, names }
})
</script>
