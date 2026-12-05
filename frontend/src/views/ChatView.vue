<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import UiIcon from '../components/ui/UiIcon.vue'
import PromptBar from '../components/ui/PromptBar.vue'
import ThinkingState from '../components/ui/ThinkingState.vue'
import { useSessionStore } from '../stores/sessions'
import { api, apiFetch } from '../api/client'

const emit = defineEmits(['notify'])
const route = useRoute()
const router = useRouter()
const sessions = useSessionStore()

const messages = ref([])
const input = ref('')
const busy = computed(() => sessions.busy)
const citations = ref([])
const trace = ref({})
const suggestions = ref([])
const selectedCitation = ref(null)
const abortController = ref(null)
const activeTask = ref(null)
const messageList = ref(null)
const followStream = ref(true)

const currentSession = computed(() => sessions.currentId)
const assessment = computed(() => trace.value.evidence_assessment || {})
const assessmentLabel = computed(() => ({ supported: '证据支持', partial: '部分支持', limited: '待补充证据' })[assessment.value.status] || (busy.value ? '评估中' : '等待证据'))

function notify(message, type = 'success') { emit('notify', { message, type }) }

function resetConversation() {
  messages.value = []
  citations.value = []
  trace.value = {}
  suggestions.value = []
  selectedCitation.value = null
}

async function loadConversation(id) {
  try {
    const data = await api(`/api/v1/sessions/${id}`)
    messages.value = data.messages || []
    const lastAnswer = [...messages.value].reverse().find(item => item.role === 'assistant')
    const metadata = lastAnswer?.metadata || {}
    citations.value = metadata.citations || []
    trace.value = metadata.evidence_trace || {}
    suggestions.value = metadata.suggestions || []
    selectedCitation.value = null
    followStream.value = true
  } catch (error) {
    notify(error.message, 'error')
  }
}

watch(() => sessions.openToken, async () => {
  if (sessions.currentId == null) { resetConversation(); return }
  await loadConversation(sessions.currentId)
}, { immediate: true })

function addMessage(role, content, meta = '') { messages.value.push({ role, content, meta }) }

async function copyMessage(message) {
  try { await navigator.clipboard.writeText(message.content); notify('回答已复制') }
  catch { notify('复制失败，请手动选择文本', 'error') }
}

