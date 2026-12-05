<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import UiIcon from '../components/ui/UiIcon.vue'
import ResearchWorkbench, { type ResearchTask } from '../components/ResearchWorkbench.vue'
import { api, apiFetch } from '../api/client'

interface Task extends ResearchTask {}
interface Collection { id: string; name: string; document_count: number }
interface TaskEvent { seq: number; type: string; payload: Record<string, unknown>; created_at?: string }

const route = useRoute()
const router = useRouter()
const question = ref('')
const title = ref('')
const collectionId = ref('')
const collections = ref<Collection[]>([])
const tasks = ref<Task[]>([])
const selected = ref<Task | null>(null)
const events = ref<TaskEvent[]>([])
const loading = ref(true)
const detailLoading = ref(false)
const submitting = ref(false)
const busy = ref('')
const downloading = ref('')
const showSettings = ref(false)
const error = ref('')
const listError = ref('')

const terminal = new Set(['completed', 'failed', 'cancelled'])
const statusLabels: Record<string, string> = {
  queued: '排队中', running: '运行中', paused: '已暂停', waiting_approval: '待审批',
  completed: '已完成', failed: '失败', cancelled: '已取消', interrupted: '已中断',
}
const statusTones: Record<string, string> = {
  queued: 'muted', running: 'active', paused: 'warn', waiting_approval: 'warn',
  completed: 'ok', failed: 'bad', cancelled: 'muted', interrupted: 'warn',
}
const suggestions = [
  { icon: 'book', title: '系统综述', text: 'SGLT2 抑制剂治疗射血分数降低心衰的疗效与安全性' },
  { icon: 'shield', title: '指南与共识', text: '汇总最新指南对某干预的推荐强度与适用人群' },
  { icon: 'chart', title: '证据比较', text: '比较不同治疗方案的关键结局、亚组与安全性证据' },
]
const recentTasks = computed(() => tasks.value.filter(task => task.mode === 'research').slice(0, 8))
const activeCount = computed(() => tasks.value.filter(task => task.mode === 'research' && !terminal.has(task.status)).length)
const canSubmit = computed(() => Boolean(question.value.trim()) && !submitting.value)

