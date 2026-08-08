<template>
  <el-container style="height: 100vh">
    <el-aside width="200px">
      <el-menu :default-active="active" @select="onSelect">
        <el-menu-item index="ingest">入库</el-menu-item>
        <el-menu-item index="ask">问答</el-menu-item>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header>智能问数系统</el-header>
      <el-main>
        <IngestPage v-if="active === 'ingest'" />
        <AskPage v-else />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { ref } from 'vue'
import IngestPage from './views/IngestPage.vue'
import AskPage from './views/AskPage.vue'

const active = ref('ingest')
function onSelect(idx) { active.value = idx }
</script>
