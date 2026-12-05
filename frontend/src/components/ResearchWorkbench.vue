<script setup lang="ts">
import { computed, ref } from 'vue'
import UiIcon from './ui/UiIcon.vue'
import { api } from '../api/client'

export interface ResearchTask {
  id: string
  title: string
  mode: string
  status: string
  input?: string
  created_at?: string
  updated_at?: string
  used_tools?: number
  budget_tools?: number
  budget_ms?: number
  error?: string
  result?: {
    answer?: string
    citations?: Citation[]
    evidence_level?: string
    confidence?: number
    evidence_assessment?: {
      status?: string
      supported_findings?: number | string[]
      review_findings?: unknown[]
      citation_coverage?: number
      reasons?: string[]
    }
    agents_involved?: string[]
    warnings?: string[]
  }
  steps?: TaskStep[]
  artifacts?: Artifact[]
}

interface Citation {
  index?: number
  id?: string
  title?: string
  url?: string
  source?: string
  year?: string
  pmid?: string
  doi?: string
}

interface TaskStep {
  id: string
  step_id?: string
  name?: string
  status?: string
  input?: { plan_step?: string; capability?: string; depends_on?: string[]; params?: Record<string, unknown> }
  output?: { answer?: string; citations?: number; tools?: number }
  error?: string
  started_at?: string
  finished_at?: string
}

interface PlanStep {
  id: string
  title: string
  description: string
  agent: string
  capability: string
  depends_on: string[]
  params: Record<string, unknown>
}

interface Artifact {
  id: string
  name: string
  kind?: string
  mime_type?: string
  size_bytes?: number
  metadata?: { description?: string }
}

interface TaskEvent {
  seq: number
  type: string
  payload: Record<string, unknown>
  created_at?: string
}

const props = defineProps<{
  task: ResearchTask
  events: TaskEvent[]
  loading?: boolean
  busy?: string
  downloading?: string
}>()
const emit = defineEmits<{
  close: []
  refresh: []
  action: [action: 'cancel' | 'rerun' | 'delete']
  download: [artifact: Artifact]
}>()

const activeTab = ref<'process' | 'artifacts'>('process')
const evidenceTab = ref<'sources' | 'artifacts'>('sources')
const showAllSources = ref(false)
const note = ref('')
const sendingNote = ref(false)
const noteError = ref('')
const menuOpen = ref(false)

const terminal = new Set(['completed', 'failed', 'cancelled'])
const statusLabels: Record<string, string> = {
  queued: '排队中', running: '运行中', paused: '已暂停', completed: '已完成',
  failed: '失败', cancelled: '已取消', interrupted: '已中断',
}
const capabilityLabels: Record<string, string> = {
  pico: 'Planner', pubmed: 'PubMed Agent', kb: 'Knowledge Agent',
  retrieval: 'Research Agent', synthesis: 'Evidence Agent',
}
const capabilityDescriptions: Record<string, string> = {
  pico: '明确研究问题、检索范围与策略', pubmed: '检索公开文献元数据与摘要',
  kb: '检索私有指南、教材与临床资料', retrieval: '针对证据缺口执行补检索',
  synthesis: '综合证据、评估引用支持并生成结论',
}
const sourceLabels: Record<string, string> = {
  pubmed: 'PubMed', kb: '私有知识库', clinical_guideline: '临床指南', web: '网络来源',
  authoritative_web: '权威来源', medical_reference: '医学参考', drug_label: '药品说明书', textbook: '教材',
}
const eventLabels: Record<string, string> = {
  task_created: '任务创建与参数配置', task_started: '任务开始执行', pico: '研究问题拆解',
  pubmed: 'PubMed 文献检索', kb: '知识库证据检索', retrieval: '文献筛选与质量评价',
  evidence_synthesis: '证据综合', evidence_assessment: '证据评估', synthesis: '研究结论生成',
  step_started: '开始执行步骤', step_finished: '步骤完成', task_completed: '任务完成',
  task_failed: '任务失败', user_note: '用户补充说明', task_cancelled: '任务取消',
  plan_created: '生成初始计划', plan_updated: '研究计划已更新', plan_reviewed: '计划复核完成',
  plan_fallback: '已切换默认流程', plan_update_skipped: '保留当前计划',
}

