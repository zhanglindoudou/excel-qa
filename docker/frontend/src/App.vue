<template>
  <div class="app-shell">
    <!-- Sidebar -->
    <aside class="sidebar" :class="{ 'sidebar--collapsed': collapsed }">
      <div class="sidebar-toggle" @click="toggleCollapsed" :title="collapsed ? '展开菜单' : '收起菜单'">
        <svg v-if="collapsed" width="18" height="18" viewBox="0 0 18 18" fill="none">
          <path d="M7 4l5 5-5 5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
        <svg v-else width="18" height="18" viewBox="0 0 18 18" fill="none">
          <path d="M11 4l-5 5 5 5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
      </div>

      <template v-if="!collapsed">
        <div class="sidebar-brand">
          <div class="brand-icon">
            <svg width="28" height="28" viewBox="0 0 28 28" fill="none">
              <rect x="2" y="2" width="24" height="24" rx="6" stroke="currentColor" stroke-width="2.2"/>
              <path d="M8 12l4 4 8-8" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </div>
          <div class="brand-text">
            <span class="brand-name">智能问数</span>
            <span class="brand-tag">Data Atelier</span>
          </div>
        </div>
      </template>

      <nav class="sidebar-nav">
        <el-tooltip
          v-for="item in navItems"
          :key="item.to"
          :content="item.label"
          placement="right"
          :disabled="!collapsed"
          :show-after="150"
        >
          <router-link :to="item.to" class="nav-item" active-class="nav-item--active"
                       :aria-label="item.label">
            <span class="nav-icon" v-html="item.icon"></span>
            <template v-if="!collapsed">
              <span class="nav-label">{{ item.label }}</span>
              <span class="nav-badge">{{ item.badge }}</span>
            </template>
          </router-link>
        </el-tooltip>
      </nav>

      <template v-if="!collapsed">
        <div class="sidebar-footer">
          <div class="footer-status">
            <span class="pulse-dot pulse-dot--success"></span>
            <span>系统就绪</span>
          </div>
          <div class="footer-version">v0.2.0</div>
        </div>
      </template>
    </aside>

    <!-- Main content -->
    <main class="main-area">
      <router-view v-slot="{ Component }">
        <transition name="slide-up" mode="out-in">
          <component :is="Component" />
        </transition>
      </router-view>
    </main>
  </div>
</template>

<script setup>
import { ref } from 'vue'

const collapsed = ref(localStorage.getItem('qa.sidebar.collapsed') === '1')

function toggleCollapsed() {
  collapsed.value = !collapsed.value
  localStorage.setItem('qa.sidebar.collapsed', collapsed.value ? '1' : '0')
}