function statusLabel(status: string): string { return statusLabels[status] || status }
function statusTone(status: string): string { return statusTones[status] || 'muted' }
function formatTime(value?: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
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
function upsertTask(task: Task): void {
  const index = tasks.value.findIndex(item => item.id === task.id)
  if (index >= 0) tasks.value[index] = task
  else tasks.value = [task, ...tasks.value]
}
async function loadTasks(silent = false): Promise<void> {
  if (!silent) loading.value = true
  listError.value = ''
  try {
    tasks.value = await api<Task[]>('/api/v1/tasks?mode=research&include_quick=true')
  } catch (cause) {
    listError.value = (cause as Error).message
  } finally {
    loading.value = false
  }
}
async function loadCollections(): Promise<void> {
  try { collections.value = await api<Collection[]>('/api/v1/knowledge/collections') }
  catch { collections.value = [] }
}
async function submit(): Promise<void> {
  const text = question.value.trim()
  if (!text || submitting.value) return
  submitting.value = true
  error.value = ''
  try {
    const task = await api<Task>('/api/v1/tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message: text,
        mode: 'research',
        title: title.value.trim() || undefined,
        collection_id: collectionId.value || undefined,
      }),
    })
    question.value = ''
    title.value = ''
    await router.push(`/research/${task.id}`)
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    submitting.value = false
  }
}
async function loadTaskDetail(taskId: string): Promise<void> {
  detailLoading.value = true
  error.value = ''
  try {
    const task = await api<Task>(`/api/v1/tasks/${taskId}`)
    if (task.mode !== 'research') throw new Error('该任务不是深度研究任务')
    selected.value = task
    upsertTask(task)
    events.value = await api<TaskEvent[]>(`/api/v1/tasks/${taskId}/events?after_seq=0`)
  } catch (cause) {
    selected.value = null
    events.value = []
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
    error.value = ''
    return
  }
  if (selected.value?.id === taskId && !detailLoading.value) return
  await loadTaskDetail(taskId)
}
function closeDetail(): void {
  selected.value = null
  events.value = []
  error.value = ''
  if (route.params.taskId) router.replace('/research')
}
async function refreshSelected(): Promise<void> {
  if (selected.value) await loadTaskDetail(selected.value.id)
}
async function openTask(task: Task): Promise<void> {
  if (String(route.params.taskId || '') === task.id) return
  await router.push(`/research/${task.id}`)
}
async function act(action: 'cancel' | 'rerun' | 'delete'): Promise<void> {
  if (!selected.value) return
  const task = selected.value
  if (action === 'delete' && !window.confirm(`删除研究任务「${task.title}」？`)) return
  busy.value = action
  error.value = ''
  try {
    if (action === 'rerun') await api(`/api/v1/tasks/${task.id}/rerun`, { method: 'POST' })
    else if (action === 'cancel') await api(`/api/v1/tasks/${task.id}/cancel`, { method: 'POST' })
    else await api(`/api/v1/tasks/${task.id}`, { method: 'DELETE' })
    if (action === 'delete') {
      tasks.value = tasks.value.filter(item => item.id !== task.id)
      closeDetail()
    } else {
      await refreshSelected()
    }
    await loadTasks(true)
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    busy.value = ''
  }
}
async function downloadArtifact(artifact: { id: string; name: string }): Promise<void> {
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
function fillQuestion(text: string): void { question.value = text }

let timer: number | undefined
onMounted(async () => {
  await Promise.all([loadTasks(), loadCollections(), loadFromRoute()])
  timer = window.setInterval(() => {
    if (selected.value && !terminal.has(selected.value.status)) void refreshSelected()
    if (activeCount.value) void loadTasks(true)
  }, 4000)
})
onUnmounted(() => { if (timer) window.clearInterval(timer) })
watch(() => route.params.taskId, loadFromRoute)
</script>

<template>
  <ResearchWorkbench
    v-if="selected"
    :task="selected"
    :events="events"
    :loading="detailLoading"
    :busy="busy"
    :downloading="downloading"
    @close="closeDetail"
    @refresh="refreshSelected"
    @action="act"
    @download="downloadArtifact"
  >
    <p v-if="error" class="workbench-error" role="alert">{{ error }}</p>
  </ResearchWorkbench>

  <section v-else class="research-page">
    <header class="page-heading">
      <div><div class="eyebrow">MEDIX · AGENT RESEARCH</div><h1>深度研究</h1><p>提出临床或科研问题，Agent 会动态制定并持续修订研究计划。</p></div>
      <span class="active-badge"><i></i>{{ activeCount }} 个研究进行中</span>
    </header>

    <div v-if="route.params.taskId && detailLoading" class="route-state">正在加载研究任务…</div>
    <div v-else-if="route.params.taskId && error" class="route-state error">
      <UiIcon name="activity" :size="24" /><b>无法打开研究任务</b><p>{{ error }}</p>
      <button @click="closeDetail">返回深度研究</button>
    </div>

    <template v-else>
      <div class="research-hero">
        <div class="hero-mark"><UiIcon name="sparkles" :size="25" /></div>
        <h2>今天想深入研究什么？</h2>
        <p>从一个问题开始。Planner 先拆解目标，检索 Agent 根据证据缺口调整计划，所有结论保留引用核验与待核验标注。</p>
        <form class="research-composer" @submit.prevent="submit">
          <label class="question-field">
            <span class="sr-only">研究问题</span>
            <textarea v-model="question" rows="4" maxlength="8000" placeholder="例如：请系统综述 SGLT2 抑制剂在射血分数降低的心力衰竭患者中的疗效与安全性证据"></textarea>
          </label>
          <div class="composer-actions">
            <label class="collection-select"><UiIcon name="database" :size="15" /><select v-model="collectionId" aria-label="选择知识集合"><option value="">全部可用资料</option><option v-for="collection in collections" :key="collection.id" :value="collection.id">{{ collection.name }}（{{ collection.document_count }}）</option></select></label>
            <button type="button" class="settings-button" :aria-expanded="showSettings" @click="showSettings = !showSettings"><UiIcon name="sliders" :size="15" />研究设置</button>
            <button class="start-button" type="submit" :disabled="!canSubmit"><UiIcon name="send" :size="15" />{{ submitting ? '创建中…' : '开始研究' }}</button>
          </div>
          <label v-if="showSettings" class="title-field"><span>任务标题 <small>可选</small></span><input v-model="title" maxlength="60" placeholder="默认取研究问题前 60 字" /></label>
        </form>
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <div class="suggestion-grid">
          <button v-for="item in suggestions" :key="item.title" @click="fillQuestion(item.text)"><span class="suggestion-icon"><UiIcon :name="item.icon" :size="18" /></span><span><b>{{ item.title }}</b><small>{{ item.text }}</small></span><UiIcon name="right" :size="14" /></button>
        </div>
        <div class="safety-note"><UiIcon name="shield" :size="14" /><span>动态计划不改变安全边界：检索范围受权限隔离，证据用于增强生成，支持不足的内容会标注待核验，高风险决策仍需医生或药师复核。</span></div>
      </div>

      <section class="recent-section">
        <div class="section-heading"><div><h2>最近研究</h2><p>继续查看任务、调整指令或下载交付物。</p></div><button class="text-button" :disabled="loading" @click="loadTasks()">刷新</button></div>
        <p v-if="listError" class="list-error" role="alert">{{ listError }}</p>
        <div v-if="loading" class="recent-empty">正在加载研究任务…</div>
        <div v-else-if="!recentTasks.length" class="recent-empty"><UiIcon name="search" :size="24" /><b>还没有深度研究任务</b><p>输入上方问题，创建第一次研究。</p></div>
        <div v-else class="recent-list">
          <button v-for="task in recentTasks" :key="task.id" class="recent-card" @click="openTask(task)">
            <span class="recent-icon"><UiIcon name="book" :size="19" /></span>
            <span class="recent-copy"><b>{{ task.title }}</b><small>{{ task.input }}</small><span>{{ formatTime(task.created_at) }} · {{ task.used_tools || 0 }} 次工具调用</span></span>
            <span class="task-status" :class="statusTone(task.status)">{{ statusLabel(task.status) }}</span>
            <UiIcon name="chevron" :size="15" />
          </button>
        </div>
      </section>
    </template>
  </section>
</template>

<style scoped>
.research-page { min-height: calc(100dvh - 68px); padding: 30px 34px 60px; color: var(--ink); background: var(--page); }
.page-heading { display: flex; align-items: flex-end; justify-content: space-between; gap: 20px; max-width: 1180px; margin: 0 auto 28px; }
.eyebrow { color: var(--ink-3); font-size: 9px; letter-spacing: .14em; }
.page-heading h1 { margin-top: 7px; font-size: 25px; font-weight: 550; letter-spacing: -.02em; }
.page-heading p { margin-top: 6px; color: var(--ink-2); font-size: 12px; }
.active-badge { display: inline-flex; align-items: center; gap: 6px; padding: 6px 10px; border: 1px solid var(--line); border-radius: 999px; background: var(--surface); color: var(--ink-2); font-size: 10px; white-space: nowrap; }
.active-badge i { width: 5px; height: 5px; border-radius: 50%; background: var(--green); }
.research-hero { max-width: 820px; margin: 0 auto; text-align: center; }
.hero-mark { width: 48px; height: 48px; display: grid; place-items: center; margin: 0 auto 15px; border: 1px solid var(--line); border-radius: 14px; background: var(--surface); color: var(--accent-ink); box-shadow: var(--shadow); }
.research-hero h2 { font-size: clamp(23px, 3vw, 32px); font-weight: 500; letter-spacing: -.03em; }
.research-hero > p { max-width: 620px; margin: 10px auto 22px; color: var(--ink-2); font-size: 12px; line-height: 1.85; }
.research-composer { padding: 10px; border: 1px solid var(--line-strong); border-radius: 16px; background: var(--surface); box-shadow: var(--shadow-overlay); text-align: left; }
.research-composer:focus-within { border-color: var(--accent); }
.question-field { display: block; padding: 8px 9px 4px; }
.question-field textarea { width: 100%; resize: none; border: 0; outline: 0; background: transparent; color: var(--ink); font-size: 14px; line-height: 1.8; }
.question-field textarea::placeholder { color: var(--ink-3); }
.composer-actions { display: flex; align-items: center; gap: 8px; padding: 8px 4px 2px; border-top: 1px solid var(--line); }
.collection-select, .settings-button { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; padding: 6px 9px; border: 1px solid var(--line); border-radius: 8px; background: var(--inset); color: var(--ink-2); font-size: 10px; }
.collection-select select { max-width: 190px; border: 0; outline: 0; background: transparent; color: var(--ink-2); font-size: 10px; }
.settings-button { cursor: pointer; }
.start-button { display: inline-flex; align-items: center; justify-content: center; gap: 7px; min-height: 34px; margin-left: auto; padding: 8px 15px; border: 0; border-radius: 8px; background: var(--ink); color: var(--surface); font-size: 11px; cursor: pointer; }
.start-button:disabled { opacity: .35; cursor: not-allowed; }
.title-field { display: flex; flex-direction: column; gap: 6px; margin: 10px 5px 3px; padding-top: 10px; border-top: 1px solid var(--line); }
.title-field span { color: var(--ink-2); font-size: 10px; }
.title-field small { margin-left: 5px; color: var(--ink-3); }
.title-field input { padding: 9px 11px; border: 1px solid var(--line); border-radius: 8px; outline: 0; background: var(--inset); color: var(--ink); font-size: 11px; }
.form-error, .list-error { margin-top: 10px; padding: 9px 12px; border-radius: 8px; background: color-mix(in srgb, var(--red) 7%, var(--surface)); color: var(--red); font-size: 11px; text-align: left; }
.suggestion-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-top: 16px; }
.suggestion-grid button { display: flex; align-items: flex-start; gap: 9px; padding: 13px; border: 1px solid var(--line); border-radius: 11px; background: var(--surface); color: var(--ink); text-align: left; cursor: pointer; }
.suggestion-grid button:hover { border-color: var(--line-strong); box-shadow: var(--shadow); }
.suggestion-icon { width: 30px; height: 30px; flex-shrink: 0; display: grid; place-items: center; border-radius: 8px; background: var(--accent-tint); color: var(--accent-ink); }
.suggestion-grid button > span:nth-child(2) { min-width: 0; flex: 1; }
.suggestion-grid b { display: block; font-size: 11px; font-weight: 600; }
.suggestion-grid small { display: -webkit-box; margin-top: 4px; overflow: hidden; color: var(--ink-3); font-size: 9px; line-height: 1.6; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
.suggestion-grid button > .ui-icon { margin-top: 8px; color: var(--ink-3); }
.safety-note { display: flex; align-items: flex-start; justify-content: center; gap: 6px; max-width: 680px; margin: 17px auto 0; color: var(--ink-3); font-size: 9px; line-height: 1.7; text-align: left; }
.safety-note .ui-icon { flex-shrink: 0; margin-top: 1px; color: var(--green); }
.recent-section { max-width: 980px; margin: 46px auto 0; }
.section-heading { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 14px; }
.section-heading h2 { font-size: 15px; font-weight: 600; }
.section-heading p { margin-top: 4px; color: var(--ink-3); font-size: 10px; }
.text-button { padding: 6px 9px; border: 0; background: transparent; color: var(--accent-ink); font-size: 10px; cursor: pointer; }
.recent-list { display: grid; gap: 9px; }
.recent-card { display: flex; align-items: center; gap: 12px; width: 100%; padding: 14px 16px; border: 1px solid var(--line); border-radius: 11px; background: var(--surface); color: var(--ink); text-align: left; cursor: pointer; }
.recent-card:hover { border-color: var(--line-strong); box-shadow: var(--shadow); }
.recent-icon { width: 36px; height: 40px; flex-shrink: 0; display: grid; place-items: center; border: 1px solid var(--line); border-radius: 8px; background: var(--inset); color: var(--accent-ink); }
.recent-copy { min-width: 0; flex: 1; }
.recent-copy b { display: block; overflow: hidden; font-size: 12px; font-weight: 550; text-overflow: ellipsis; white-space: nowrap; }
.recent-copy small { display: block; margin-top: 4px; overflow: hidden; color: var(--ink-2); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.recent-copy > span { display: block; margin-top: 5px; color: var(--ink-3); font-size: 9px; }
.task-status { flex-shrink: 0; padding: 4px 8px; border-radius: 999px; background: var(--hover); color: var(--ink-2); font-size: 9px; }
.task-status.active { background: var(--accent-tint); color: var(--accent-ink); }
.task-status.ok { background: var(--green-tint); color: var(--green); }
.task-status.bad { background: color-mix(in srgb, var(--red) 7%, var(--surface)); color: var(--red); }
.task-status.warn { background: color-mix(in srgb, var(--orange) 8%, var(--surface)); color: var(--orange); }
.recent-card > .ui-icon { color: var(--ink-3); }
.recent-empty, .route-state { padding: 38px 20px; border: 1px dashed var(--line-strong); border-radius: 12px; background: var(--surface); color: var(--ink-3); font-size: 11px; text-align: center; }
.recent-empty .ui-icon { display: block; margin: 0 auto 10px; }
.recent-empty b { display: block; color: var(--ink-2); font-size: 12px; font-weight: 550; }
.recent-empty p { margin-top: 5px; }
.route-state { max-width: 620px; margin: 50px auto; }
.route-state.error .ui-icon { display: block; margin: 0 auto 10px; color: var(--red); }
.route-state b { color: var(--ink); }
.route-state p { margin-top: 7px; }
.route-state button { margin-top: 14px; padding: 7px 12px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); color: var(--ink-2); cursor: pointer; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
@media (max-width: 760px) {
  .research-page { padding: 20px 15px 40px; }
  .page-heading { align-items: flex-start; margin-bottom: 22px; }
  .page-heading h1 { font-size: 22px; }
  .active-badge { display: none; }
  .research-hero { text-align: left; }
  .hero-mark { margin-left: 0; }
  .research-hero > p { margin-left: 0; }
  .composer-actions { flex-wrap: wrap; }
  .collection-select { flex: 1; }
  .collection-select select { width: 100%; }
  .start-button { width: 100%; margin-left: 0; }
  .suggestion-grid { grid-template-columns: 1fr; }
  .safety-note { justify-content: flex-start; }
  .recent-section { margin-top: 34px; }
  .recent-card { align-items: flex-start; padding: 12px; }
  .recent-card > .ui-icon { display: none; }
  .recent-copy small { white-space: normal; line-height: 1.5; }
}
</style>
