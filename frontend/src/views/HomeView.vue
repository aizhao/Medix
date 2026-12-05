<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import UiIcon from '../components/ui/UiIcon.vue'
import { useAuthStore } from '../stores/auth'
import { classifyQuestion, decisionSummary } from '../lib/dispatch'
import { api } from '../api/client'

interface Task { id: string; title: string; mode: string; status: string; input?: string; created_at?: string; updated_at?: string }
interface Collection { id: string; name: string; document_count: number }
interface KnowledgeDocument { category?: string; status?: string }
type Tab = 'all' | 'active' | 'completed' | 'draft'
type TaskMode = 'auto' | 'quick' | 'research'

const router = useRouter()
const auth = useAuthStore()
const question = ref('')
const override = ref<TaskMode>('auto')
const collectionId = ref('')
const collections = ref<Collection[]>([])
const tasks = ref<Task[]>([])
const documents = ref<KnowledgeDocument[]>([])
const knowledgeStats = ref<Record<string, number>>({})
const activeTab = ref<Tab>('all')
const showAdvanced = ref(false)
const submitting = ref(false)
const uploading = ref(false)
const loading = ref(true)
const loadError = ref('')
const systemOk = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
let pollTimer: number | undefined

const autoDecision = computed(() => classifyQuestion(question.value))
const effectiveMode = computed(() => (override.value === 'auto' ? autoDecision.value.mode : override.value))
const routeSummary = computed(() => decisionSummary(autoDecision.value))
const displayName = computed(() => auth.user?.username || '医生')
const canSubmit = computed(() => Boolean(question.value.trim()) && !submitting.value && !uploading.value)
const completedCount = computed(() => tasks.value.filter(task => task.status === 'completed').length)
const activeCount = computed(() => tasks.value.filter(task => ['running', 'queued', 'paused', 'waiting_approval'].includes(task.status)).length)
const availableKnowledge = computed(() => knowledgeStats.value.indexed || 0)
const tabs: Array<{ id: Tab; label: string }> = [
  { id: 'all', label: '全部' }, { id: 'active', label: '进行中' },
  { id: 'completed', label: '已完成' }, { id: 'draft', label: '草稿' },
]
const visibleTasks = computed(() => {
  if (activeTab.value === 'active') return tasks.value.filter(task => ['running', 'queued', 'paused', 'waiting_approval'].includes(task.status)).slice(0, 3)
  if (activeTab.value === 'completed') return tasks.value.filter(task => task.status === 'completed').slice(0, 3)
  if (activeTab.value === 'draft') return []
  return tasks.value.slice(0, 3)
})
const weekSummary = computed(() => {
  const now = new Date()
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - (now.getDay() + 6) % 7)
  const previousStart = new Date(start)
  previousStart.setDate(start.getDate() - 7)
  const countSince = (from: Date) => tasks.value.filter(task => !Number.isNaN(new Date(task.created_at || '').getTime()) && new Date(task.created_at || '') >= from).length
  const current = countSince(start)
  const previous = countSince(previousStart)
  return { current, delta: previous ? Math.round(((current - previous) / previous) * 100) : current ? 100 : 0 }
})
const completedDelta = computed(() => {
  const now = new Date()
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - (now.getDay() + 6) % 7)
  const previousStart = new Date(start)
  previousStart.setDate(start.getDate() - 7)
  const finished = tasks.value.filter(task => task.status === 'completed')
  const current = finished.filter(task => new Date(task.updated_at || task.created_at || '') >= start).length
  const previous = finished.filter(task => {
    const date = new Date(task.updated_at || task.created_at || '')
    return date >= previousStart && date < start
  }).length
  return previous ? Math.round(((current - previous) / previous) * 100) : current ? 100 : 0
})
const knowledgeOverview = computed(() => [
  { icon: 'book', color: 'blue', name: '医学文献库', count: documents.value.filter(doc => doc.category === 'research').length },
  { icon: 'shield', color: 'green', name: '临床指南库', count: documents.value.filter(doc => doc.category === 'clinical_guideline').length },
  { icon: 'database', color: 'purple', name: '临床知识库', count: documents.value.filter(doc => ['drug_label', 'textbook'].includes(doc.category || '')).length },
  { icon: 'users', color: 'orange', name: '科研数据集', count: collections.value.length },
])

