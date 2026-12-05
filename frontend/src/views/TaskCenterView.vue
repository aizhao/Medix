<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, apiFetch } from '../api/client'

interface Artifact {
  id: string
  name: string
  kind?: string
  mime_type?: string
  size_bytes?: number
  metadata?: Record<string, unknown>
}

interface TaskEvent {
  seq: number
  type: string
  payload: Record<string, unknown>
  created_at?: string
}

interface TaskResult {
  answer?: string
  evidence_level?: string
  confidence?: number
  evidence_assessment?: { status?: string; reasons?: string[] }
  conflicts?: string[]
  warnings?: string[]
}

interface Task {
  id: string
  title: string
  mode: string
  status: string
  input?: string
  created_at?: string
  updated_at?: string
  used_tools?: number
  error?: string
  result?: TaskResult
  steps?: Array<{ id: string; step_id?: string; name?: string; status?: string }>
  artifacts?: Artifact[]
}

const route = useRoute()
const router = useRouter()
const tasks = ref<Task[]>([])
const loading = ref(true)
const error = ref('')
const statusFilter = ref('')
const modeFilter = ref('')
const showQuick = ref(false)
const selected = ref<Task | null>(null)
const events = ref<TaskEvent[]>([])
const detailLoading = ref(false)
const busy = ref('')
const downloading = ref('')

const terminal = new Set(['completed', 'failed', 'cancelled'])
const statusLabels: Record<string, string> = {
  queued: '排队中', running: '运行中', paused: '已暂停', waiting_approval: '待审批',
  completed: '已完成', failed: '失败', cancelled: '已取消', interrupted: '已中断',
}
const statusTone: Record<string, string> = {
  queued: 'muted', running: 'active', paused: 'warn', waiting_approval: 'warn',
  completed: 'ok', failed: 'bad', cancelled: 'muted', interrupted: 'warn',
}
const modeLabels: Record<string, string> = {
  research: '深度研究', quick: '快速问答', document: '文档分析', data: '数据分析', health: '健康',
}

const runningCount = computed(() => tasks.value.filter(task => !terminal.has(task.status)).length)
const visibleTasks = computed(() => tasks.value)
const deliverables = computed(() => (selected.value?.artifacts || []).filter(item => item.kind !== 'input'))

function statusLabel(status: string): string { return statusLabels[status] || status }
function statusKey(status: string): string { return statusTone[status] || 'muted' }
const assessmentLabels: Record<string, string> = { supported: '支持', partial: '部分支持', limited: '待补充' }
function modeLabel(mode: string): string { return modeLabels[mode] || mode }
function assessmentLabel(status: string): string { return assessmentLabels[status] || status }
function formatTime(value?: string): string {
  return value ? new Date(value).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—'
}

async function loadTasks(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const params = new URLSearchParams()
    if (statusFilter.value) params.set('status', statusFilter.value)
    if (modeFilter.value) params.set('mode', modeFilter.value)
    params.set('include_quick', String(showQuick.value || modeFilter.value === 'quick'))
    tasks.value = await api<Task[]>(`/api/v1/tasks?${params.toString()}`)
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    loading.value = false
  }
}

async function openTask(task: Task): Promise<void> {
  if (task.mode === 'research') {
    await router.push(`/research/${task.id}`)
    return
  }
  selected.value = task
  events.value = []
  if (String(route.params.taskId || '') !== String(task.id)) router.replace(`/tasks/${task.id}`)
  await loadTaskDetail(task.id)
}

async function loadTaskDetail(taskId: string): Promise<void> {
  detailLoading.value = true
  try {
    const task = await api<Task>(`/api/v1/tasks/${taskId}`)
    if (task.mode === 'research') {
      selected.value = null
      events.value = []
      await router.replace(`/research/${task.id}`)
      return
    }
    selected.value = task
    events.value = await api<TaskEvent[]>(`/api/v1/tasks/${taskId}/events?after_seq=0`)
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    detailLoading.value = false
  }
}

