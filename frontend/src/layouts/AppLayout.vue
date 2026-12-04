<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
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
  { id: 'research', label: '深度研究', icon: 'layers', to: '/research/new' },
  { id: 'chat', label: '临床问答', icon: 'chat', to: '/chat' },
  { id: 'knowledge', label: '知识库', icon: 'library', to: '/knowledge' },
  { id: 'tasks', label: '任务中心', icon: 'gantt', to: '/tasks' },
]
const moreNav: NavItem[] = [
  { id: 'analysis', label: '数据分析', icon: 'chart', to: '/analysis' },
  { id: 'archives', label: '档案分析', icon: 'archive', to: '/archives' },
  { id: 'approvals', label: '审批中心', icon: 'shield', to: '/approvals' },
  { id: 'traces', label: '轨迹可视化', icon: 'gantt', to: '/traces' },
  { id: 'operations', label: '运行监控', icon: 'activity', to: '/operations' },
]
const navItems = [...primaryNav, ...moreNav]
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
  if (auth.isAuthenticated && !auth.user) auth.fetchMe()
})
</script>

<template>
  <div class="app-shell">
    <div v-if="sidebarOpen" class="sidebar-scrim" @click="sidebarOpen = false"></div>
    <aside class="app-sidebar" :class="{ 'is-open': sidebarOpen }" aria-label="主导航">
      <div class="brand"><div class="brand-mark"><UiIcon name="activity" :size="21" /></div><div><strong>MediX<span class="brand-beta">WORKSPACE</span></strong><span>医学证据工作台</span></div></div>
      <button class="new-chat" :disabled="sessions.busy" @click="startNew"><UiIcon name="plus" :size="17" />新建咨询<kbd>＋</kbd></button>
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
      <div class="sidebar-section">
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
      <div class="sidebar-bottom">
        <div class="workspace-avatar">M</div>
        <div><b>{{ auth.user?.username || 'MediX 工作空间' }}</b><small>可追溯的医学知识</small></div>
        <button class="icon-button" aria-label="退出登录" title="退出登录" @click="logout">⏻</button>
        <button class="icon-button theme-toggle" :aria-label="theme === 'dark' ? '切换浅色模式' : '切换深色模式'" @click="theme = theme === 'dark' ? 'light' : 'dark'"><UiIcon :name="theme === 'dark' ? 'sun' : 'moon'" :size="17" /></button>
      </div>
    </aside>
    <main class="main-area">
      <header class="topbar">
        <div class="topbar-location">
          <button class="icon-button mobile-menu" aria-label="打开导航" :aria-expanded="sidebarOpen" @click="sidebarOpen = !sidebarOpen"><UiIcon name="panel" /></button>
          <div class="breadcrumb">工作空间 <UiIcon name="chevron" :size="12" /><span>{{ pageLabel }}</span></div>
        </div>
        <div class="top-actions"><button :class="['health-pill', health]" @click="checkHealth"><i></i>{{ healthLabel }}</button><span class="topbar-divider"></span><span class="workspace-tag">MediX <span>AI</span></span></div>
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
.nav-more-toggle .nav-more-chevron { margin-left: auto; transition: transform .16s var(--ease); }
.nav-more-toggle .nav-more-chevron.open { transform: rotate(90deg); }
.nav-more-group { display: flex; flex-direction: column; gap: 5px; margin-left: 15px; padding-left: 10px; border-left: 1px solid var(--line-strong); }
.nav-more-group .nav-item { padding-left: 8px; }
@media (max-width: 760px) { .nav-more-group { margin-left: 0; padding-left: 0; border-left: 0; } }
</style>