const navItems = [
  {
    to: '/ingest', label: '数据入库', badge: 'Ingest',
    icon: '<svg width="20" height="20" viewBox="0 0 20 20" fill="none"><path d="M10.5 3.5v5h5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M4.5 12.5v4h4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M4.5 7.5V5a.5.5 0 01.5-.5h5l3.5 3.5v8a.5.5 0 01-.5.5h-4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  },
  {
    to: '/ask', label: '智能问答', badge: 'Ask',
    icon: '<svg width="20" height="20" viewBox="0 0 20 20" fill="none"><circle cx="10" cy="10" r="7" stroke="currentColor" stroke-width="1.6"/><path d="M7.5 8.5a2.5 2.5 0 114 1.8c-.5.3-.9.7-1 1.2" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><circle cx="10" cy="13.5" r="0.75" fill="currentColor"/></svg>',
  },
  {
    to: '/stats', label: '统计', badge: 'Stats',
    icon: '<svg width="20" height="20" viewBox="0 0 20 20" fill="none"><path d="M4 16V9M10 16V4M16 16v-5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><path d="M3 16h14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
  },
]
</script>

<style scoped>
/* ── Shell ────────────────────────────────────── */

.app-shell {
  display: flex;
  width: 100vw;
  height: 100vh;
  overflow: hidden;
  background: var(--stone);
}

/* ── Sidebar ──────────────────────────────────── */

.sidebar {
  width: 250px;
  min-width: 250px;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: linear-gradient(175deg, #1E1A2F 0%, #231F38 40%, #1A1523 100%);
  color: #FFFFFF;
  user-select: none;
  z-index: 10;
  transition: width var(--duration-normal) var(--ease-out);
}

.sidebar-brand {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-6) var(--sp-5) var(--sp-6);
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.brand-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  color: #A79EF0;
  flex-shrink: 0;
}

.brand-text {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.brand-name {
  font-size: var(--text-lg);
  font-weight: var(--weight-bold);
  letter-spacing: var(--tracking-tight);
  line-height: 1.3;
  color: #FFFFFF;
}

.brand-tag {
  font-size: 10px;
  font-weight: var(--weight-medium);
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: rgba(255, 255, 255, 0.35);
}

/* ── Navigation ──────────────────────────────── */

.sidebar-nav {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  padding: var(--sp-4) var(--sp-3);
  overflow-y: auto;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: 10px var(--sp-3);
  border-radius: var(--radius-sm);
  color: rgba(255, 255, 255, 0.55);
  text-decoration: none;
  font-size: var(--text-sm);
  font-weight: var(--weight-medium);
  transition: all var(--duration-fast) var(--ease-out);
  position: relative;
}

.nav-item:hover {
  color: rgba(255, 255, 255, 0.85);
  background: rgba(255, 255, 255, 0.06);
}

.nav-item--active {
  color: #FFFFFF;
  background: rgba(255, 255, 255, 0.1);
  box-shadow: inset 3px 0 0 var(--accent);
}

.nav-item--active .nav-icon {
  color: #A79EF0;
}

.nav-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  color: rgba(255, 255, 255, 0.35);
  transition: color var(--duration-fast) var(--ease-out);
}

.nav-label {
  flex: 1;
}

.nav-badge {
  font-size: 10px;
  font-weight: var(--weight-medium);
  letter-spacing: 0.06em;
  color: rgba(255, 255, 255, 0.2);
  text-transform: uppercase;
}

/* ── Footer ──────────────────────────────────── */

.sidebar-footer {
  padding: var(--sp-4) var(--sp-5);
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.footer-status {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  font-size: var(--text-xs);
  color: rgba(255, 255, 255, 0.4);
}

.footer-version {
  font-size: var(--text-xs);
  font-family: var(--font-mono);
  color: rgba(255, 255, 255, 0.2);
}

/* ── Main ────────────────────────────────────── */

.main-area {
  flex: 1;
  height: 100%;
  overflow: hidden;
  position: relative;
  background: var(--stone);
}

/* ── Collapsed sidebar ────────────────────────── */

.sidebar-toggle {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  padding: var(--sp-3) var(--sp-4);
  color: rgba(255, 255, 255, 0.4);
  cursor: pointer;
  transition: color var(--duration-fast) var(--ease-out);
}
.sidebar-toggle:hover {
  color: rgba(255, 255, 255, 0.85);
}
.sidebar--collapsed {
  width: 56px;
  min-width: 56px;
  overflow: hidden; /* 防止折叠后内容溢出（tooltip 由 el-tooltip teleport 到 body，不受影响） */
}
.sidebar--collapsed .sidebar-nav {
  align-items: center;
  padding: var(--sp-4) var(--sp-2);
}
.sidebar--collapsed .nav-item {
  width: 40px;
  height: 40px;
  padding: 0;
  justify-content: center;
  margin: 4px auto;
}
/* 折叠态无文字标签，图标提亮便于识别 */
.sidebar--collapsed .nav-icon {
  color: rgba(255, 255, 255, 0.85);
}
.sidebar--collapsed .nav-item--active .nav-icon {
  color: #A79EF0;
}
.sidebar--collapsed .sidebar-toggle {
  justify-content: center;
}
</style>