async function loadFromRoute(): Promise<void> {
  const taskId = String(route.params.taskId || '')
  if (!taskId) {
    selected.value = null
    events.value = []
    return
  }
  if (selected.value?.id === taskId && !detailLoading.value) return
  await loadTaskDetail(taskId)
}

function closeDetail(): void {
  const destination = '/tasks'
  selected.value = null
  events.value = []
  if (route.params.taskId) router.replace(destination)
}

async function refreshSelected(): Promise<void> {
  if (selected.value) await loadTaskDetail(selected.value.id)
}

async function act(action: 'cancel' | 'rerun' | 'delete'): Promise<void> {
  if (!selected.value) return
  const task = selected.value
  if (action === 'delete' && !window.confirm(`删除任务「${task.title}」？`)) return
  busy.value = action
  try {
    if (action === 'rerun') await api(`/api/v1/tasks/${task.id}/rerun`, { method: 'POST' })
    else if (action === 'cancel') await api(`/api/v1/tasks/${task.id}/cancel`, { method: 'POST' })
    else await api(`/api/v1/tasks/${task.id}`, { method: 'DELETE' })
    if (action === 'delete') closeDetail()
    await loadTasks()
    if (action !== 'delete') await refreshSelected()
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    busy.value = ''
  }
}

async function downloadArtifact(artifact: Artifact): Promise<void> {
  if (!selected.value) return
  downloading.value = artifact.id
  try {
    const response = await apiFetch(`/api/v1/tasks/${selected.value.id}/artifacts/${artifact.id}`)
    if (!response.ok) throw new Error('下载失败')
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = artifact.name
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    downloading.value = ''
  }
}

let timer: number | undefined
onMounted(async () => {
  await loadTasks()
  await loadFromRoute()
  timer = window.setInterval(() => {
    if (tasks.value.some(task => !terminal.has(task.status))) loadTasks()
    if (selected.value && !terminal.has(selected.value.status)) refreshSelected()
  }, 4000)
})
onUnmounted(() => { if (timer) window.clearInterval(timer) })
watch(() => route.params.taskId, loadFromRoute)
</script>

