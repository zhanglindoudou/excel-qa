<template>
  <div class="pipeline">
    <div
      v-for="(s, idx) in stages"
      :key="s.key"
      class="pipeline-node"
      :class="nodeClass(s)"
    >
      <div class="node-indicator">
        <div class="node-dot">
          <!-- Success checkmark -->
          <svg
            v-if="nodeState(s) === 'success'"
            width="14" height="14" viewBox="0 0 14 14" fill="none"
            class="node-icon"
          >
            <path d="M3 7l3 3 5-6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <!-- Error X -->
          <svg
            v-else-if="nodeState(s) === 'error'"
            width="14" height="14" viewBox="0 0 14 14" fill="none"
            class="node-icon"
          >
            <path d="M4 4l6 6M10 4l-6 6" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
          </svg>
          <!-- Active spinner -->
          <svg
            v-else-if="nodeState(s) === 'process'"
            width="14" height="14" viewBox="0 0 14 14" fill="none"
            class="node-spinner"
          >
            <circle cx="7" cy="7" r="5.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"
                    stroke-dasharray="26" stroke-dashoffset="6"/>
          </svg>
        </div>
        <!-- Connector line -->
        <div v-if="idx < stages.length - 1" class="node-line" :class="lineClass(s, stages[idx + 1])"></div>
      </div>
      <div class="node-body">
        <div class="node-title">{{ s.label }}</div>
        <div v-if="s.desc" class="node-desc">{{ s.desc }}</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  stage: String,
  failedStage: { type: String, default: '' },
})

const stages = [
  { key: 'parsing', label: '结构解析', desc: '读取 Excel 表结构与字段' },
  { key: 'analyzing1', label: '业务分析', desc: '识别指标、实体与关系' },
  { key: 'validating1', label: '逻辑校验', desc: '验证分析结果的一致性' },
  { key: 'analyzing2', label: '深度建模', desc: '生成说明书、Schema 与 Chunk' },
  { key: 'validating2', label: '一致性校验', desc: '复核模型与原始数据' },
  { key: 'materializing', label: '落地入库', desc: '写入数据库与索引' },
  { key: 'vectorizing', label: '向量化', desc: '构建语义检索向量' },
  { key: 'done', label: '就绪', desc: '数据集可查询' },
]

const order = {
  parsing: 0, analyzing1: 1, validating1: 2, analyzing2: 3,
  validating2: 4, materializing: 5, vectorizing: 6, done: 7, failed: 8,
}

function nodeState(s) {
  if (!(props.stage in order)) return 'wait'

  if (props.stage === 'failed' && props.failedStage) {
    if (s.key === props.failedStage) return 'error'
    if (order[s.key] < order[props.failedStage]) return 'success'
    return 'wait'
  }

  const cur = order[props.stage]
  if (props.stage === 'failed') return 'wait'
  if (order[s.key] < cur) return 'success'
  // When stage is 'done', the done node should show success (not spinner)
  if (order[s.key] === cur && s.key === 'done') return 'success'
  if (order[s.key] === cur) return 'process'
  return 'wait'
}

function nodeClass(s) {
  return 'node--' + nodeState(s)
}

function lineClass(current, next) {
  const cs = nodeState(current)
  if (cs === 'success') return 'line--done'
  if (cs === 'process') return 'line--active'
  return 'line--idle'
}
</script>

<style scoped>
/* ── Pipeline ────────────────────────────────── */

.pipeline {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.pipeline-node {
  display: flex;
  gap: var(--sp-4);
  padding: 10px 0;
}

/* ── Indicator column ────────────────────────── */

.node-indicator {
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 32px;
  min-width: 32px;
}

.node-dot {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 2px solid var(--border);
  background: var(--surface);
  transition: all var(--duration-normal) var(--ease-out);
  position: relative;
  z-index: 1;
}

.node-icon {
  color: #FFFFFF;
}

.node-spinner {
  color: var(--accent);
  animation: spin 1.5s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

/* Connector line */
.node-line {
  width: 2px;
  flex: 1;
  min-height: 24px;
  transition: background var(--duration-normal) var(--ease-out);
  background: var(--border);
}

.line--done {
  background: var(--success);
}

.line--active {
  background: linear-gradient(180deg, var(--accent) 0%, var(--border) 100%);
  animation: line-pulse 1.5s ease-in-out infinite;
}

@keyframes line-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.5; }
}

.line--idle {
  background: var(--border);
}

/* ── Node states ─────────────────────────────── */

.node--success .node-dot {
  background: var(--success);
  border-color: var(--success);
  box-shadow: 0 0 0 4px var(--success-soft);
}

.node--process .node-dot {
  background: var(--surface);
  border-color: var(--accent);
  box-shadow: 0 0 0 4px var(--accent-glow), 0 0 12px var(--accent-glow);
}

.node--error .node-dot {
  background: var(--danger);
  border-color: var(--danger);
  box-shadow: 0 0 0 4px var(--danger-soft);
}

.node--wait .node-dot {
  background: var(--surface);
  border-color: var(--border);
}

/* ── Body text ───────────────────────────────── */

.node-body {
  padding-top: 5px;
  transition: all var(--duration-normal) var(--ease-out);
}

.node-title {
  font-size: var(--text-sm);
  font-weight: var(--weight-medium);
  color: var(--muted-light);
  transition: color var(--duration-normal) var(--ease-out);
}

.node-desc {
  font-size: var(--text-xs);
  color: var(--muted-light);
  margin-top: 2px;
  transition: color var(--duration-normal) var(--ease-out);
  opacity: 0.7;
}

.node--process .node-title {
  color: var(--accent);
  font-weight: var(--weight-semibold);
}

.node--process .node-desc {
  color: var(--accent);
  opacity: 0.8;
}

.node--success .node-title {
  color: var(--ink);
}

.node--success .node-desc {
  color: var(--muted);
}

.node--error .node-title {
  color: var(--danger);
  font-weight: var(--weight-semibold);
}

.node--error .node-desc {
  color: var(--danger);
  opacity: 0.8;
}
</style>