function notify(message: string, type = 'success'): void {
  window.dispatchEvent(new CustomEvent('medix-home-toast', { detail: { message, type } }))
}
async function loadDashboard(silent = false): Promise<void> {
  if (!silent) loading.value = true
  const results = await Promise.allSettled([
    api<Task[]>('/api/v1/tasks?include_quick=true'), api<Collection[]>('/api/v1/knowledge/collections'),
    api<Record<string, number>>('/api/v1/knowledge/stats'), api<KnowledgeDocument[]>('/api/v1/knowledge/documents'),
    api<{ status?: string }>('/api/v1/health'),
  ])
  if (results[0].status === 'fulfilled') tasks.value = results[0].value
  if (results[1].status === 'fulfilled') collections.value = results[1].value
  if (results[2].status === 'fulfilled') knowledgeStats.value = results[2].value
  if (results[3].status === 'fulfilled') documents.value = results[3].value
  systemOk.value = results[4].status === 'fulfilled' && results[4].value.status === 'ok'
  loadError.value = results[0].status === 'rejected' ? '任务数据加载失败，请稍后重试' : ''
  loading.value = false
}
async function dispatch(): Promise<void> {
  const text = question.value.trim()
  if (!text || submitting.value) return
  submitting.value = true
  try {
    const task = await api<Task>('/api/v1/tasks', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text, mode: effectiveMode.value, collection_id: collectionId.value || undefined }),
    })
    router.push(effectiveMode.value === 'research' ? `/research/${task.id}` : `/tasks/${task.id}`)
  } catch (error) { notify((error as Error).message, 'error') } finally { submitting.value = false }
}
function chooseFile(): void { fileInput.value?.click() }
async function uploadFile(file: File): Promise<void> {
  uploading.value = true
  try {
    const form = new FormData()
    form.append('file', file)
    const upload = await api<{ upload_id: string }>('/api/v1/tasks/uploads', { method: 'POST', body: form })
    const task = await api<Task>('/api/v1/tasks', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: 'document', upload_id: upload.upload_id, message: question.value.trim() || `请分析文档「${file.name}」`, collection_id: collectionId.value || undefined }),
    })
    router.push(`/tasks/${task.id}`)
  } catch (error) { notify((error as Error).message, 'error') } finally {
    uploading.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}
