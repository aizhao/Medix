<script setup>
import { computed, onMounted, ref } from 'vue'
import UiIcon from './ui/UiIcon.vue'

const emit = defineEmits(['notify'])
const traces = ref([])
const selected = ref(null)
const loading = ref(false)
const kindFilter = ref('all')

async function api(path, options = {}) {
  const response = await fetch(path, options)
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.detail || '请求失败')
  return data
}

async function load() {
  loading.value = true
  try {
    traces.value = await api('/api/v1/workspace/traces')
    if (!selected.value && traces.value.length) await open(traces.value[0])
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  } finally {
    loading.value = false
  }
}

async function open(trace) {
  try {
    selected.value = await api(`/api/v1/workspace/traces/${trace.id}`)
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  }
}

const events = computed(() => selected.value?.recorder?.events || [])
const visibleEvents = computed(() => kindFilter.value === 'all' ? events.value.filter(item => item.started_at != null) : events.value.filter(item => item.kind === kindFilter.value && item.started_at != null))
const bounds = computed(() => {
  const timed = events.value.filter(item => item.started_at != null)
  if (!timed.length) return null
  const min = Math.min(...timed.map(item => item.started_at))
  const max = Math.max(...timed.map(item => item.ended_at ?? item.started_at))
  return { min, span: Math.max(max - min, 0.0001) }
})

function barStyle(event) {
  if (!bounds.value) return {}
  const left = ((event.started_at - bounds.value.min) / bounds.value.span) * 100
  const duration = event.ended_at != null ? event.ended_at - event.started_at : 0
  const width = Math.max((duration / bounds.value.span) * 100, 0.6)
  return { left: `${Math.min(left, 100)}%`, width: `${width}%` }
}

function durationMs(event) {
  if (event.ended_at == null || event.started_at == null) return null
  return Math.round((event.ended_at - event.started_at) * 1000)
}

function offsetMs(event) {
  if (!bounds.value || event.started_at == null) return 0
  return Math.round((event.started_at - bounds.value.min) * 1000)
}

function fmtSpan(seconds) {
  if (seconds == null) return '—'
  return seconds >= 1 ? `${seconds.toFixed(2)} s` : `${Math.round(seconds * 1000)} ms`
}

function formatTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—'
}

const kindLabels = { task: '任务', step: '步骤', tool: '工具', llm: 'LLM' }
const statusLabels = { ok: '成功', error: '失败', skipped: '跳过', open: '进行中' }

onMounted(load)
</script>

<template>
  <section class="ws-page">
    <div class="ws-heading">
      <div>
        <div class="ws-eyebrow">EXECUTION TRACES</div>
        <h1>轨迹可视化</h1>
        <p>每次医学问答的流水线阶段都会记录为轨迹，按耗时相对位置绘制瀑布图，便于发现瓶颈与失败环节。</p>
      </div>
      <div class="ws-heading-actions">
        <button class="ws-btn" :disabled="loading" @click="load"><UiIcon name="refresh" :size="14" />刷新</button>
      </div>
    </div>

    <div v-if="selected" class="ws-stats">
      <div class="ws-stat"><span>事件数</span><strong>{{ selected.summary?.event_count ?? 0 }}</strong><small>{{ selected.summary?.closed_count ?? 0 }} 个已结束</small></div>
      <div class="ws-stat"><span>总跨度</span><strong>{{ fmtSpan(selected.summary?.total_span) }}</strong><small>首事件到末事件</small></div>
      <div class="ws-stat"><span>失败事件</span><strong>{{ selected.summary?.status_counts?.error ?? 0 }}</strong><small>执行异常的节点</small></div>
      <div class="ws-stat"><span>未完成</span><strong>{{ selected.summary?.open_count ?? 0 }}</strong><small>仍在进行中的节点</small></div>
    </div>

    <div class="ws-split">
      <div class="ws-card">
        <div class="ws-card-head"><h2>轨迹列表</h2><span>{{ traces.length }} 条</span></div>
        <div class="ws-list">
          <button v-for="trace in traces" :key="trace.id" :class="['ws-list-item', { active: selected?.id === trace.id }]" @click="open(trace)">
            <b>{{ trace.question || '（未记录问题）' }}</b>
            <small>{{ trace.mode || 'single_agent' }} · {{ fmtSpan(trace.summary?.total_span) }} · {{ formatTime(trace.created_at) }}</small>
          </button>
          <div v-if="!traces.length" class="ws-empty">暂无轨迹记录。完成一次临床问答后，这里会自动出现流水线轨迹。</div>
        </div>
      </div>

      <div class="ws-card">
        <div class="ws-card-head">
          <h2>{{ selected?.question || '选择一条轨迹' }}</h2>
          <div class="ws-inline-tools">
            <select v-model="kindFilter" class="ws-btn ws-btn-sm" aria-label="事件类型筛选">
              <option value="all">全部类型</option>
              <option v-for="(label, kind) in kindLabels" :key="kind" :value="kind">{{ label }}</option>
            </select>
          </div>
        </div>
        <div class="ws-card-body">
          <template v-if="selected && visibleEvents.length">
            <div class="ws-legend">
              <span><i class="ws-kind-task"></i>任务</span>
              <span><i class="ws-kind-step"></i>步骤</span>
              <span><i class="ws-kind-tool"></i>工具</span>
              <span><i class="ws-kind-llm"></i>LLM</span>
              <span><i style="background:var(--red)"></i>失败</span>
            </div>
            <div class="ws-waterfall">
              <div v-for="event in visibleEvents" :key="event.id" class="ws-wf-row" :title="JSON.stringify(event.meta || {})">
                <span class="ws-wf-name"><i :class="['ws-wf-kind', 'ws-kind-' + event.kind]"></i>{{ event.name }}</span>
                <div class="ws-wf-track">
                  <i :class="['ws-wf-bar', event.status]" :style="barStyle(event)"></i>
                </div>
                <span class="ws-wf-ms">{{ durationMs(event) != null ? durationMs(event) + ' ms' : '—' }}</span>
              </div>
            </div>

            <details class="ws-details" style="margin-top:18px">
              <summary>事件明细（{{ visibleEvents.length }}）</summary>
              <div class="ws-table-wrap" style="margin-top:8px">
                <table class="ws-table">
                  <thead><tr><th>名称</th><th>类型</th><th>状态</th><th>开始偏移</th><th>耗时</th><th>任务</th></tr></thead>
                  <tbody>
                    <tr v-for="event in visibleEvents" :key="event.id">
                      <td><b>{{ event.name }}</b><div class="ws-mono">{{ event.id }}</div></td>
                      <td>{{ kindLabels[event.kind] || event.kind }}</td>
                      <td><span :class="['ws-badge', event.status]">{{ statusLabels[event.status] || event.status }}</span></td>
                      <td>{{ offsetMs(event) }} ms</td>
                      <td>{{ durationMs(event) ?? '—' }} ms</td>
                      <td class="ws-mono">{{ event.task_id || '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </details>
          </template>
          <div v-else class="ws-empty">
            选择左侧一条轨迹查看瀑布图。轨迹来自临床问答流水线的阶段耗时：证据检索、生成、核验等。
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style src="../workspace.css"></style>
