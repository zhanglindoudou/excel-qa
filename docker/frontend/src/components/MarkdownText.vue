<template>
  <div class="md-body" v-html="html"></div>
</template>

<script setup>
import { computed } from 'vue'
import { renderMarkdown } from '../markdown'

const props = defineProps({
  text: { type: String, default: '' },
})

const html = computed(() => renderMarkdown(props.text))
</script>

<style scoped>
.md-body {
  font-size: var(--text-sm);
  line-height: var(--leading-relaxed);
  word-break: break-word;
}

.md-body :deep(h1), .md-body :deep(h2), .md-body :deep(h3),
.md-body :deep(h4), .md-body :deep(h5), .md-body :deep(h6) {
  margin: 0.6em 0 0.3em;
  font-weight: var(--weight-semibold);
  line-height: var(--leading-normal);
}

.md-body :deep(h1) { font-size: 1.35em; }
.md-body :deep(h2) { font-size: 1.2em; }
.md-body :deep(h3) { font-size: 1.08em; }
.md-body :deep(h4), .md-body :deep(h5), .md-body :deep(h6) { font-size: 1em; }

.md-body :deep(p) {
  margin: 0.35em 0;
}

.md-body :deep(ul), .md-body :deep(ol) {
  margin: 0.35em 0;
  padding-left: 1.4em;
}

.md-body :deep(li) {
  margin: 0.15em 0;
}

.md-body :deep(strong) {
  font-weight: var(--weight-semibold);
}

.md-body :deep(a) {
  color: var(--accent);
  text-decoration: underline;
}

.md-body :deep(blockquote) {
  margin: 0.4em 0;
  padding: 0.2em 0.8em;
  border-left: 3px solid var(--border);
  color: var(--muted);
}

.md-body :deep(code) {
  font-family: var(--font-mono);
  font-size: 0.92em;
  background: var(--border-light);
  padding: 1px 5px;
  border-radius: var(--radius-xs);
}

.md-body :deep(pre) {
  margin: 0.4em 0;
  padding: var(--sp-3);
  background: var(--stone);
  border: 1px solid var(--border-light);
  border-radius: var(--radius-sm);
  overflow-x: auto;
  max-height: 260px;
  font-size: var(--text-xs);
}

.md-body :deep(pre code) {
  background: none;
  padding: 0;
}

.md-body :deep(table) {
  margin: 0.4em 0;
  border-collapse: collapse;
  font-size: var(--text-xs);
}

.md-body :deep(th), .md-body :deep(td) {
  border: 1px solid var(--border-light);
  padding: 4px 10px;
  text-align: left;
}

.md-body :deep(th) {
  background: var(--border-light);
  font-weight: var(--weight-semibold);
}

.md-body :deep(hr) {
  border: none;
  border-top: 1px solid var(--border-light);
  margin: 0.6em 0;
}
</style>
