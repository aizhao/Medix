<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import UiIcon from '../components/ui/UiIcon.vue'
import { useAuthStore } from '../stores/auth'
import { useSessionStore } from '../stores/sessions'
import { api } from '../api/client'

interface NavItem { id: string; label: string; icon: string; to: string }
interface Toast { id: number; message: string; type: string }
interface ConfirmRequest { title: string; message: string; action: () => Promise<void> }

const auth = useAuthStore()
const sessions = useSessionStore()
const route = useRoute()
const router = useRouter()

const primaryNav: NavItem[] = [
  { id: 'home', label: '首页', icon: 'home', to: '/' },
  { id: 'chat', label: '智能咨询', icon: 'chat', to: '/chat' },
  { id: 'research', label: '深度研究', icon: 'search', to: '/research/new' },
  { id: 'archives', label: '医疗档案分析', icon: 'folder', to: '/archives' },
  { id: 'analysis', label: '科研数据分析', icon: 'chart', to: '/analysis' },
  { id: 'tasks', label: '任务中心', icon: 'gantt', to: '/tasks' },
  { id: 'knowledge', label: '知识库', icon: 'library', to: '/knowledge' },
]
const moreNav: NavItem[] = [
  { id: 'approvals', label: '审批中心', icon: 'shield', to: '/approvals' },
  { id: 'traces', label: '轨迹可视化', icon: 'gantt', to: '/traces' },
  { id: 'operations', label: '运行监控', icon: 'activity', to: '/operations' },
]
const navItems = [...primaryNav, ...moreNav]
const isHome = computed(() => route.path === '/')
const notificationsOpen = ref(false)
const settingsOpen = ref(false)
const moreOpen = ref(moreNav.some(item => isActive(item)))

const sidebarOpen = ref(false)
const theme = ref(localStorage.getItem('medix-theme') || 'light')
const health = ref('checking')
const toasts = ref<Toast[]>([])
const appConfirm = ref<ConfirmRequest | null>(null)
const editingSession = ref<string | number | null>(null)
const editingSessionTitle = ref('')

const healthLabel = computed(() => (health.value === 'ok' ? '系统正常' : health.value === 'checking' ? '连接中' : '需检查'))
const pageLabel = computed(() => String(route.meta.label || navItems.find(item => isActive(item))?.label || '工作空间'))

function isActive(item: NavItem): boolean {
  if (item.to === '/') return route.path === '/'
  return route.path === item.to || route.path.startsWith(`${item.to}/`)
}

function showToast(payload: string | { message: string; type?: string }): void {
  const content = typeof payload === 'string' ? { message: payload } : payload
  const toast = { id: Date.now() + Math.random(), message: content.message, type: content.type || 'success' }
  toasts.value.push(toast)
  window.setTimeout(() => { toasts.value = toasts.value.filter(item => item.id !== toast.id) }, 3500)
}

function goChat(): void {
  if (route.path !== '/chat') router.push('/chat')
}

function startNew(): void {
  if (sessions.busy) return
  sessions.select(null)
  sidebarOpen.value = false
  goChat()
}

function openSession(session: { id: string | number }): void {
  if (sessions.busy) return
  sessions.select(session.id)
  sidebarOpen.value = false
  goChat()
}

function startRenameSession(session: { id: string | number; title: string }): void {
  editingSession.value = session.id
  editingSessionTitle.value = session.title
}

async function saveSessionTitle(session: { id: string | number }): Promise<void> {
  const title = editingSessionTitle.value.trim()
  if (!title) return
  try {
    await sessions.rename(session.id, title)
    editingSession.value = null
    showToast({ message: '会话名称已更新' })
  } catch (error) {
    showToast({ message: (error as Error).message, type: 'error' })
  }
}

function requestDeleteSession(session: { id: string | number; title: string }): void {
  appConfirm.value = {
    title: '删除会话？',
    message: `“${session.title}”及其全部消息将被删除。`,
    action: async () => {
      await sessions.remove(session.id)
      showToast({ message: '会话已删除' })
    },
  }
}

async function runAppConfirm(): Promise<void> {
  const action = appConfirm.value?.action
  try {
    await action?.()
    appConfirm.value = null
  } catch (error) {
    showToast({ message: (error as Error).message, type: 'error' })
  }
}

async function checkHealth(): Promise<void> {
  try {
    await api('/api/v1/health')
    health.value = 'ok'
  } catch {
    health.value = 'error'
  }
}

function logout(): void {
  auth.logout()
  router.replace('/login')
}

watch(theme, value => {
  document.documentElement.dataset.theme = value
  localStorage.setItem('medix-theme', value)
}, { immediate: true })