function escapeHtml(value) {
  return String(value || '').replace(/[&<>"']/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character])
}

function renderMarkdown(value) {
  let html = escapeHtml(value)
  html = html.replace(/```([\s\S]*?)```/g, '<pre><code>$1</code></pre>')
  html = html.replace(/^### (.+)$/gm, '<h4>$1</h4>').replace(/^## (.+)$/gm, '<h3>$1</h3>').replace(/^# (.+)$/gm, '<h2>$1</h2>')
  html = html.replace(/^[-*] (.+)$/gm, '<li>$1</li>')
  html = html.replace(/(<li>.*<\/li>)/gs, '<ul>$1</ul>')
  html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/`([^`]+)`/g, '<code>$1</code>')
  html = html.replace(/\n{3,}/g, '\n\n')
  return html.replace(/\n/g, '<br>')
}

async function viewCitation(citation) {
  selectedCitation.value = { citation, citation_id: citation.id }
  if (citation.document_record_id != null) {
    try {
      selectedCitation.value = await api(`/api/v1/knowledge/citations/${encodeURIComponent(citation.id)}?document_id=${citation.document_record_id}${citation.chunk_id != null ? `&chunk_id=${citation.chunk_id}` : ''}`)
    } catch (error) {
      selectedCitation.value = { citation_id: citation.id, error: error.message, citation }
    }
  }
}

function parseSSE(buffer) {
  const chunks = buffer.split('\n\n')
  return { events: chunks.slice(0, -1), rest: chunks[chunks.length - 1] }
}

async function sendMessage() {
  const message = input.value.trim()
  if (!message || busy.value) return
  sessions.busy = true
  followStream.value = true
  citations.value = []; trace.value = {}; suggestions.value = []
  abortController.value = new AbortController()
  addMessage('user', message)
  addMessage('assistant', '正在启动证据检索…', '准备中')
  const pending = messages.value[messages.value.length - 1]
  pending.steps = ['已提交问题']
  let completed = false
  let taskId = null
  const startedAt = Date.now()
  input.value = ''
  try {
    const sessionId = sessions.currentId || (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}${Math.random()}`)
    if (!sessions.currentId) sessions.setCurrentSilently(sessionId)
    const task = await api('/api/v1/tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, mode: 'quick', session_id: sessionId }),
    })
    taskId = task.id
    activeTask.value = taskId
    const response = await apiFetch(`/api/v1/tasks/${taskId}/stream`, { signal: abortController.value.signal })
    if (!response.ok) throw new Error('任务事件流请求失败')
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const parsed = parseSSE(buffer); buffer = parsed.rest
      for (const raw of parsed.events) {
        const event = raw.match(/^event: (.+)$/m)?.[1]
        const dataText = raw.match(/^data: (.+)$/m)?.[1]
        if (!dataText) continue
        const data = JSON.parse(dataText)
        if (event === 'stage') {
          const label = data.label || data.stage || data.name
          pending.meta = label
          if (label && pending.steps.at(-1) !== label) pending.steps.push(label)
        }
        if (event === 'step_started' && data.name) {
          pending.meta = data.name
          if (pending.steps.at(-1) !== data.name) pending.steps.push(data.name)
        }
        if (event === 'answer_delta') pending.content = (pending.content === '正在启动证据检索…' ? '' : pending.content) + data.text
        if (event === 'task_completed') {
          completed = true
          pending.content = data.answer || '任务未产出可用回答。'
          pending.meta = `快速问答 · ${Date.now() - startedAt} ms`
          citations.value = data.citations || []
          suggestions.value = data.suggestions || []
          trace.value = {
            ...(data.evidence_trace || {}),
            evidence_assessment: data.evidence_assessment || data.evidence_trace?.evidence_assessment,
            evidence_level: data.evidence_level,
            confidence: data.confidence,
            warnings: data.warnings || [],
            used_tools: data.used_tools,
          }
          pending.metadata = { citations: citations.value, evidence_trace: trace.value, suggestions: suggestions.value }
        }
        if (event === 'task_failed') { completed = true; pending.content = data.error || '任务执行失败'; pending.meta = '请求失败' }
      }
    }
    if (!completed) pending.meta = '连接中断，回答可能不完整'
  } catch (error) {
    if (error.name === 'AbortError') {
      pending.meta = '已停止生成'
    } else {
      pending.content = error.message
      pending.meta = '请求失败，请检查服务状态'
    }
    if (taskId) {
      try { await api(`/api/v1/tasks/${taskId}/cancel`, { method: 'POST' }) } catch { /* task may already be terminal */ }
    }
  } finally {
    sessions.busy = false
    abortController.value = null
    activeTask.value = null
    await sessions.load()
  }
}

function stopMessage() {
  abortController.value?.abort()
}

function showAnswerEvidence(message) {
  const metadata = message.metadata || {}
  citations.value = metadata.citations || []; trace.value = metadata.evidence_trace || {}; suggestions.value = metadata.suggestions || []
}
function trackScroll() { const el = messageList.value; if (el) followStream.value = el.scrollHeight - el.scrollTop - el.clientHeight < 100 }
watch(() => messages.value.at(-1)?.content, async () => { await nextTick(); if (followStream.value && messageList.value) messageList.value.scrollTop = messageList.value.scrollHeight })

onMounted(() => {
  const preset = String(route.query.q || '').trim()
  if (!preset) return
  router.replace({ path: '/chat' })
  input.value = preset
  sendMessage()
})
</script>

