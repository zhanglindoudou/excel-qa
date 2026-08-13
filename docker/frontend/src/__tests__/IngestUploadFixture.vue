<template>
  <div>
    <div v-if="file" class="fixture-chip" data-test="chip">{{ file.name }}</div>
    <div v-else class="fixture-empty">未选择文件</div>
  </div>
</template>

<script setup>
import { useIngestUpload } from '../composables/useIngestUpload'

const { file, onNewFile } = useIngestUpload()
// 模拟用户依次选择两个文件: 第二个应直接替换第一个
onNewFile({ name: 'a.xlsx', size: 10 })
onNewFile({ name: 'b.xlsx', size: 20 })
</script>
