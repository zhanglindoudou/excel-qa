<!-- docker/frontend/src/components/IngestProgress.vue -->
<template>
  <el-steps direction="vertical" :active="activeStep">
    <el-step v-for="s in stages" :key="s.key" :title="s.label"
             :status="stepStatus(s)" :description="s.desc" />
  </el-steps>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ stage: String })
const stages = [
  { key: 'parsing', label: '结构解析' },
  { key: 'analyzing1', label: '业务分析1' },
  { key: 'validating1', label: '逻辑校验' },
  { key: 'analyzing2', label: '分析2（说明书/schema/Chunk）' },
  { key: 'validating2', label: '一致性校验' },
  { key: 'materializing', label: '落地入库' },
  { key: 'vectorizing', label: '向量化' },
  { key: 'done', label: '完成' },
]
const order = { parsing: 0, analyzing1: 1, validating1: 2, analyzing2: 3,
                validating2: 4, materializing: 5, vectorizing: 6, done: 7 }
const activeStep = computed(() => order[props.stage] ?? 0)
const stepStatus = (s) => {
  const cur = order[props.stage]
  if (props.stage === 'failed') return cur === order[s.key] ? 'error' : 'wait'
  if (order[s.key] < cur) return 'success'
  if (order[s.key] === cur) return 'process'
  return 'wait'
}
</script>