<template>
  <div class="task-page">
    <header class="task-topbar">
      <div class="task-title"><h1>任务中心</h1><span>{{ runningCount }} 个进行中 · 共 {{ tasks.length }} 个</span></div>
      <button class="refresh-btn" :disabled="loading" @click="loadTasks">刷新</button>
    </header>

    <section class="task-filters">
      <select v-model="statusFilter" aria-label="按状态筛选" @change="loadTasks">
        <option value="">全部状态</option>
        <option v-for="(label, key) in statusLabels" :key="key" :value="key">{{ label }}</option>
      </select>
      <select v-model="modeFilter" aria-label="按模式筛选" @change="loadTasks">
        <option value="">全部模式</option>
        <option v-for="(label, key) in modeLabels" :key="key" :value="key">{{ label }}</option>
      </select>
      <label class="quick-toggle"><input v-model="showQuick" type="checkbox" @change="loadTasks" /> 显示快速问答</label>
    </section>

    <p v-if="error" class="task-error" role="alert">{{ error }}</p>

    <div class="task-body">
      <section class="task-list" aria-label="任务列表">
        <div v-if="loading" class="task-empty">正在加载任务…</div>
        <div v-else-if="!visibleTasks.length" class="task-empty">暂无任务。回到工作台发起一次研究或问答即可。</div>
        <button
          v-for="task in visibleTasks"
          :key="task.id"
          class="task-card"
          :class="{ active: selected?.id === task.id }"
          @click="openTask(task)"
        >
          <div class="task-card-head">
            <span class="task-mode">{{ modeLabel(task.mode) }}</span>
            <span class="task-status" :class="statusKey(task.status)">{{ statusLabel(task.status) }}</span>
          </div>
          <b class="task-card-title">{{ task.title }}</b>
          <div class="task-card-foot">
            <span>{{ formatTime(task.created_at) }}</span>
            <span v-if="task.used_tools != null">工具 {{ task.used_tools }}</span>
          </div>
        </button>
      </section>

      <aside v-if="selected" class="task-detail" aria-label="任务详情">
        <div class="detail-head">
          <div>
            <span class="task-status" :class="statusKey(selected.status)">{{ statusLabel(selected.status) }}</span>
            <h2>{{ selected.title }}</h2>
            <p class="detail-meta">{{ modeLabel(selected.mode) }} · {{ formatTime(selected.created_at) }}</p>
          </div>
          <button class="close-detail" aria-label="关闭详情" @click="closeDetail">×</button>
        </div>

        <div class="detail-actions">
          <button v-if="!terminal.has(selected.status)" :disabled="busy === 'cancel'" @click="act('cancel')">取消</button>
          <button v-if="terminal.has(selected.status)" :disabled="busy === 'rerun'" @click="act('rerun')">重跑</button>
          <button v-if="terminal.has(selected.status)" class="danger" :disabled="busy === 'delete'" @click="act('delete')">删除</button>
        </div>

        <p v-if="selected.error" class="task-error">{{ selected.error }}</p>

        <div v-if="selected.result?.answer" class="detail-section">
          <h3>回答</h3>
          <p class="detail-answer">{{ selected.result.answer }}</p>
          <div class="result-chips">
            <span v-if="selected.result.evidence_level">证据等级 {{ selected.result.evidence_level }}</span>
            <span v-if="selected.result.confidence != null">置信度 {{ selected.result.confidence }}</span>
            <span v-if="selected.result.evidence_assessment?.status" :class="['assessment', selected.result.evidence_assessment.status]">
              证据评估 {{ assessmentLabel(selected.result.evidence_assessment.status) }}
            </span>
          </div>
        </div>

        <div v-if="deliverables.length" class="detail-section">
          <h3>交付物</h3>
          <div class="artifact-list">
            <button v-for="artifact in deliverables" :key="artifact.id" :disabled="downloading === artifact.id" @click="downloadArtifact(artifact)">
              <span class="artifact-name">{{ artifact.name }}</span>
              <span class="artifact-desc">{{ artifact.metadata?.description || artifact.mime_type }}</span>
            </button>
          </div>
        </div>

        <div v-if="selected.steps?.length" class="detail-section">
          <h3>步骤</h3>
          <ol class="step-list">
            <li v-for="step in selected.steps" :key="step.id">
              <span class="step-status" :class="statusKey(step.status || '')">{{ statusLabel(step.status || '') }}</span>
              {{ step.name || step.step_id }}
            </li>
          </ol>
        </div>

        <div class="detail-section">
          <h3>事件时间线</h3>
          <div v-if="detailLoading" class="detail-meta">正在加载事件…</div>
          <div v-else-if="!events.length" class="detail-meta">暂无事件。</div>
          <ul v-else class="event-list">
            <li v-for="event in events" :key="event.seq">
              <b>#{{ event.seq }}</b>
              <span class="event-type">{{ event.type }}</span>
              <span class="event-time">{{ formatTime(event.created_at) }}</span>
            </li>
          </ul>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.task-page { min-height: calc(100vh - 130px); color: #102d2a; }
.task-topbar { display: flex; align-items: center; gap: 16px; margin-bottom: 18px; }
.task-title { flex: 1; }
.task-title h1 { margin: 0; font-size: 22px; }
.task-title span { font-size: 12px; color: #6b7c78; }
.refresh-btn { border: 0; background: #16624f; color: #eafff7; border-radius: 9px; padding: 9px 16px; font-size: 13px; cursor: pointer; }
.refresh-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.task-filters { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
.task-filters select { border: 1px solid #d7e0dc; border-radius: 8px; padding: 8px 10px; font-size: 13px; background: #fff; }
.quick-toggle { display: flex; align-items: center; gap: 6px; font-size: 13px; color: #37474a; }
.task-error { background: #fdecea; color: #b3261e; border-radius: 9px; padding: 10px 13px; font-size: 13px; }
.task-body { display: grid; grid-template-columns: minmax(280px, 420px) 1fr; gap: 20px; align-items: start; }
.task-list { display: flex; flex-direction: column; gap: 10px; }
.task-empty { background: #fff; border: 1px dashed #cfdcd7; border-radius: 12px; padding: 28px; text-align: center; color: #6b7c78; font-size: 13px; }
.task-card { text-align: left; background: #fff; border: 1px solid #e2e8e5; border-radius: 12px; padding: 14px 16px; cursor: pointer; transition: border-color 0.15s, box-shadow 0.15s; }
.task-card:hover { border-color: #b9d4c9; }
.task-card.active { border-color: #16624f; box-shadow: 0 8px 20px rgba(16, 45, 42, 0.1); }
.task-card-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.task-mode { font-size: 11px; color: #2f7d68; background: #eaf6f0; border-radius: 6px; padding: 2px 8px; }
.task-card-title { display: block; font-size: 14px; color: #102d2a; margin-bottom: 8px; line-height: 1.4; }
.task-card-foot { display: flex; justify-content: space-between; font-size: 11px; color: #8a9995; }
.task-status { font-size: 11px; border-radius: 999px; padding: 2px 9px; font-weight: 600; }
.task-status.ok { background: #e7f6ee; color: #1c7a52; }
.task-status.active { background: #e8f0fe; color: #1a56c4; }
.task-status.warn { background: #fdf1e3; color: #a8641a; }
.task-status.bad { background: #fdecea; color: #b3261e; }
.task-status.muted { background: #eef1f0; color: #6b7c78; }
.task-detail { background: #fff; border: 1px solid #e2e8e5; border-radius: 14px; padding: 20px; box-shadow: 0 12px 30px rgba(16, 45, 42, 0.08); position: sticky; top: 20px; }
.detail-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.detail-head h2 { font-size: 18px; margin: 8px 0 4px; }
.detail-meta { font-size: 12px; color: #6b7c78; margin: 0; }
.close-detail { border: 0; background: #f0f4f3; border-radius: 8px; width: 28px; height: 28px; font-size: 16px; cursor: pointer; color: #37474a; }
.detail-actions { display: flex; gap: 8px; margin: 14px 0; }
.detail-actions button { border: 1px solid #d7e0dc; background: #fff; border-radius: 8px; padding: 7px 14px; font-size: 13px; cursor: pointer; }
.detail-actions button.danger { color: #b3261e; border-color: #f0c9c5; }
.detail-actions button:disabled { opacity: 0.5; cursor: not-allowed; }
.detail-section { border-top: 1px solid #eef1f0; padding-top: 14px; margin-top: 14px; }
.detail-section h3 { font-size: 13px; margin: 0 0 10px; color: #37474a; }
.detail-answer { white-space: pre-wrap; font-size: 13px; line-height: 1.6; color: #102d2a; max-height: 260px; overflow: auto; }
.result-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.result-chips span { font-size: 11px; background: #eef1f0; border-radius: 999px; padding: 3px 10px; color: #37474a; }
.result-chips .assessment.supported { background: #e7f6ee; color: #1c7a52; }
.result-chips .assessment.partial { background: #fdf1e3; color: #a8641a; }
.result-chips .assessment.limited { background: #eef1f0; color: #616873; }
.artifact-list, .step-list, .event-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.artifact-list button { display: flex; justify-content: space-between; gap: 10px; border: 1px solid #e2e8e5; background: #f8faf9; border-radius: 9px; padding: 9px 12px; font-size: 12px; cursor: pointer; text-align: left; }
.artifact-name { color: #16624f; font-weight: 600; }
.artifact-desc { color: #8a9995; }
.step-list li, .event-list li { display: flex; align-items: center; gap: 8px; font-size: 12px; color: #37474a; }
.step-status { font-size: 10px; border-radius: 999px; padding: 1px 8px; }
.event-type { color: #2f7d68; }
.event-time { margin-left: auto; color: #8a9995; font-size: 11px; }
@media (max-width: 900px) { .task-body { grid-template-columns: 1fr; } .task-detail { position: static; } }
</style>