const planEvent = computed(() => [...props.events].reverse().find(event => event.type === 'plan_created' || event.type === 'plan_updated'))
const plan = computed<PlanStep[]>(() => {
  const raw = planEvent.value?.payload.steps
  if (Array.isArray(raw)) {
    const steps = raw.flatMap((item): PlanStep[] => {
      if (typeof item === 'string') {
        const capability = item
        return [{
          id: capability,
          title: capabilityLabels[capability] || capability,
          description: capabilityDescriptions[capability] || '根据研究问题动态执行',
          agent: capabilityLabels[capability] || 'Research Agent',
          capability,
          depends_on: [],
          params: {},
        }]
      }
      if (!item || typeof item !== 'object') return []
      const value = item as Record<string, unknown>
      const id = String(value.id || '')
      if (!id) return []
      const capability = String(value.capability || '')
      return [{
        id,
        title: String(value.task || value.title || id),
        description: capabilityDescriptions[capability] || '根据研究问题动态执行',
        agent: capabilityLabels[capability] || 'Research Agent',
        capability,
        depends_on: Array.isArray(value.depends_on) ? value.depends_on.map(String) : [],
        params: value.params && typeof value.params === 'object' ? value.params as Record<string, unknown> : {},
      }]
    })
    if (steps.length) return steps
  }
  return (props.task.steps || []).flatMap((step): PlanStep[] => {
    const id = String(step.input?.plan_step || step.step_id || step.id)
    const capability = String(step.input?.capability || step.step_id || '')
    return [{
      id,
      title: step.name || id,
      description: capabilityDescriptions[capability] || '已记录的研究步骤',
      agent: capabilityLabels[capability] || 'Research Agent',
      capability,
      depends_on: step.input?.depends_on || [],
      params: step.input?.params || {},
    }]
  })
})
const activityIds = computed(() => {
  const ids: string[] = []
  const seen = new Set<string>()
  for (const event of props.events) {
    const id = String(event.payload.plan_step || '')
    if (!id || seen.has(id) || !['step_started', 'step_finished', 'step_failed'].includes(event.type)) continue
    seen.add(id)
    ids.push(id)
  }
  for (const row of props.task.steps || []) {
    const id = String(row.input?.plan_step || row.step_id || row.id)
    if (!id || seen.has(id)) continue
    seen.add(id)
    ids.push(id)
  }
  return ids
})
const activities = computed<PlanStep[]>(() => activityIds.value.map((id) => {
  const planned = plan.value.find(item => item.id === id)
  if (planned) return planned
  const row = props.task.steps?.find(step => String(step.input?.plan_step || step.step_id || step.id) === id)
  const capability = String(row?.input?.capability || '')
  return {
    id,
    title: row?.name || id,
    description: capabilityDescriptions[capability] || 'Agent 正在执行研究活动',
    agent: capabilityLabels[capability] || 'Research Agent',
    capability,
    depends_on: row?.input?.depends_on || [],
    params: row?.input?.params || {},
  }
}))
const planRevision = computed(() => Number(planEvent.value?.payload.revision || 1))
const planReason = computed(() => String(planEvent.value?.payload.reason || ''))
const currentActivity = computed(() => activities.value.find(item => stepStatus(item.id) === 'running'))
const completedCount = computed(() => activities.value.filter(item => stepStatus(item.id) === 'completed').length)
const planningLabel = computed(() => {
  if (props.task.status === 'completed') return '研究已结束'
  if (props.task.status === 'failed') return '研究已中止'
  if (props.task.status === 'cancelled') return '研究已取消'
  return planEvent.value ? '研究计划已形成，正在启动执行' : 'Agent 正在分析问题并制定研究计划'
})
const citations = computed(() => props.task.result?.citations || [])
const artifacts = computed(() => (props.task.artifacts || []).filter(item => item.kind !== 'input'))
const visibleSources = computed(() => showAllSources.value ? citations.value : citations.value.slice(0, 4))
const confidence = computed(() => {
  const value = props.task.result?.confidence
  if (value == null) return null
  return `${Math.round(value <= 1 ? value * 100 : value)}%`
})
const assessmentLabel = computed(() => ({
  supported: '证据支持', partial: '部分支持', limited: '待补充证据',
} as Record<string, string>)[props.task.result?.evidence_assessment?.status || ''] || '证据评估中')
const reviewCount = computed(() => props.task.result?.evidence_assessment?.review_findings?.length || 0)
const supportedCount = computed(() => {
  const value = props.task.result?.evidence_assessment?.supported_findings
  return Array.isArray(value) ? value.length : value || 0
})
const citationCoverage = computed(() => {
  const value = props.task.result?.evidence_assessment?.citation_coverage
  return value == null ? '—' : `${Math.round(value * 100)}%`
})
const toolPercent = computed(() => {
  const total = Number(props.task.budget_tools || 0)
  return total ? Math.min(100, Math.round(Number(props.task.used_tools || 0) / total * 100)) : 0
})

function effectiveStatus(id: string): string {
  return stepStatus(id)
}

function stepStatus(id: string): string {
  const related = props.events.filter(event => event.payload.plan_step === id)
  if (related.some(event => event.type === 'step_failed') || props.task.status === 'failed' && related.some(event => event.type === 'step_started')) return 'failed'
  if (related.some(event => event.type === 'step_finished')) return 'completed'
  if (related.some(event => event.type === 'step_started')) return 'running'
  const row = props.task.steps?.find(step => step.input?.plan_step === id)
  if (row?.status === 'completed') return 'completed'
  if (row?.status === 'failed') return 'failed'
  if (row?.status === 'running') return 'running'
  if (props.task.status === 'cancelled') return 'cancelled'
  if (props.task.status === 'completed' || props.task.status === 'failed') return 'skipped'
  return 'pending'
}

function statusText(status: string): string {
  return ({ pending: '等待中', running: '进行中', completed: '已完成', failed: '失败', cancelled: '已取消', skipped: '已跳过' } as Record<string, string>)[status] || status
}

function stepRow(id: string): TaskStep | undefined {
  return props.task.steps?.find(step => step.input?.plan_step === id)
}

function stepEvent(id: string, type: string): TaskEvent | undefined {
  return props.events.find(event => event.type === type && event.payload.plan_step === id)
}

function stageEvent(id: string): TaskEvent | undefined {
  return props.events.find(event => event.type === 'stage' && (event.payload.plan_step === id || event.payload.stage === id))
}

function stepTime(id: string): string {
  const event = stepEvent(id, 'step_started')
  return formatTime(event?.created_at || stepRow(id)?.started_at)
}

function duration(id: string): string {
  const event = stepEvent(id, 'step_finished')
  const value = Number(event?.payload.duration_ms || 0)
  if (!value) return ''
  return value >= 1000 ? `${(value / 1000).toFixed(1)} 秒` : `${value} ms`
}

