<!--
回归测试 fixture：复刻 AskPage 的 useResizable 模板绑定方式。
若回归为 `historyResize.width + 'px'`（对象嵌套 ref，模板不解包），
SSR 输出会变成 `width:[object Object]px`，resizableTemplate.test.js 将失败。
-->
<template>
  <aside id="fixture-panel" :style="{ width: panelWidth + 'px' }"></aside>
</template>

<script setup>
import { useResizable } from '../composables/useResizable'

const { width: panelWidth } = useResizable({ initial: 240, min: 180, max: 380 })
</script>