<template>
  <section class="chat-layout">
    <div class="conversation-card">
      <div class="conversation-heading"><span><UiIcon name="chat" :size="16" />{{ currentSession ? '当前咨询' : '新的咨询' }}</span><span class="subtle-badge">循证模式</span></div>
      <div v-if="!messages.length" class="empty-chat"><div class="hero-orb"><UiIcon name="activity" :size="32" /></div><div class="welcome-label">YOUR EVIDENCE COMPANION</div><h1>每一个问题，<br>都有据可循。</h1><p>从医学资料中寻找答案，<br class="mobile-only">让每一条建议都有清晰的来处。</p><div class="prompt-grid">
        <button @click="input = '高血压患者如何进行生活方式管理？'"><UiIcon name="activity" /><b>慢病管理</b><small>高血压的生活方式建议</small><UiIcon name="right" :size="15" /></button>
        <button @click="input = '如何判断胸痛是否需要立即就医？'"><UiIcon name="shield" /><b>症状评估</b><small>了解胸痛的危险信号</small><UiIcon name="right" :size="15" /></button>
        <button @click="input = '二型糖尿病有哪些循证治疗方案？'"><UiIcon name="library" /><b>循证研究</b><small>查阅糖尿病治疗证据</small><UiIcon name="right" :size="15" /></button>
      </div></div>
      <div v-else ref="messageList" class="message-list" @scroll="trackScroll">
        <article v-for="(message, index) in messages" :key="index" :class="['message', message.role]">
          <div v-if="message.role === 'assistant'" class="assistant-avatar"><UiIcon name="activity" :size="18" /></div>
          <div class="message-body">
            <div class="message-label">{{ message.role === 'user' ? '你' : 'MediX' }}<span v-if="message.role === 'assistant'">医学证据助手</span></div>
            <ThinkingState v-if="message.steps?.length" :steps="message.steps" :busy="busy && index === messages.length - 1" :label="message.meta" />
            <div v-if="message.role === 'assistant'" class="message-content markdown-content" :class="{ streaming: busy && index === messages.length - 1 }" v-html="renderMarkdown(message.content)"></div>
            <div v-else class="message-content">{{ message.content }}</div>
            <div class="message-footer"><div v-if="message.meta && !message.steps?.length" class="message-meta">{{ message.meta }}</div><button v-if="message.role === 'assistant' && message.content" class="message-copy" @click="copyMessage(message)"><UiIcon name="copy" :size="13" />复制</button><button v-if="message.metadata?.citations?.length" class="message-copy" @click="showAnswerEvidence(message)"><UiIcon name="layers" :size="13" />查看 {{ message.metadata.citations.length }} 条来源</button></div>
          </div>
        </article>
      </div>
      <div class="composer-wrap"><PromptBar v-model="input" :busy="busy" @send="sendMessage" @stop="stopMessage" @knowledge="router.push('/knowledge')" /><div class="composer-note">回答仅供参考，不能替代专业医生的诊断和治疗。</div></div>
    </div>
    <aside class="evidence-rail">
      <div class="rail-title"><span><UiIcon name="layers" :size="17" />证据与来源</span><span class="subtle-badge">{{ citations.length }}</span></div>
      <div class="assessment-state" :class="assessment.status"><span class="chip-dot"></span>{{ assessmentLabel }}</div>
      <div v-if="Object.keys(trace).length" class="trace-card">
        <div class="trace-row"><span>检索候选</span><b>{{ trace.retrieved_count ?? '—' }}</b></div>
        <div class="trace-row"><span>知识缺口</span><b>{{ trace.missing_knowledge?.length || 0 }}</b></div>
        <div class="trace-row"><span>筛选来源</span><b>{{ trace.selected_ids?.length ?? '—' }}</b></div>
        <template v-if="assessment.status">
          <div class="trace-row"><span>引用覆盖</span><b>{{ assessment.citation_coverage == null ? '—' : `${Math.round(assessment.citation_coverage * 100)}%` }}</b></div>
          <div class="trace-row"><span>待核验内容</span><b>{{ assessment.review_findings?.length || 0 }} 条</b></div>
        </template>
        <details class="trace-details"><summary>查看处理详情</summary><div class="trace-row"><span>流程路由</span><b>{{ trace.route?.route || '—' }}</b></div><div class="trace-row"><span>生成背景</span><b>{{ trace.generated_count || 0 }}</b></div><p v-if="trace.kads_requirements?.length">{{ trace.kads_requirements.join('；') }}</p><p v-if="assessment.reasons?.length">{{ assessment.reasons.join('；') }}</p></details>
        <details v-if="trace.timings" class="trace-details" open><summary>耗时与用量</summary><div class="trace-row"><span>总耗时</span><b>{{ trace.timings.total_ms }} ms</b></div><div v-for="stage in trace.timings.stages || []" :key="stage.name + stage.ms" class="trace-row"><span>{{ stage.label || stage.name }}</span><b>{{ stage.ms }} ms</b></div><div v-if="trace.timings.usage?.calls" class="trace-row"><span>Token 用量</span><b>{{ trace.timings.usage.prompt_tokens }} + {{ trace.timings.usage.completion_tokens }}</b></div><div v-if="trace.timings.cost_usd != null" class="trace-row"><span>估算成本</span><b>${{ Number(trace.timings.cost_usd).toFixed(4) }}</b></div></details>
      </div>
      <div v-else class="evidence-placeholder"><div class="evidence-illustration"><UiIcon name="file" :size="30" /><UiIcon name="shield" :size="20" /></div><b>答案背后的依据</b><p>提问后，检索到的来源与核验结果会显示在这里。</p><div class="evidence-steps"><span>检索资料</span><UiIcon name="chevron" :size="12" /><span>核验依据</span><UiIcon name="chevron" :size="12" /><span>回答</span></div></div>
      <div class="rail-section"><div class="rail-heading">关键建议</div><div v-if="suggestions.length" class="suggestion-list"><div v-for="(item, index) in suggestions" :key="index" class="suggestion"><span>{{ String(index + 1).padStart(2, '0') }}</span>{{ item }}</div></div><div v-else class="rail-empty">回答生成后显示结构化建议。</div></div>
      <div class="rail-section"><div class="rail-heading">引用来源 <span>{{ citations.length }}</span></div><div v-if="citations.length" class="citation-list"><div v-for="(citation, index) in citations" :key="citation.id" class="citation"><div class="citation-type"><span class="citation-number">{{ index + 1 }}</span>{{ citation.type }}<span v-if="citation.content_fetched">· 已读取</span></div><button class="citation-link" @click="viewCitation(citation)">{{ citation.title }}</button><small v-if="citation.excerpt">{{ citation.excerpt }}</small><button class="source-open" @click="viewCitation(citation)">查看来源<UiIcon name="right" :size="13" /></button></div></div><div v-else class="rail-empty">尚无引用来源</div></div>
    </aside>
    <div v-if="selectedCitation" v-dialog="() => (selectedCitation = null)" class="product-modal" @click.self="selectedCitation = null">
      <section class="chunk-detail" role="dialog" aria-modal="true" aria-label="引用来源">
        <header><div><h3>引用来源</h3><p>{{ selectedCitation.document?.filename || selectedCitation.citation?.title || selectedCitation.citation_id }}</p></div><button aria-label="关闭引用来源" @click="selectedCitation = null"><UiIcon name="close" :size="16" /></button></header>
        <div class="source-detail-body"><p>{{ selectedCitation.chunk?.content || selectedCitation.citation?.excerpt || selectedCitation.message || selectedCitation.error || '此来源未提供正文片段。' }}</p><a v-if="selectedCitation.document?.id" :href="'/api/v1/knowledge/documents/' + selectedCitation.document.id + '/preview'" target="_blank" rel="noopener noreferrer">打开原文件 ↗</a><a v-else-if="selectedCitation.citation?.url" :href="selectedCitation.citation.url" target="_blank" rel="noopener noreferrer">打开外部来源 ↗</a></div>
      </section>
    </div>
  </section>
</template>