function formatTime(value?: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

function formatDate(value?: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function formatBytes(value?: number): string {
  if (!value) return ''
  return value >= 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(value / 1024))} KB`
}

function sourceLabel(source?: string): string {
  return sourceLabels[source || ''] || source || '研究来源'
}

function safeUrl(value?: string): string {
  if (!value) return ''
  try {
    const url = new URL(value)
    return ['http:', 'https:'].includes(url.protocol) ? url.href : ''
  } catch {
    return ''
  }
}

function queries(step: PlanStep): string[] {
  const payload = stageEvent(step.id)?.payload || {}
  const value = step.capability === 'pico' ? payload.pubmed_queries || payload.queries : payload.queries
  return Array.isArray(value) ? value.map(String).filter(Boolean) : []
}

function stepSummary(step: PlanStep): string {
  const status = stepStatus(step.id)
  if (status === 'pending') return '等待前置步骤完成'
  if (status === 'skipped') return '该步骤未执行，任务已结束或预算不足'
  if (status === 'failed') return stepRow(step.id)?.error || '步骤执行失败'
  const row = stepRow(step.id)
  const stage = stageEvent(step.id)?.payload || {}
  if (step.capability === 'pico') {
    const parts = [
      stage.population && `人群：${stage.population}`,
      stage.intervention && `干预：${stage.intervention}`,
      stage.outcome && `结局：${stage.outcome}`,
    ].filter(Boolean)
    return parts.join(' · ') || row?.output?.answer || (status === 'running' ? '正在解析研究问题与检索策略' : '已明确研究问题与检索策略')
  }
  if (step.capability === 'pubmed') return stage.articles != null ? `PubMed 检索获得 ${stage.articles} 篇候选文献` : row?.output?.answer || '正在检索 PubMed 文献'
  if (step.capability === 'kb') return stage.documents != null ? `知识库检索获得 ${stage.documents} 条证据片段` : row?.output?.answer || '正在检索知识库证据'
  if (step.capability === 'retrieval') return row?.output?.answer || (stage.tools != null ? `补检索调用 ${stage.tools} 次工具，整理 ${stage.articles || 0} 篇文献` : '研究 Agent 正在补全证据缺口')
  if (step.capability === 'synthesis') return stage.assessment_status ? `证据评估：${stage.assessment_status} · ${stage.citations || 0} 条引用` : row?.output?.answer || '正在综合证据并评估引用支持'
  return row?.output?.answer || 'Agent 正在执行该步骤'
}

function eventDetail(event: TaskEvent): string {
  const payload = event.payload
  if (event.type === 'user_note') return String(payload.text || '')
  if (event.type === 'task_completed') return '研究任务与交付物已生成'
  if (event.type === 'task_failed' || event.type === 'step_failed') return String(payload.error || '执行失败')
  if (event.type === 'plan_created' || event.type === 'plan_updated') return `${String(payload.reason || '计划已生成')} · ${Array.isArray(payload.steps) ? payload.steps.length : 0} 个步骤`
  if (event.type === 'plan_reviewed' || event.type === 'plan_update_skipped') return String(payload.reason || payload.message || '计划已复核')
  if (event.type === 'plan_fallback') return String(payload.message || '动态规划失败，已使用默认流程')
  if (payload.stage === 'pico') {
    const step = plan.value.find(item => item.id === payload.plan_step)
    return (step ? queries(step) : []).join('；') || 'PICO 解析完成'
  }
  if (payload.stage === 'pubmed') return `${payload.articles || 0} 篇候选文献`
  if (payload.stage === 'kb') return `${payload.documents || 0} 条知识库证据`
  if (payload.stage === 'retrieval') return `${payload.tools || 0} 次工具调用 · ${payload.articles || 0} 篇文献`
  if (payload.stage === 'evidence_synthesis') return `综合 ${payload.documents || 0} 份证据文档`
  if (payload.stage === 'evidence_assessment') return `评估 ${payload.claims || 0} 条发现 · ${payload.conflicts || 0} 项冲突`
  if (payload.stage === 'synthesis') return `证据评估：${payload.assessment_status || '—'} · ${payload.citations || 0} 条引用`
  if (event.type === 'step_finished') return `${duration(String(payload.plan_step || '')) || '步骤完成'}${payload.tools ? ` · ${payload.tools} 次工具调用` : ''}`
  if (event.type === 'task_created') return payload.rerun ? '任务重新运行' : '研究任务已创建'
  return statusLabels[String(payload.mode || props.task.status)] || ''
}

function fillNote(text: string): void {
  note.value = text
}

async function sendNote(): Promise<void> {
  const text = note.value.trim()
  if (!text || sendingNote.value || terminal.has(props.task.status)) return
  sendingNote.value = true
  noteError.value = ''
  try {
    await api(`/api/v1/tasks/${props.task.id}/notes`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
    })
    note.value = ''
    emit('refresh')
  } catch (cause) {
    noteError.value = (cause as Error).message
  } finally {
    sendingNote.value = false
  }
}
</script>

<template>
  <section class="research-workbench">
    <header class="workbench-header">
      <button class="back-button" @click="emit('close')"><UiIcon name="chevron" :size="15" class="flip" />深度研究</button>
      <div class="workbench-title"><h1>深度研究任务工作台</h1><span>循证检索 · 证据综合 · 可追溯交付</span></div>
      <div class="header-actions">
        <span class="task-status" :class="task.status"><i></i>{{ statusLabels[task.status] || task.status }}</span>
        <div class="more-wrap">
          <button class="icon-button" aria-label="任务操作" :aria-expanded="menuOpen" @click="menuOpen = !menuOpen"><UiIcon name="more" :size="18" /></button>
          <div v-if="menuOpen" class="more-menu">
            <button v-if="!terminal.has(task.status)" :disabled="busy === 'cancel'" @click="emit('action', 'cancel'); menuOpen = false">取消任务</button>
            <button v-if="terminal.has(task.status)" :disabled="busy === 'rerun'" @click="emit('action', 'rerun'); menuOpen = false">重新运行</button>
            <button v-if="terminal.has(task.status)" class="danger" :disabled="busy === 'delete'" @click="emit('action', 'delete'); menuOpen = false">删除任务</button>
          </div>
        </div>
      </div>
    </header>

    <div class="workbench-body">
      <aside class="plan-panel">
        <div class="plan-heading"><h2>运行状态</h2><span>{{ completedCount }} 项已完成</span></div>
        <p class="plan-reason">Agent 会根据研究进展和证据缺口动态调整后续活动。</p>
        <div class="plan-meta">
          <div><span>执行方式</span><b>动态 Agent</b></div>
          <div><span>计划版本</span><b>v{{ planRevision }}</b></div>
          <div><span>当前活动</span><b>{{ currentActivity?.title || '等待执行' }}</b></div>
        </div>
        <div class="budget-box">
          <div><span>工具预算</span><b>{{ task.used_tools || 0 }} / {{ task.budget_tools || 0 }}</b></div>
          <div class="progress-track"><i :style="{ width: `${toolPercent}%` }"></i></div>
          <small>剩余 {{ Math.max(0, (task.budget_tools || 0) - (task.used_tools || 0)) }} 次工具调用</small>
        </div>
        <div class="activity-focus" :class="currentActivity ? effectiveStatus(currentActivity.id) : ''">
          <div class="activity-focus-icon"><i v-if="currentActivity" class="ui-spinner"></i><UiIcon v-else name="activity" :size="16" /></div>
          <span>当前焦点</span>
          <b>{{ currentActivity?.title || planningLabel }}</b>
          <p>{{ currentActivity ? stepSummary(currentActivity) : '只有实际开始执行的活动才会显示在研究进程中。' }}</p>
        </div>
        <div class="plan-footer"><UiIcon name="shield" :size="15" /><span>证据用于增强生成，待核验内容会明确标注</span></div>
      </aside>

      <main class="process-panel">
        <div class="research-heading">
          <div><div class="research-kicker">AGENT RESEARCH WORKSPACE</div><h2>{{ task.title }}</h2><p>{{ task.input }}</p></div>
          <div class="research-stats"><span><UiIcon name="bot" :size="14" />{{ task.result?.agents_involved?.length || '—' }} 个 Agents</span><span><UiIcon name="gantt" :size="14" />{{ task.used_tools || 0 }} 次工具调用</span><span><UiIcon name="activity" :size="14" />预算 {{ toolPercent }}%</span></div>
        </div>

        <div class="workbench-tabs">
          <button :class="{ active: activeTab === 'process' }" @click="activeTab = 'process'">研究进程</button>
          <button :class="{ active: activeTab === 'artifacts' }" @click="activeTab = 'artifacts'">最终产物<span>{{ artifacts.length }}</span></button>
        </div>

        <div class="process-scroll">
          <template v-if="activeTab === 'process'">
            <p v-if="task.error" class="workbench-error">{{ task.error }}</p>
            <div v-if="planRevision > 1" class="plan-update"><UiIcon name="sparkles" :size="15" /><div><b>计划已更新至 v{{ planRevision }}</b><span>{{ planReason }}</span></div></div>
            <div v-if="!activities.length" class="process-card planning">
              <div class="process-card-head">
                <div class="process-icon"><i v-if="!terminal.has(task.status)" class="ui-spinner"></i><UiIcon v-else name="checkCircle" :size="19" /></div>
                <div class="process-card-title"><h3>{{ planningLabel }}</h3><span>Research Agent</span></div>
                <span class="step-state">{{ terminal.has(task.status) ? '已结束' : '进行中' }}</span>
              </div>
              <p class="process-summary">{{ terminal.has(task.status) ? '该任务没有可展示的执行活动。' : '正在分析研究问题，活动会在执行过程中实时出现。' }}</p>
            </div>
            <div v-for="item in activities" :key="item.id" class="process-card" :class="effectiveStatus(item.id)">
              <div class="process-card-head">
                <div class="process-icon"><UiIcon v-if="effectiveStatus(item.id) === 'completed'" name="checkCircle" :size="19" /><i v-else-if="effectiveStatus(item.id) === 'running'" class="ui-spinner"></i><UiIcon v-else name="fileText" :size="18" /></div>
                <div class="process-card-title"><h3>{{ item.title }}</h3><span>{{ item.agent }} · {{ stepTime(item.id) }}<template v-if="duration(item.id)"> · {{ duration(item.id) }}</template></span></div>
                <span class="step-state">{{ statusText(effectiveStatus(item.id)) }}</span>
              </div>
              <p class="process-summary">{{ stepSummary(item) }}</p>
              <div v-if="queries(item).length" class="query-list"><span v-for="query in queries(item)" :key="query">{{ query }}</span></div>
              <div v-if="item.capability === 'retrieval' && effectiveStatus(item.id) === 'running'" class="tool-strip"><span><UiIcon name="search" :size="13" />PubMed</span><span><UiIcon name="library" :size="13" />临床指南</span><span><UiIcon name="book" :size="13" />知识库</span></div>
            </div>

            <section v-if="task.result?.answer" class="final-report">
              <div class="section-heading"><h3>研究结论</h3><span v-if="task.result.evidence_level">证据等级 {{ task.result.evidence_level }}</span></div>
              <p>{{ task.result.answer }}</p>
              <div v-if="task.result.evidence_assessment" class="assessment-strip" :class="task.result.evidence_assessment.status">
                <UiIcon name="shield" :size="14" /><b>证据评估 · {{ assessmentLabel }}</b>
                <span>支持发现 {{ supportedCount }} 条 · 待核验 {{ reviewCount }} 条 · 引用覆盖 {{ citationCoverage }}</span>
                <ul v-if="task.result.evidence_assessment.reasons?.length"><li v-for="reason in task.result.evidence_assessment.reasons" :key="reason">{{ reason }}</li></ul>
              </div>
            </section>

            <section class="timeline-card">
              <div class="section-heading"><h3>执行轨迹</h3><span>{{ completedCount }} 项活动已完成</span></div>
              <div v-if="loading" class="empty-line">正在同步执行轨迹…</div>
              <ol v-else-if="events.length" class="timeline-list">
                <li v-for="event in events" :key="event.seq"><i></i><time>{{ formatTime(event.created_at) }}</time><b>{{ event.type === 'stage' ? eventLabels[String(event.payload.stage)] || '研究阶段进展' : eventLabels[event.type] || event.type }}</b><span>{{ eventDetail(event) }}</span></li>
              </ol>
              <p v-else class="empty-line">任务事件将在这里实时显示。</p>
            </section>
          </template>

          <template v-else>
            <div class="artifact-grid">
              <button v-for="artifact in artifacts" :key="artifact.id" class="artifact-card" :disabled="downloading === artifact.id" @click="emit('download', artifact)">
                <div class="artifact-icon"><UiIcon :name="artifact.name.endsWith('.docx') ? 'fileText' : artifact.name.endsWith('.xlsx') ? 'chart' : artifact.name.endsWith('.bib') ? 'book' : 'file'" :size="24" /></div>
                <div><b>{{ artifact.name }}</b><p>{{ artifact.metadata?.description || '研究交付物' }}</p><small>{{ formatBytes(artifact.size_bytes) }} · {{ downloading === artifact.id ? '下载中…' : '点击下载' }}</small></div>
                <UiIcon name="external" :size="15" />
              </button>
              <div v-if="!artifacts.length" class="artifact-empty"><UiIcon name="folder" :size="34" /><h3>{{ terminal.has(task.status) ? '暂无交付物' : '交付物正在生成中' }}</h3><p>研究完成后，报告、证据表、参考文献与轨迹文件会出现在这里。</p></div>
            </div>
          </template>
        </div>

        <form class="note-composer" @submit.prevent="sendNote">
          <div class="note-input"><UiIcon name="chat" :size="17" /><textarea v-model="note" rows="2" maxlength="2000" :disabled="terminal.has(task.status)" placeholder="输入后续问题或调整研究指令，例如：补充 DAPA-HF 与 EMPEROR-Reduced 的亚组分析结果"></textarea><button type="submit" aria-label="发送补充指令" :disabled="!note.trim() || sendingNote || terminal.has(task.status)"><UiIcon name="send" :size="17" /></button></div>
          <p v-if="noteError" class="note-error">{{ noteError }}</p>
          <div class="note-chips"><button type="button" :disabled="terminal.has(task.status)" @click="fillNote('请补充特定人群或亚组分析')">+ 补充特定亚组</button><button type="button" :disabled="terminal.has(task.status)" @click="fillNote('请调整证据纳排标准，并说明理由')">+ 调整纳排标准</button><button type="button" @click="activeTab = 'artifacts'"><UiIcon name="folder" :size="12" />查看最终产物</button></div>
        </form>
      </main>

      <aside class="evidence-panel">
        <div class="evidence-tabs"><button :class="{ active: evidenceTab === 'sources' }" @click="evidenceTab = 'sources'">证据来源</button><button :class="{ active: evidenceTab === 'artifacts' }" @click="evidenceTab = 'artifacts'">最终产物</button></div>
        <div v-if="evidenceTab === 'sources'" class="evidence-content">
          <div class="evidence-summary">
            <div><span>核心证据</span><strong>{{ citations.length }}<small> 篇</small></strong></div>
            <div class="confidence-ring" :style="{ '--confidence': `${confidence ? parseInt(confidence) : 0}%` }"><b>{{ confidence || '—' }}</b><span>置信度</span></div>
          </div>
          <div class="evidence-subheading"><h3>证据清单</h3><span v-if="task.result?.evidence_level">等级 {{ task.result.evidence_level }}</span></div>
          <div v-if="visibleSources.length" class="source-list">
            <article v-for="source in visibleSources" :key="source.id || source.url || source.title" class="source-card">
              <div class="source-card-top"><span>{{ sourceLabel(source.source) }}</span><b>{{ source.year || '年份待核验' }}</b></div>
              <a v-if="safeUrl(source.url)" :href="safeUrl(source.url)" target="_blank" rel="noopener noreferrer">{{ source.title || source.id }}</a>
              <h4 v-else>{{ source.title || source.id }}</h4>
              <p><span v-if="source.pmid">PMID {{ source.pmid }}</span><span v-else-if="source.doi">DOI {{ source.doi }}</span><span v-else>循证检索来源</span></p>
            </article>
            <button v-if="citations.length > 4" class="view-all" @click="showAllSources = !showAllSources">{{ showAllSources ? '收起证据清单' : `查看全部 ${citations.length} 篇证据` }}<UiIcon name="chevron" :size="13" /></button>
          </div>
          <div v-else class="evidence-empty"><UiIcon name="library" :size="30" /><b>证据正在汇集</b><p>完成检索与综合后，可引用的证据来源将显示在这里。</p></div>
          <div v-if="task.result?.warnings?.length" class="evidence-warnings"><b>研究提示</b><p v-for="warning in task.result.warnings" :key="warning">{{ warning }}</p></div>
        </div>
        <div v-else class="evidence-content">
          <div class="evidence-subheading"><h3>交付物</h3><span>{{ artifacts.length }} 份文件</span></div>
          <button v-for="artifact in artifacts" :key="artifact.id" class="rail-artifact" :disabled="downloading === artifact.id" @click="emit('download', artifact)"><UiIcon name="fileText" :size="19" /><div><b>{{ artifact.name }}</b><small>{{ artifact.metadata?.description || formatBytes(artifact.size_bytes) }}</small></div><UiIcon name="external" :size="13" /></button>
          <div v-if="!artifacts.length" class="evidence-empty"><UiIcon name="folder" :size="30" /><b>{{ terminal.has(task.status) ? '暂无交付物' : '正在生成交付物' }}</b><p>报告与证据文件将在任务结束时归档。</p></div>
        </div>
        <div class="evidence-footer"><UiIcon name="clock" :size="13" />更新于 {{ formatDate(task.updated_at) }}</div>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.research-workbench { height: calc(100dvh - 68px); display: flex; flex-direction: column; background: var(--page); color: var(--ink); overflow: hidden; }
.workbench-header { flex: none; height: 66px; display: flex; align-items: center; gap: 20px; padding: 0 24px; border-bottom: 1px solid var(--line); background: var(--surface); }
.back-button { display: inline-flex; align-items: center; gap: 5px; padding: 7px 9px; border: 1px solid var(--line); border-radius: 7px; background: var(--surface); color: var(--ink-2); font-size: 11px; cursor: pointer; }
.back-button:hover { background: var(--hover); color: var(--ink); }
.flip { transform: rotate(180deg); }
.workbench-title { display: flex; align-items: baseline; gap: 13px; min-width: 0; }
.workbench-title h1 { font-size: 16px; font-weight: 600; white-space: nowrap; }
.workbench-title span { color: var(--ink-3); font-size: 10px; white-space: nowrap; }
.header-actions { display: flex; align-items: center; gap: 10px; margin-left: auto; }
.task-status { display: inline-flex; align-items: center; gap: 6px; padding: 5px 9px; border-radius: 999px; background: var(--hover); color: var(--ink-2); font-size: 10px; }
.task-status i { width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
.task-status.running, .task-status.queued { color: var(--accent-ink); background: var(--accent-tint); }
.task-status.completed { color: var(--green); background: var(--green-tint); }
.task-status.failed { color: var(--red); background: color-mix(in srgb, var(--red) 8%, var(--surface)); }
.more-wrap { position: relative; }
.more-menu { position: absolute; right: 0; top: 38px; z-index: 20; width: 132px; padding: 5px; border: 1px solid var(--line); border-radius: 9px; background: var(--surface); box-shadow: var(--shadow-overlay); }
.more-menu button { width: 100%; padding: 8px 9px; border: 0; border-radius: 6px; background: transparent; color: var(--ink-2); font-size: 11px; text-align: left; cursor: pointer; }
.more-menu button:hover { background: var(--hover); }
.more-menu button.danger { color: var(--red); }
.workbench-body { flex: 1; min-height: 0; display: grid; grid-template-columns: 264px minmax(0, 1fr) 310px; grid-template-rows: minmax(0, 1fr); }
.plan-panel { min-height: 0; overflow-y: auto; padding: 22px 18px; border-right: 1px solid var(--line); background: var(--surface); }
.plan-heading { display: flex; align-items: center; justify-content: space-between; }
.plan-heading h2 { font-size: 14px; font-weight: 600; }
.plan-heading span { color: var(--ink-3); font-size: 10px; }
.plan-reason { margin-top: 10px; padding: 9px 10px; border-left: 2px solid var(--accent); background: var(--accent-tint); color: var(--ink-2); font-size: 9px; line-height: 1.65; }
.plan-meta { display: grid; grid-template-columns: 1fr 1fr; gap: 13px 10px; margin-top: 19px; padding: 14px; border: 1px solid var(--line); border-radius: 9px; background: var(--inset); }
.plan-meta div { display: flex; flex-direction: column; gap: 4px; }
.plan-meta div:last-child { grid-column: 1 / -1; }
.plan-meta span { color: var(--ink-3); font-size: 9px; }
.plan-meta b { color: var(--ink-2); font-size: 10px; font-weight: 500; }
.budget-box { margin-top: 17px; }
.budget-box > div:first-child { display: flex; justify-content: space-between; color: var(--ink-2); font-size: 10px; }
.budget-box b { font-weight: 600; color: var(--ink); font-variant-numeric: tabular-nums; }
.progress-track { height: 4px; margin: 9px 0 6px; overflow: hidden; border-radius: 4px; background: var(--hover-2); }
.progress-track i { display: block; height: 100%; border-radius: inherit; background: var(--green); transition: width .3s var(--ease); }
.budget-box small { color: var(--ink-3); font-size: 9px; }
.activity-focus { margin-top: 22px; padding: 14px; border: 1px solid var(--line); border-radius: 9px; background: var(--inset); }
.activity-focus-icon { width: 28px; height: 28px; display: grid; place-items: center; margin-bottom: 11px; border-radius: 7px; background: var(--surface); color: var(--accent-ink); }
.activity-focus > span { display: block; color: var(--ink-3); font-size: 9px; }
.activity-focus > b { display: block; margin-top: 5px; color: var(--ink); font-size: 11px; font-weight: 600; line-height: 1.6; }
.activity-focus > p { margin-top: 6px; color: var(--ink-3); font-size: 9px; line-height: 1.7; }
.plan-footer { display: flex; align-items: flex-start; gap: 7px; padding: 12px; border-radius: 8px; background: var(--green-tint); color: var(--green); font-size: 9px; line-height: 1.6; }
.plan-footer .ui-icon { flex-shrink: 0; }
.process-panel { min-width: 0; min-height: 0; display: flex; flex-direction: column; background: var(--page); }
.research-heading { flex: none; padding: 24px 26px 18px; }
.research-kicker { color: var(--ink-3); font-size: 8px; letter-spacing: .14em; }
.research-heading h2 { margin-top: 8px; font-size: clamp(18px, 1.7vw, 24px); font-weight: 550; line-height: 1.45; letter-spacing: -.02em; }
.research-heading p { display: -webkit-box; margin-top: 7px; overflow: hidden; color: var(--ink-2); font-size: 11px; line-height: 1.7; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
.research-stats { display: flex; flex-wrap: wrap; gap: 15px; margin-top: 14px; }
.research-stats span { display: inline-flex; align-items: center; gap: 5px; color: var(--ink-3); font-size: 9px; }
.workbench-tabs { flex: none; display: flex; gap: 22px; padding: 0 26px; border-bottom: 1px solid var(--line); background: var(--page); }
.workbench-tabs button { position: relative; display: flex; align-items: center; gap: 6px; padding: 10px 0 12px; border: 0; background: transparent; color: var(--ink-3); font-size: 11px; cursor: pointer; }
.workbench-tabs button.active { color: var(--ink); font-weight: 600; }
.workbench-tabs button.active::after { content: ''; position: absolute; right: 0; bottom: -1px; left: 0; height: 2px; background: var(--ink); }
.workbench-tabs button span { padding: 1px 5px; border-radius: 4px; background: var(--hover-2); color: var(--ink-3); font-size: 9px; }
.process-scroll { flex: 1; min-height: 0; overflow-y: auto; padding: 18px 26px 24px; }
.plan-update { display: flex; align-items: flex-start; gap: 9px; margin-bottom: 12px; padding: 11px 13px; border: 1px solid color-mix(in srgb, var(--accent) 25%, var(--line)); border-radius: 9px; background: var(--accent-tint); color: var(--accent-ink); }
.plan-update b { display: block; font-size: 10px; font-weight: 600; }
.plan-update span { display: block; margin-top: 3px; color: var(--ink-2); font-size: 9px; line-height: 1.6; }
.process-card { margin-bottom: 12px; padding: 16px; border: 1px solid var(--line); border-radius: 10px; background: var(--surface); box-shadow: var(--shadow); }
.process-card.running { border-color: color-mix(in srgb, var(--accent) 35%, var(--line)); }
.process-card.planning { border-style: dashed; background: transparent; box-shadow: none; }
.process-card-head { display: flex; align-items: center; gap: 10px; }
.process-icon { width: 31px; height: 31px; flex-shrink: 0; display: grid; place-items: center; border: 1px solid var(--line); border-radius: 8px; background: var(--inset); color: var(--ink-3); }
.completed .process-icon { border-color: transparent; background: var(--green-tint); color: var(--green); }
.running .process-icon { border-color: transparent; background: var(--accent-tint); color: var(--accent-ink); }
.process-card-title { min-width: 0; flex: 1; }
.process-card-title h3 { font-size: 12px; font-weight: 600; }
.process-card-title span { display: block; margin-top: 4px; color: var(--ink-3); font-size: 9px; }
.step-state { color: var(--ink-3); font-size: 9px; white-space: nowrap; }
.completed .step-state { color: var(--green); }
.running .step-state { color: var(--accent-ink); }
.failed .step-state { color: var(--red); }
.process-summary { margin-top: 12px; color: var(--ink-2); font-size: 11px; line-height: 1.85; white-space: pre-wrap; overflow-wrap: anywhere; }
.planning .process-summary { color: var(--ink-3); }
.final-report { margin-top: 18px; padding: 18px; border: 1px solid var(--line); border-radius: 10px; background: var(--surface); box-shadow: var(--shadow); }
.final-report > p { margin-top: 13px; color: var(--ink-2); font-size: 12px; line-height: 1.95; white-space: pre-wrap; overflow-wrap: anywhere; }
.query-list { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 11px; }
.query-list span { max-width: 100%; padding: 5px 8px; overflow-wrap: anywhere; border: 1px solid var(--line); border-radius: 6px; background: var(--inset); color: var(--ink-2); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 9px; line-height: 1.5; }
.tool-strip { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 11px; }
.tool-strip span { display: inline-flex; align-items: center; gap: 5px; padding: 5px 8px; border-radius: 6px; background: var(--accent-tint); color: var(--accent-ink); font-size: 9px; }
.assessment-strip { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 12px; padding: 9px 11px; border-radius: 8px; background: var(--green-tint); color: var(--green); font-size: 10px; }
.assessment-strip.partial { color: var(--orange); background: color-mix(in srgb, var(--orange) 8%, var(--surface)); }
.assessment-strip.limited { color: var(--ink-2); background: var(--inset); }
.assessment-strip span { margin-left: auto; color: var(--ink-3); font-size: 9px; }
.assessment-strip ul { width: 100%; margin: 3px 0 0; padding-left: 18px; color: var(--ink-3); line-height: 1.7; }
.timeline-card { padding: 17px; border: 1px solid var(--line); border-radius: 10px; background: var(--surface); }
.section-heading { display: flex; justify-content: space-between; align-items: center; }
.section-heading h3 { font-size: 12px; font-weight: 600; }
.section-heading span { color: var(--ink-3); font-size: 9px; }
.timeline-list { list-style: none; margin: 16px 0 0; padding: 0; }
.timeline-list li { position: relative; display: grid; grid-template-columns: 42px 125px minmax(0, 1fr); gap: 9px; padding: 8px 0; font-size: 9px; line-height: 1.6; }
.timeline-list li::before { content: ''; position: absolute; left: 49px; top: 0; bottom: 0; width: 1px; background: var(--line); }
.timeline-list li:first-child::before { top: 50%; }
.timeline-list li:last-child::before { bottom: 50%; }
.timeline-list i { z-index: 1; grid-column: 2; width: 5px; height: 5px; margin-top: 5px; border-radius: 50%; background: var(--green); box-shadow: 0 0 0 3px var(--surface); }
.timeline-list time { color: var(--ink-3); font-variant-numeric: tabular-nums; }
.timeline-list b { color: var(--ink-2); font-weight: 500; }
.timeline-list span { color: var(--ink-3); overflow-wrap: anywhere; }
.empty-line { padding: 20px 0 5px; color: var(--ink-3); font-size: 10px; text-align: center; }
.artifact-grid { display: grid; gap: 11px; }
.artifact-card { display: flex; align-items: center; gap: 13px; width: 100%; padding: 16px; border: 1px solid var(--line); border-radius: 10px; background: var(--surface); color: var(--ink); text-align: left; cursor: pointer; }
.artifact-card:hover { border-color: var(--line-strong); box-shadow: var(--shadow); }
.artifact-icon { width: 42px; height: 46px; flex-shrink: 0; display: grid; place-items: center; border: 1px solid var(--line); border-radius: 8px; background: var(--inset); color: var(--accent-ink); }
.artifact-card > div:nth-child(2) { min-width: 0; flex: 1; }
.artifact-card b { display: block; overflow: hidden; color: var(--ink); font-size: 12px; font-weight: 550; text-overflow: ellipsis; white-space: nowrap; }
.artifact-card p { margin-top: 4px; color: var(--ink-2); font-size: 10px; }
.artifact-card small { display: block; margin-top: 6px; color: var(--ink-3); font-size: 9px; }
.artifact-card > .ui-icon { color: var(--ink-3); }
.artifact-empty, .evidence-empty { padding: 45px 20px; color: var(--ink-3); text-align: center; }
.artifact-empty > .ui-icon, .evidence-empty > .ui-icon { margin-bottom: 13px; }
.artifact-empty h3, .evidence-empty b { display: block; color: var(--ink-2); font-size: 12px; font-weight: 550; }
.artifact-empty p, .evidence-empty p { max-width: 300px; margin: 7px auto 0; color: var(--ink-3); font-size: 10px; line-height: 1.8; }
.note-composer { flex: none; padding: 12px 26px 16px; border-top: 1px solid var(--line); background: var(--page); }
.note-input { display: flex; align-items: flex-end; gap: 9px; padding: 10px 11px; border: 1px solid var(--line-strong); border-radius: 11px; background: var(--surface); box-shadow: var(--shadow); }
.note-input:focus-within { border-color: var(--accent); }
.note-input > .ui-icon { margin-bottom: 6px; color: var(--ink-3); }
.note-input textarea { flex: 1; min-width: 0; resize: none; border: 0; outline: none; background: transparent; color: var(--ink); font-size: 11px; line-height: 1.7; }
.note-input textarea::placeholder { color: var(--ink-3); }
.note-input button { width: 29px; height: 29px; flex-shrink: 0; display: grid; place-items: center; border: 0; border-radius: 7px; background: var(--ink); color: var(--surface); cursor: pointer; }
.note-input button:disabled { opacity: .35; cursor: not-allowed; }
.note-error { margin-top: 6px; color: var(--red); font-size: 10px; }
.note-chips { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 9px; }
.note-chips button { display: inline-flex; align-items: center; gap: 4px; padding: 5px 8px; border: 1px solid var(--line); border-radius: 6px; background: var(--surface); color: var(--ink-2); font-size: 9px; cursor: pointer; }
.note-chips button:hover { background: var(--hover); }
.note-chips button:disabled { opacity: .45; cursor: not-allowed; }
.evidence-panel { min-height: 0; display: flex; flex-direction: column; border-left: 1px solid var(--line); background: var(--surface); }
.evidence-tabs { flex: none; display: flex; gap: 22px; padding: 0 19px; border-bottom: 1px solid var(--line); }
.evidence-tabs button { position: relative; padding: 18px 0 14px; border: 0; background: transparent; color: var(--ink-3); font-size: 11px; cursor: pointer; }
.evidence-tabs button.active { color: var(--ink); font-weight: 600; }
.evidence-tabs button.active::after { content: ''; position: absolute; right: 0; bottom: -1px; left: 0; height: 2px; background: var(--ink); }
.evidence-content { flex: 1; min-height: 0; overflow-y: auto; padding: 18px; }
.evidence-summary { display: flex; align-items: center; justify-content: space-between; padding: 16px; border: 1px solid var(--line); border-radius: 10px; background: var(--inset); }
.evidence-summary > div:first-child { display: flex; flex-direction: column; gap: 5px; }
.evidence-summary span { color: var(--ink-3); font-size: 9px; }
.evidence-summary strong { color: var(--ink); font-size: 27px; font-weight: 500; letter-spacing: -.04em; }
.evidence-summary strong small { color: var(--ink-3); font-size: 10px; font-weight: 400; }
.confidence-ring { position: relative; width: 58px; height: 58px; display: flex; align-items: center; justify-content: center; flex-direction: column; border-radius: 50%; background: conic-gradient(var(--green) var(--confidence), var(--hover-2) 0); }
.confidence-ring::before { content: ''; position: absolute; width: 48px; height: 48px; border-radius: 50%; background: var(--inset); }
.confidence-ring b, .confidence-ring span { z-index: 1; }
.confidence-ring b { color: var(--green); font-size: 12px; font-weight: 600; }
.confidence-ring span { margin-top: 1px; font-size: 7px; }
.evidence-subheading { display: flex; align-items: center; justify-content: space-between; margin: 20px 0 11px; }
.evidence-subheading h3 { font-size: 11px; font-weight: 600; }
.evidence-subheading span { color: var(--ink-3); font-size: 9px; }
.source-list { display: flex; flex-direction: column; gap: 9px; }
.source-card { padding: 12px; border: 1px solid var(--line); border-radius: 9px; background: var(--surface); }
.source-card-top { display: flex; justify-content: space-between; gap: 8px; color: var(--ink-3); font-size: 8px; }
.source-card-top span { color: var(--accent-ink); }
.source-card-top b { font-weight: 400; }
.source-card a, .source-card h4 { display: -webkit-box; margin-top: 7px; overflow: hidden; color: var(--ink); font-size: 11px; font-weight: 550; line-height: 1.65; text-decoration: none; -webkit-line-clamp: 3; -webkit-box-orient: vertical; }
.source-card a:hover { color: var(--accent-ink); }
.source-card p { margin-top: 8px; color: var(--ink-3); font-size: 8px; }
.view-all { display: flex; align-items: center; justify-content: center; gap: 4px; padding: 8px; border: 0; background: transparent; color: var(--accent-ink); font-size: 9px; cursor: pointer; }
.evidence-warnings { margin-top: 18px; padding: 12px; border-radius: 8px; background: color-mix(in srgb, var(--orange) 7%, var(--surface)); }
.evidence-warnings b { color: var(--orange); font-size: 10px; font-weight: 550; }
.evidence-warnings p { margin-top: 6px; color: var(--ink-2); font-size: 9px; line-height: 1.7; }
.rail-artifact { display: flex; align-items: center; gap: 9px; width: 100%; margin-bottom: 8px; padding: 11px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); color: var(--ink-2); text-align: left; cursor: pointer; }
.rail-artifact:hover { background: var(--hover); }
.rail-artifact > div { min-width: 0; flex: 1; }
.rail-artifact b { display: block; overflow: hidden; color: var(--ink); font-size: 10px; font-weight: 500; text-overflow: ellipsis; white-space: nowrap; }
.rail-artifact small { display: block; margin-top: 4px; overflow: hidden; color: var(--ink-3); font-size: 8px; text-overflow: ellipsis; white-space: nowrap; }
.evidence-footer { flex: none; display: flex; align-items: center; gap: 5px; padding: 12px 18px; border-top: 1px solid var(--line); color: var(--ink-3); font-size: 8px; }
.workbench-error { margin-bottom: 12px; padding: 10px 12px; border-radius: 8px; background: color-mix(in srgb, var(--red) 7%, var(--surface)); color: var(--red); font-size: 11px; }
@media (max-width: 1250px) { .workbench-body { grid-template-columns: 236px minmax(0, 1fr) 276px; }.workbench-title span { display: none; }.research-heading, .workbench-tabs { padding-right: 20px; padding-left: 20px; }.process-scroll { padding-right: 20px; padding-left: 20px; }.note-composer { padding-right: 20px; padding-left: 20px; }.timeline-list li { grid-template-columns: 40px 110px minmax(0, 1fr); }.timeline-list li::before { left: 47px; } }
@media (max-width: 1000px) { .workbench-body { grid-template-columns: 220px minmax(0, 1fr); grid-template-rows: minmax(535px, 1fr) auto; overflow-y: auto; }.evidence-panel { grid-column: 1 / -1; min-height: 360px; max-height: 480px; border-top: 1px solid var(--line); border-left: 0; }.research-workbench { height: calc(100dvh - 58px); } }
@media (max-width: 760px) {
  .research-workbench { height: calc(100dvh - 58px); }
  .workbench-header { height: 56px; gap: 9px; padding: 0 12px; }
  .workbench-title h1 { font-size: 13px; }
  .back-button { padding: 6px; font-size: 0; }
  .header-actions { gap: 3px; }
  .workbench-body { display: block; overflow-y: auto; }
  .plan-panel { overflow: visible; padding: 15px; border-right: 0; border-bottom: 1px solid var(--line); }
  .plan-meta { grid-template-columns: repeat(3, 1fr); margin-top: 12px; padding: 10px; }
  .plan-meta div:last-child { grid-column: auto; }
  .budget-box, .plan-footer { display: none; }
  .activity-focus { margin-top: 12px; padding: 11px; }
  .activity-focus-icon { float: left; margin: 0 10px 0 0; }
  .activity-focus > p { clear: both; padding-top: 5px; }
  .process-panel { min-height: calc(100dvh - 210px); }
  .evidence-panel { display: flex; min-height: 380px; max-height: none; }
  .research-heading { padding: 18px 15px 14px; }
  .research-heading h2 { font-size: 18px; }
  .research-stats { gap: 10px; }
  .workbench-tabs { padding: 0 15px; }
  .process-scroll { overflow: visible; padding: 14px 15px 20px; }
  .process-card { padding: 13px; }
  .process-summary { font-size: 11px; }
  .timeline-list li { grid-template-columns: 38px minmax(0, 1fr); gap: 5px 9px; }
  .timeline-list li::before { left: 45px; }
  .timeline-list i { grid-column: 2; }
  .timeline-list time { grid-column: 1; grid-row: 1; }
  .timeline-list b { grid-column: 2; }
  .timeline-list span { grid-column: 2; }
  .note-composer { position: static; padding: 10px 15px 12px; }
  .note-chips { flex-wrap: nowrap; overflow-x: auto; }
  .note-chips button { flex-shrink: 0; }
}
</style>