function onFileChange(event: Event): void {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (file) void uploadFile(file)
}
function openTask(task: Task): void { router.push(task.mode === 'research' ? `/research/${task.id}` : `/tasks/${task.id}`) }
function taskDescription(task: Task): string { return task.input || task.title }
function modeLabel(mode: string): string {
  return ({ quick: '智能咨询', research: '深度研究', document: '档案分析', data: '数据分析', health: '健康评估' } as Record<string, string>)[mode] || mode
}
function taskStatus(status: string): { label: string; class: string } {
  const labels: Record<string, [string, string]> = {
    queued: ['排队中', 'running'], running: ['进行中', 'running'], paused: ['已暂停', 'running'], waiting_approval: ['待审批', 'running'],
    completed: ['已完成', 'completed'], failed: ['失败', 'failed'], cancelled: ['已取消', 'failed'], interrupted: ['已中断', 'failed'],
  }
  const [label, className] = labels[status] || [status, 'running']
  return { label, class: className }
}
function taskIcon(mode: string): string {
  return ({ research: 'book', quick: 'chat', document: 'fileText', data: 'chart', health: 'heart' } as Record<string, string>)[mode] || 'fileText'
}
function relativeTime(value?: string): string {
  if (!value) return '刚刚'
  const diff = Date.now() - new Date(value).getTime()
  if (Number.isNaN(diff)) return '刚刚'
  const minutes = Math.floor(diff / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  return hours < 24 ? `${hours} 小时前` : `${Math.floor(hours / 24)} 天前`
}
function fillQuestion(text: string): void { question.value = text }
function forwardToast(event: Event): void { notify((event as CustomEvent).detail.message, (event as CustomEvent).detail.type) }

onMounted(() => {
  window.addEventListener('medix-toast', forwardToast as EventListener)
  void loadDashboard()
  pollTimer = window.setInterval(() => { if (activeCount.value) void loadDashboard(true) }, 30000)
})
onUnmounted(() => {
  window.removeEventListener('medix-toast', forwardToast as EventListener)
  if (pollTimer) window.clearInterval(pollTimer)
})
</script>

<template>
  <section class="home-dashboard">
    <div class="dashboard-grid">
      <div class="dashboard-main">
        <header class="welcome-row">
          <div>
            <div class="eyebrow">MEDIX · EVIDENCE WORKSPACE</div>
            <h1>您好，{{ displayName }}</h1>
            <p>欢迎使用 MediX，您的专业医疗 AI 研究与分析助手</p>
          </div>
          <div class="welcome-visual" aria-hidden="true">
            <div class="pulse-ring"><UiIcon name="heart" :size="38" /></div>
            <span class="visual-card visual-card-one"><UiIcon name="flask" :size="17" /></span>
            <span class="visual-card visual-card-two"><UiIcon name="activity" :size="17" /></span>
          </div>
        </header>

        <form class="command-card" @submit.prevent="dispatch">
          <label class="command-input">
            <UiIcon name="sparkles" :size="19" />
            <textarea v-model="question" rows="3" maxlength="4000" aria-label="研究问题" placeholder="今天想完成什么任务？请输入研究问题、上传文档或描述分析目标"></textarea>
          </label>
          <div class="command-actions">
            <input ref="fileInput" type="file" hidden @change="onFileChange">
            <button type="button" class="command-tool" :disabled="uploading" @click="chooseFile"><UiIcon name="paperclip" :size="15" />{{ uploading ? '上传中…' : '上传文件' }}<UiIcon name="chevron" :size="12" /></button>
            <label class="command-tool select-tool">
              <UiIcon name="database" :size="15" />
              <select v-model="collectionId" aria-label="选择知识源">
                <option value="">选择知识源</option>
                <option v-for="collection in collections" :key="collection.id" :value="collection.id">{{ collection.name }}</option>
              </select>
            </label>
            <div class="advanced-wrap">
              <button type="button" class="command-tool" :aria-expanded="showAdvanced" @click="showAdvanced = !showAdvanced"><UiIcon name="sliders" :size="15" />高级设置</button>
              <div v-if="showAdvanced" class="advanced-panel">
                <label>处理方式<select v-model="override"><option value="auto">自动判断</option><option value="quick">快速循证问答</option><option value="research">深度研究</option></select></label>
                <p>{{ override === 'auto' ? routeSummary : override === 'research' ? '手动选择：系统检索、证据整合与完整研究交付' : '手动选择：快速获取带引用的专业解答' }}</p>
              </div>
            </div>
            <button class="start-button" type="submit" :disabled="!canSubmit"><UiIcon name="send" :size="15" />{{ submitting ? '创建中…' : '开始任务' }}</button>
          </div>
          <div class="command-examples"><span>试试</span><button v-for="example in ['心衰患者最新治疗证据', '体检报告异常指标解读', '对比不同降压方案']" :key="example" type="button" @click="fillQuestion(example)">{{ example }}</button></div>
        </form>

        <section class="quick-section">
          <div class="section-heading"><h2>快速开始</h2><button @click="router.push('/tasks')">更多功能 <UiIcon name="right" :size="13" /></button></div>
          <div class="quick-grid">
            <button class="quick-card" @click="fillQuestion('请解答这个临床问题')"><span class="quick-icon blue"><UiIcon name="chat" :size="22" /></span><span class="quick-copy"><b>智能咨询</b><small>快速获取专业医疗解答<br>与临床建议</small></span><UiIcon class="quick-arrow" name="right" :size="16" /></button>
            <button class="quick-card" @click="router.push('/research/new')"><span class="quick-icon green"><UiIcon name="search" :size="22" /></span><span class="quick-copy"><b>深度研究</b><small>系统性文献检索、证据<br>整合与研究分析</small></span><UiIcon class="quick-arrow" name="right" :size="16" /></button>
            <button class="quick-card" @click="router.push('/archives')"><span class="quick-icon orange"><UiIcon name="folder" :size="22" /></span><span class="quick-copy"><b>档案分析</b><small>解析病历、体检报告等<br>医疗档案</small></span><UiIcon class="quick-arrow" name="right" :size="16" /></button>
            <button class="quick-card" @click="router.push('/analysis')"><span class="quick-icon purple"><UiIcon name="chart" :size="22" /></span><span class="quick-copy"><b>数据分析</b><small>临床或科研数据的<br>统计分析与可视化</small></span><UiIcon class="quick-arrow" name="right" :size="16" /></button>
          </div>
        </section>

        <section class="recent-section">
          <div class="section-heading recent-heading">
            <h2>最近任务</h2>
            <div class="task-tabs" role="tablist" aria-label="任务状态"><button v-for="tab in tabs" :key="tab.id" :class="{ active: activeTab === tab.id }" role="tab" :aria-selected="activeTab === tab.id" @click="activeTab = tab.id">{{ tab.label }}</button></div>
            <button class="all-tasks" @click="router.push('/tasks')">查看任务中心 <UiIcon name="right" :size="13" /></button>
          </div>
          <div v-if="loading" class="task-empty">正在加载任务…</div>
          <div v-else-if="loadError" class="task-empty error"><UiIcon name="activity" :size="18" />{{ loadError }}<button @click="loadDashboard()">重试</button></div>
          <div v-else-if="!visibleTasks.length" class="task-empty">
            <span class="empty-icon"><UiIcon name="gantt" :size="24" /></span><b>{{ activeTab === 'draft' ? '暂无草稿' : '暂无任务' }}</b><p>{{ activeTab === 'draft' ? '保存的任务草稿会显示在这里' : '从上方输入问题，开始您的第一个医疗 AI 任务' }}</p>
          </div>
          <div v-else class="task-list">
            <article v-for="task in visibleTasks" :key="task.id" class="task-row">
              <span class="task-type-icon" :class="task.mode"><UiIcon :name="taskIcon(task.mode)" :size="20" /></span>
              <div class="task-info">
                <button class="task-title" @click="openTask(task)">{{ task.title }}</button><p>{{ taskDescription(task) }}</p>
                <div class="task-meta">
                  <span class="task-mode">{{ modeLabel(task.mode) }}</span>
                  <span v-if="task.mode === 'research'" class="task-mode secondary">文献综述</span><span v-else-if="task.mode === 'document'" class="task-mode secondary">健康评估</span><span v-else-if="task.mode === 'data'" class="task-mode secondary">疗效评估</span>
                  <span class="task-time">更新于 {{ relativeTime(task.updated_at || task.created_at) }}</span>
                </div>
              </div>
              <span class="task-status" :class="taskStatus(task.status).class"><i></i>{{ taskStatus(task.status).label }}</span>
              <button class="task-action" @click="openTask(task)">{{ task.status === 'completed' ? '查看报告' : '继续' }}</button>
              <button class="task-more" aria-label="查看任务详情" @click="openTask(task)"><UiIcon name="more" :size="17" /></button>
            </article>
          </div>
        </section>
      </div>

      <aside class="dashboard-rail">
        <section class="rail-card overview-card">
          <div class="rail-heading"><h2>工作概览</h2><UiIcon name="trend" :size="17" /></div>
          <div class="overview-item"><span class="overview-icon blue"><UiIcon name="fileText" :size="19" /></span><div><small>本周任务数</small><b>{{ weekSummary.current }}<em>个任务</em></b></div><span class="delta up"><UiIcon name="trend" :size="12" />{{ weekSummary.delta >= 0 ? '+' : '' }}{{ weekSummary.delta }}%</span></div>
          <div class="overview-item"><span class="overview-icon green"><UiIcon name="checkCircle" :size="19" /></span><div><small>已完成任务</small><b>{{ completedCount }}<em>个任务</em></b></div><span class="delta up"><UiIcon name="trend" :size="12" />{{ completedDelta }}%</span></div>
          <div class="overview-item"><span class="overview-icon purple"><UiIcon name="layers" :size="19" /></span><div><small>可用知识源</small><b>{{ availableKnowledge }}<em>份资料</em></b></div><span class="delta note">持续更新</span></div>
          <div class="agent-status"><span>Agent 运行状态</span><b :class="{ offline: !systemOk }"><i></i>{{ systemOk ? '正常运行' : '连接异常' }}</b></div>
        </section>
        <section class="rail-card knowledge-card">
          <div class="rail-heading"><h2>知识源概览</h2><button @click="router.push('/knowledge')">查看全部 <UiIcon name="right" :size="12" /></button></div>
          <button v-for="source in knowledgeOverview" :key="source.name" class="knowledge-source" @click="router.push('/knowledge')"><span class="source-icon" :class="source.color"><UiIcon :name="source.icon" :size="18" /></span><b>{{ source.name }}</b><span>{{ source.count.toLocaleString() }}{{ source.name === '临床知识库' ? ' 个' : ' 份' }}</span></button>
        </section>
        <section class="studio-card">
          <span class="studio-badge"><UiIcon name="bot" :size="22" /></span><h2>构建专属医疗 Agent</h2><p>基于专业知识与个人工作流<br>打造您的定制化智能体</p><button disabled><UiIcon name="sparkles" :size="14" />即将上线</button><UiIcon class="studio-decoration" name="bot" :size="92" />
        </section>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.home-dashboard { --dash-bg:var(--page); --dash-surface:var(--surface); --dash-ink:var(--ink); --dash-muted:var(--ink-2); --dash-line:var(--line); --dash-green:var(--green); --dash-green-dark:var(--green); --dash-mint:var(--green-tint); min-height:100%; padding:32px; background:var(--dash-bg); color:var(--dash-ink); }
.dashboard-grid { max-width:1440px; margin:0 auto; display:grid; grid-template-columns:minmax(0,1fr) 300px; gap:24px; }
.dashboard-main { min-width:0; display:flex; flex-direction:column; gap:26px; }
.welcome-row { min-height:94px; display:flex; align-items:center; justify-content:space-between; padding:0 8px 0 2px; }
.eyebrow { color:var(--ink-3); font-size:10px; font-weight:500; letter-spacing:.16em; margin-bottom:9px; }
.welcome-row h1 { margin:0; font-size:28px; font-weight:600; letter-spacing:-.03em; }
.welcome-row p { margin:8px 0 0; color:var(--dash-muted); font-size:13px; }
.welcome-visual { position:relative; width:160px; height:94px; flex:none; background:radial-gradient(ellipse at center,var(--hover) 0%,transparent 70%); }
.pulse-ring { position:absolute; inset:4px 30px; display:grid; place-items:center; color:var(--ink); border:1px solid var(--line); border-radius:50%; background:var(--surface); box-shadow:0 2px 2px #18233604,0 6px 16px #18233605; }
.pulse-ring::after { content:''; position:absolute; width:62px; height:1px; background:linear-gradient(90deg,transparent,var(--line-strong),transparent); transform:rotate(-35deg); }
.visual-card { position:absolute; display:grid; place-items:center; width:34px; height:34px; border-radius:10px; background:var(--surface); color:var(--ink-2); border:1px solid var(--line); box-shadow:var(--shadow); }
.visual-card-one { top:4px; right:9px; } .visual-card-two { bottom:2px; left:14px; color:var(--ink-3); }
.command-card { background:var(--dash-surface); border:1px solid var(--dash-line); border-radius:16px; padding:21px 22px 16px; box-shadow:0 4px 20px rgba(35,63,54,.035); }
.command-input { display:flex; gap:12px; align-items:flex-start; }
.command-input > .ui-icon { margin-top:6px; color:var(--ink-2); flex:none; }
.command-input textarea { width:100%; border:0; outline:0; resize:vertical; min-height:66px; padding:3px 0; background:transparent; color:var(--dash-ink); font-size:14px; line-height:1.8; }
.command-input textarea::placeholder { color:var(--ink-3); }
.command-actions { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-top:14px; }
.command-tool { height:34px; display:inline-flex; align-items:center; gap:6px; padding:0 10px; border:1px solid var(--line); border-radius:8px; background:var(--surface); color:var(--ink-2); font-size:11px; cursor:pointer; }
.command-tool:hover { border-color:var(--line-strong); background:var(--hover); color:var(--ink); }
.select-tool { padding-right:5px; } .select-tool select { max-width:150px; border:0; outline:0; background:transparent; color:inherit; font-size:11px; cursor:pointer; }
.advanced-wrap { position:relative; }
.advanced-panel { position:absolute; top:42px; left:0; z-index:5; width:280px; padding:15px; border:1px solid var(--line); border-radius:12px; background:var(--surface); box-shadow:var(--shadow-overlay); }
.advanced-panel label { display:flex; flex-direction:column; gap:8px; font-size:12px; font-weight:600; }
.advanced-panel select { height:34px; border:1px solid var(--line-strong); border-radius:7px; padding:0 8px; background:var(--surface); color:var(--ink); }
.advanced-panel p { margin:10px 0 0; color:var(--dash-muted); font-size:11px; line-height:1.6; }
.start-button { margin-left:auto; height:36px; display:inline-flex; align-items:center; gap:7px; padding:0 17px; border:0; border-radius:9px; background:var(--ink); color:var(--surface); font-size:12px; font-weight:600; cursor:pointer; }
.start-button:hover { opacity:.85; } .start-button:disabled { opacity:.45; cursor:not-allowed; }
.command-examples { display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-top:15px; padding-top:12px; border-top:1px solid var(--line); }
.command-examples > span { color:var(--ink-3); font-size:10px; margin-right:2px; }
.command-examples button { border:0; border-radius:6px; padding:4px 8px; background:var(--inset); color:var(--ink-2); font-size:10px; cursor:pointer; }
.command-examples button:hover { background:var(--hover-2); color:var(--ink); }
.section-heading { display:flex; align-items:center; justify-content:space-between; margin-bottom:13px; }
.section-heading h2,.rail-heading h2 { margin:0; font-size:15px; font-weight:600; }
.section-heading > button { display:inline-flex; align-items:center; gap:4px; border:0; background:transparent; color:var(--dash-muted); font-size:11px; cursor:pointer; }
.quick-grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:12px; }
.quick-card { position:relative; min-width:0; display:flex; flex-direction:column; align-items:flex-start; gap:12px; padding:17px 15px 14px; border:1px solid var(--line); border-radius:10px; background:var(--surface); text-align:left; cursor:pointer; box-shadow:var(--shadow); transition:border-color .18s,transform .18s,background .18s; }
.quick-card:hover { border-color:var(--line-strong); background:var(--hover); transform:translateY(-2px); color:var(--ink); }
.quick-icon { width:39px; height:39px; display:grid; place-items:center; border-radius:10px; }
.blue,.green,.purple,.orange { color:var(--ink-2); background:var(--inset); }
.quick-copy { display:flex; flex-direction:column; gap:6px; } .quick-copy b { font-size:13px; font-weight:600; } .quick-copy small { color:var(--dash-muted); font-size:10px; line-height:1.7; }
.quick-arrow { position:absolute; right:13px; top:24px; color:var(--ink-3); }
.recent-heading { gap:18px; margin-bottom:12px; } .recent-heading h2 { margin-right:auto; }
.task-tabs { display:flex; align-items:center; gap:3px; }
.task-tabs button { border:0; border-radius:6px; padding:5px 9px; background:transparent; color:var(--dash-muted); font-size:11px; cursor:pointer; }
.task-tabs button.active { background:var(--inset); color:var(--ink); font-weight:600; } .all-tasks { white-space:nowrap; }
.task-list { border:1px solid var(--dash-line); border-radius:13px; overflow:hidden; background:var(--dash-surface); }
.task-row { display:flex; align-items:center; gap:13px; min-height:100px; padding:17px 18px; border-bottom:1px solid var(--line); }
.task-row:last-child { border-bottom:0; } .task-row:hover { background:var(--inset); }
.task-type-icon { width:41px; height:45px; display:grid; place-items:center; flex:none; border-radius:9px; color:var(--ink-2); background:var(--inset); border:1px solid var(--line); }
.task-info { flex:1; min-width:0; }
.task-title { display:block; max-width:100%; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; padding:0; border:0; background:transparent; color:var(--dash-ink); font-size:13px; font-weight:600; text-align:left; cursor:pointer; }
.task-title:hover { color:var(--dash-green); }
.task-info p { margin:5px 0 7px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:var(--dash-muted); font-size:10px; }
.task-meta { display:flex; align-items:center; gap:6px; }
.task-mode { padding:2px 6px; border-radius:4px; background:var(--inset); color:var(--ink-2); font-size:9px; } .task-mode.secondary { background:var(--hover); color:var(--ink-3); }
.task-time { margin-left:4px; color:#a0aaa6; font-size:9px; }
.task-status { min-width:62px; display:inline-flex; align-items:center; gap:5px; font-size:10px; }
.task-status i { width:5px; height:5px; border-radius:50%; background:var(--green); } .task-status.running { color:var(--accent-ink); } .task-status.running i { background:var(--accent); } .task-status.failed { color:var(--red); } .task-status.failed i { background:var(--red); }
.task-action { flex:none; padding:5px 10px; border:1px solid var(--line); border-radius:6px; background:var(--surface); color:var(--ink-2); font-size:10px; cursor:pointer; }
.task-action:hover { border-color:var(--line-strong); color:var(--ink); }
.task-more { display:grid; place-items:center; padding:3px; border:0; background:transparent; color:var(--ink-3); cursor:pointer; }
.task-empty { min-height:190px; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:7px; padding:25px; border:1px dashed var(--line-strong); border-radius:13px; background:var(--surface); color:var(--dash-muted); font-size:12px; text-align:center; }
.task-empty.error { color:var(--red); } .task-empty.error button { margin-left:8px; border:0; background:transparent; color:var(--accent-ink); cursor:pointer; }
.empty-icon { width:48px; height:48px; display:grid; place-items:center; margin-bottom:3px; border:1px solid var(--line); border-radius:14px; background:var(--inset); color:var(--ink-3); }
.task-empty b { color:var(--ink-2); font-size:13px; } .task-empty p { margin:0; font-size:11px; }
.dashboard-rail { display:flex; flex-direction:column; gap:18px; }
.rail-card { padding:19px; border:1px solid var(--dash-line); border-radius:14px; background:var(--dash-surface); box-shadow:0 4px 18px rgba(35,63,54,.025); }
.rail-heading { display:flex; align-items:center; justify-content:space-between; margin-bottom:17px; }
.rail-heading > .ui-icon { color:var(--ink-3); } .rail-heading > button { display:inline-flex; align-items:center; gap:2px; border:0; background:transparent; color:var(--ink-3); font-size:9px; cursor:pointer; }
.overview-item { display:flex; align-items:center; gap:11px; padding:12px 0; border-bottom:1px solid var(--line); }
.overview-icon { width:38px; height:38px; display:grid; place-items:center; flex:none; border-radius:10px; }
.overview-item > div { display:flex; flex-direction:column; gap:4px; } .overview-item small { color:var(--dash-muted); font-size:10px; } .overview-item b { font-size:20px; line-height:1; font-weight:600; }
.overview-item em { margin-left:5px; color:var(--ink-3); font-size:9px; font-style:normal; font-weight:400; }
.delta { margin-left:auto; display:inline-flex; align-items:center; gap:2px; font-size:9px; white-space:nowrap; } .delta.up { color:var(--green); } .delta.note { color:var(--ink-3); }
.agent-status { display:flex; align-items:center; justify-content:space-between; padding-top:15px; font-size:10px; color:var(--dash-muted); }
.agent-status b { display:inline-flex; align-items:center; gap:5px; color:var(--green); font-weight:500; }
.agent-status b i { width:6px; height:6px; border-radius:50%; background:var(--green); box-shadow:0 0 0 3px var(--green-tint); } .agent-status b.offline { color:var(--red); } .agent-status b.offline i { background:var(--red); box-shadow:0 0 0 3px var(--hover); }
.knowledge-source { width:100%; display:flex; align-items:center; gap:10px; padding:10px 0; border:0; background:transparent; color:var(--dash-ink); cursor:pointer; }
.knowledge-source:hover b { color:var(--dash-green); } .source-icon { width:31px; height:31px; display:grid; place-items:center; flex:none; border-radius:8px; }
.knowledge-source b { font-size:11px; font-weight:500; } .knowledge-source > span:last-child { margin-left:auto; color:var(--ink-2); font-size:11px; }
.studio-card { position:relative; overflow:hidden; min-height:190px; padding:22px; border:1px solid var(--line); border-radius:14px; background:var(--inset); }
.studio-badge { width:39px; height:39px; display:grid; place-items:center; border:1px solid var(--line); border-radius:11px; background:var(--surface); color:var(--ink); box-shadow:var(--shadow); }
.studio-card h2 { position:relative; z-index:1; margin:15px 0 7px; font-size:15px; font-weight:600; } .studio-card p { position:relative; z-index:1; margin:0; color:var(--ink-3); font-size:10px; line-height:1.8; }
.studio-card button { position:relative; z-index:1; display:inline-flex; align-items:center; gap:5px; margin-top:16px; padding:7px 11px; border:1px solid var(--line-strong); border-radius:7px; background:var(--surface); color:var(--ink-2); font-size:10px; }
.studio-decoration { position:absolute; right:-20px; bottom:-16px; color:var(--line); transform:rotate(-9deg); }
@media (max-width:1240px) { .dashboard-grid { grid-template-columns:minmax(0,1fr) 270px; gap:18px; } .home-dashboard { padding:26px 22px; } .quick-grid { grid-template-columns:repeat(2,minmax(0,1fr)); } .quick-card { flex-direction:row; align-items:center; } .quick-arrow { display:none; } }
@media (max-width:1020px) { .dashboard-grid { grid-template-columns:minmax(0,1fr); } .dashboard-rail { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); } .studio-card { grid-column:1/-1; min-height:165px; } .welcome-visual { margin-right:20px; } }
@media (max-width:720px) {
  .home-dashboard { padding:20px 15px 35px; } .dashboard-main { gap:22px; } .welcome-row { min-height:78px; } .welcome-row h1 { font-size:23px; } .welcome-row p { font-size:11px; } .welcome-visual { display:none; }
  .command-card { padding:17px 15px 14px; } .command-actions { gap:7px; } .command-tool { padding:0 8px; } .start-button { width:100%; justify-content:center; margin-left:0; }
  .recent-heading { flex-wrap:wrap; gap:9px; } .recent-heading h2 { width:100%; } .all-tasks { margin-left:auto; }
  .task-row { align-items:flex-start; flex-wrap:wrap; gap:10px; padding:15px; } .task-info { flex-basis:calc(100% - 55px); } .task-status { margin-left:51px; } .task-action { margin-left:auto; } .task-more { display:none; }
  .dashboard-rail { grid-template-columns:minmax(0,1fr); } .studio-card { grid-column:auto; }
}
@media (max-width:430px) { .quick-grid { grid-template-columns:minmax(0,1fr); } .quick-card { padding:14px; } .select-tool select { max-width:125px; } .command-examples button { font-size:9px; } .task-time { display:none; } }
</style>