watch(() => route.path, () => {
  sidebarOpen.value = false
  if (moreNav.some(item => isActive(item))) moreOpen.value = true
})

onMounted(() => {
  checkHealth()
  sessions.load()
  window.addEventListener('medix-home-toast', homeToast as EventListener)
  if (auth.isAuthenticated && !auth.user) auth.fetchMe()
})
onUnmounted(() => { window.removeEventListener('medix-home-toast', homeToast as EventListener) })
function homeToast(event: Event): void { showToast((event as CustomEvent).detail) }
</script>

<template>
  <div class="app-shell" :class="{ 'home-shell': isHome }">
    <div v-if="sidebarOpen" class="sidebar-scrim" @click="sidebarOpen = false"></div>
    <aside class="app-sidebar" :class="{ 'is-open': sidebarOpen }" aria-label="主导航">
      <div class="brand"><div class="brand-mark"><UiIcon name="activity" :size="21" /></div><div><strong>MediX <span class="brand-beta">2.0</span></strong><span>医疗 AI 智能体工作台</span></div></div>
      <button v-if="!isHome" class="new-chat" :disabled="sessions.busy" @click="startNew"><UiIcon name="plus" :size="17" />新建咨询<kbd>＋</kbd></button>
      <div class="nav-label">工作空间</div>
      <nav class="primary-nav">
        <RouterLink v-for="item in primaryNav" :key="item.id" :to="item.to" custom v-slot="{ navigate }">
          <button :class="['nav-item', { active: isActive(item) }]" :aria-current="isActive(item) ? 'page' : undefined" @click="navigate">
            <UiIcon :name="item.icon" /><b>{{ item.label }}</b><UiIcon v-if="isActive(item)" name="chevron" :size="13" />
          </button>
        </RouterLink>
        <button :class="['nav-item', 'nav-more-toggle', { active: moreNav.some(item => isActive(item)) }]" :aria-expanded="moreOpen" @click="moreOpen = !moreOpen">
          <UiIcon name="panel" /><b>更多工具</b><UiIcon name="chevron" :size="13" :class="['nav-more-chevron', { open: moreOpen }]" />
        </button>
        <nav v-show="moreOpen" class="nav-more-group">
          <RouterLink v-for="item in moreNav" :key="item.id" :to="item.to" custom v-slot="{ navigate }">
            <button :class="['nav-item', { active: isActive(item) }]" :aria-current="isActive(item) ? 'page' : undefined" @click="navigate">
              <UiIcon :name="item.icon" /><b>{{ item.label }}</b><UiIcon v-if="isActive(item)" name="chevron" :size="13" />
            </button>
          </RouterLink>
        </nav>
      </nav>
      <div v-if="!isHome" class="sidebar-section">
        <div class="section-label">最近会话<span>{{ sessions.items.length }}</span></div>
        <label class="sidebar-search"><UiIcon name="search" :size="15" /><input v-model="sessions.search" class="session-search" aria-label="搜索会话" placeholder="搜索会话…"></label>
        <div class="session-list">
          <div v-for="session in sessions.visible" :key="session.id" class="session-row" :class="{ active: sessions.currentId === session.id }">
            <form v-if="editingSession === session.id" @submit.prevent="saveSessionTitle(session)"><input v-model="editingSessionTitle" aria-label="会话名称" maxlength="80"><button>保存</button><button type="button" aria-label="取消重命名" @click="editingSession = null">×</button></form>
            <template v-else>
              <button class="session-item" :disabled="sessions.busy" :title="session.title" @click="openSession(session)"><UiIcon name="chat" :size="14" /><span>{{ session.title }}</span></button>
              <div class="session-tools"><button :disabled="sessions.busy" aria-label="重命名会话" @click="startRenameSession(session)"><UiIcon name="edit" :size="13" /></button><button :disabled="sessions.busy" aria-label="删除会话" @click="requestDeleteSession(session)"><UiIcon name="trash" :size="13" /></button></div>
            </template>
          </div>
        </div>
        <span v-if="!sessions.visible.length" class="muted">{{ sessions.search ? '没有找到匹配会话' : '从一个问题开始，会话将在这里保存' }}</span>
      </div>
      <nav class="secondary-nav">
        <RouterLink v-for="item in moreNav" :key="item.id" :to="item.to" custom v-slot="{ navigate }">
          <button :class="['nav-item', { active: isActive(item) }]" :aria-current="isActive(item) ? 'page' : undefined" @click="navigate"><UiIcon :name="item.icon" /><b>{{ item.label }}</b></button>
        </RouterLink>
      </nav>
      <div class="sidebar-bottom">
        <div class="workspace-avatar"><UiIcon name="user" :size="17" /></div>
        <div class="sidebar-user"><b>{{ auth.user?.username || 'MediX 用户' }}</b><small>{{ auth.isAdmin ? '系统管理员' : '医疗工作空间' }}</small></div>
        <div class="sidebar-tools">
          <div class="sidebar-settings">
            <button class="icon-button" aria-label="设置" title="设置" :aria-expanded="settingsOpen" @click="settingsOpen = !settingsOpen"><UiIcon name="settings" :size="16" /></button>
            <div v-if="settingsOpen" class="settings-menu">
              <button @click="theme = theme === 'dark' ? 'light' : 'dark'"><UiIcon :name="theme === 'dark' ? 'sun' : 'moon'" :size="15" />{{ theme === 'dark' ? '切换浅色模式' : '切换深色模式' }}</button>
              <button @click="logout"><UiIcon name="user" :size="15" />退出登录</button>
            </div>
          </div>
        </div>
      </div>
    </aside>
    <main class="main-area">
      <header class="topbar">
        <div class="topbar-location">
          <button class="icon-button mobile-menu" aria-label="打开导航" :aria-expanded="sidebarOpen" @click="sidebarOpen = !sidebarOpen"><UiIcon name="panel" /></button>
          <template v-if="isHome"><strong class="product-title">MediX 2.0</strong><span class="product-divider"></span><span class="product-subtitle">医疗 AI 智能体工作台</span></template>
          <div v-else class="breadcrumb">工作空间 <UiIcon name="chevron" :size="12" /><span>{{ pageLabel }}</span></div>
        </div>
        <div class="top-actions">
          <template v-if="!isHome"><button :class="['health-pill', health]" @click="checkHealth"><i></i>{{ healthLabel }}</button><span class="topbar-divider"></span></template>
          <div class="notification-wrap">
            <button class="icon-button notification-button" aria-label="通知" :aria-expanded="notificationsOpen" @click="notificationsOpen = !notificationsOpen"><UiIcon name="bell" :size="19" /><i></i></button>
            <div v-if="notificationsOpen" class="notification-panel"><b>通知</b><p>暂无新通知</p></div>
          </div>
          <div class="profile-block"><span class="profile-avatar"><UiIcon name="user" :size="19" /></span><div><b>{{ auth.user?.username || 'MediX 用户' }}</b><small>{{ auth.isAdmin ? '系统管理员' : '医疗工作空间' }}</small></div></div>
        </div>
      </header>
      <RouterView v-slot="{ Component }">
        <component :is="Component" @notify="showToast" />
      </RouterView>
      <div class="toast-stack" aria-live="polite">
        <button v-for="toast in toasts" :key="toast.id" :class="['app-toast', toast.type]" @click="toasts = toasts.filter(item => item.id !== toast.id)">
          <UiIcon :name="toast.type === 'error' ? 'activity' : 'check'" :size="16" />{{ toast.message }}
        </button>
      </div>
      <div v-if="appConfirm" v-dialog="() => (appConfirm = null)" class="app-confirm-backdrop" @click.self="appConfirm = null">
        <section class="app-confirm" role="dialog" aria-modal="true" :aria-label="appConfirm.title">
          <h3>{{ appConfirm.title }}</h3>
          <p>{{ appConfirm.message }}</p>
          <div><button @click="appConfirm = null">取消</button><button class="confirm-danger" @click="runAppConfirm">确认删除</button></div>
        </section>
      </div>
    </main>
  </div>
</template>

<style scoped>
.home-shell .app-sidebar { width: 220px; background: var(--canvas); border-right: 1px solid var(--line); }
.home-shell .brand { min-height: 82px; padding: 0 21px; border-bottom: 1px solid var(--line); }
.home-shell .brand-mark { background: var(--ink); color: var(--surface); }
.home-shell .brand strong { font-size: 20px; color: var(--ink); letter-spacing: -.03em; }
.home-shell .brand-beta { margin-left: 4px; color: var(--ink-3); font-size: 12px; font-weight: 700; }
.home-shell .brand > div:last-child > span { color: var(--ink-2); font-size: 10px; }
.home-shell .nav-label { margin: 24px 0 9px; padding: 0 23px; color: var(--ink-3); font-size: 10px; }
.home-shell .primary-nav { padding: 0 12px; gap: 4px; }
.home-shell .nav-item { width: 100%; min-height: 43px; justify-content: flex-start; gap: 12px; padding: 0 13px; border-radius: 7px; color: var(--ink-2); background: transparent; }
.home-shell .nav-item b { font-size: 12px; font-weight: 500; }
.home-shell .nav-item > .ui-icon { color: var(--ink-3); }
.home-shell .nav-item:hover { background: var(--hover-2); color: var(--ink); }
.home-shell .nav-item.active { background: var(--surface); color: var(--ink); box-shadow: var(--shadow), 0 0 0 1px var(--line); }
.home-shell .nav-item.active b { font-weight: 600; }
.home-shell .nav-item.active > .ui-icon { color: var(--ink); }
.home-shell .nav-item.active > .ui-icon:last-child { margin-left: auto; }
.home-shell .nav-more-toggle { display: none; }
.home-shell .nav-more-group { display: none; }
.home-shell .secondary-nav { display: flex; flex-direction: column; gap: 3px; margin-top: auto; padding: 16px 12px 12px; border-top: 1px solid var(--line); }
.home-shell .secondary-nav .nav-item { min-height: 36px; }
.home-shell .secondary-nav .nav-item b { font-size: 11px; color: var(--ink-3); }
.home-shell .sidebar-bottom { min-height: 66px; padding: 10px 14px; border-top: 1px solid var(--line); background: var(--canvas); }
.home-shell .workspace-avatar { width: 32px; height: 32px; border: 1px solid var(--line-strong); border-radius: 8px; background: var(--surface); color: var(--ink-2); }
.home-shell .sidebar-user { min-width: 0; flex: 1; }
.home-shell .sidebar-user b { color: var(--ink); font-size: 11px; }
.home-shell .sidebar-user small { color: var(--ink-3); font-size: 9px; }
.home-shell .sidebar-settings { position: relative; }
.settings-menu { position: absolute; left: 0; bottom: 42px; z-index: 20; width: 168px; padding: 5px; border: 1px solid var(--line); border-radius: 10px; background: var(--surface); box-shadow: 0 10px 30px rgba(26,48,40,.12); }
.settings-menu button { width: 100%; display: flex; align-items: center; gap: 8px; padding: 9px; border: 0; border-radius: 6px; background: transparent; color: var(--ink-2); font-size: 11px; cursor: pointer; }
.settings-menu button:hover { background: var(--hover); }
.home-shell .topbar { height: 82px; padding: 0 32px; background: var(--surface); border-bottom: 1px solid var(--line); }
.topbar-location { display: flex; align-items: center; gap: 14px; min-width: 0; }
.product-title { color: var(--ink); font-size: 21px; font-weight: 650; letter-spacing: -.03em; white-space: nowrap; }
.product-divider { width: 1px; height: 19px; background: var(--line); }
.product-subtitle { color: var(--ink-3); font-size: 12px; white-space: nowrap; }
.top-actions { display: flex; align-items: center; gap: 16px; }
.notification-wrap { position: relative; }
.notification-button { position: relative; color: var(--ink-2); }
.notification-button > i { position: absolute; top: 6px; right: 7px; width: 5px; height: 5px; border-radius: 50%; background: var(--green); box-shadow: 0 0 0 2px var(--surface); }
.notification-panel { position: absolute; top: 42px; right: -50px; z-index: 20; width: 230px; padding: 16px; border: 1px solid var(--line); border-radius: 12px; background: var(--surface); box-shadow: var(--shadow-overlay); }
.notification-panel b { font-size: 13px; } .notification-panel p { margin: 14px 0 2px; color: var(--ink-3); font-size: 11px; }
.profile-block { display: flex; align-items: center; gap: 10px; padding-left: 16px; border-left: 1px solid var(--line); }
.profile-avatar { width: 37px; height: 37px; display: grid; place-items: center; border: 1px solid var(--line); border-radius: 50%; background: var(--inset); color: var(--ink-2); }
.profile-block > div { display: flex; flex-direction: column; gap: 3px; }
.profile-block b { color: var(--ink); font-size: 11px; font-weight: 600; }
.profile-block small { color: var(--ink-3); font-size: 9px; }
.nav-more-toggle .nav-more-chevron { margin-left: auto; transition: transform .16s var(--ease); }
.nav-more-toggle .nav-more-chevron.open { transform: rotate(90deg); }
.nav-more-group { display: flex; flex-direction: column; gap: 5px; margin-left: 15px; padding-left: 10px; border-left: 1px solid var(--line-strong); }
.nav-more-group .nav-item { padding-left: 8px; }
@media (max-width: 760px) {
  .nav-more-group { margin-left: 0; padding-left: 0; border-left: 0; }
  .home-shell .topbar { padding: 0 16px; height: 68px; }
  .product-subtitle, .product-divider, .profile-block > div { display: none; }
  .profile-block { padding-left: 10px; }
  .home-shell .brand { min-height: 68px; }
}
</style>
