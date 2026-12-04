<script setup>
import { computed, onMounted, ref } from 'vue'
import UiIcon from './ui/UiIcon.vue'

const emit = defineEmits(['notify'])
const requests = ref([])
const audit = ref([])
const summary = ref({})
const loading = ref(false)
const submitting = ref(false)
const action = ref('')
const note = ref('')
const forceHuman = ref(true)
const reasons = ref({})

async function api(path, options = {}) {
  const response = await fetch(path, options)
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.detail || '请求失败')
  return data
}

async function load() {
  loading.value = true
  try {
    const data = await api('/api/v1/workspace/hitl/requests')
    requests.value = data.requests || []
    audit.value = data.audit || []
    summary.value = data.summary || {}
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  } finally {
    loading.value = false
  }
}

async function submit() {
  const text = action.value.trim()
  if (!text || submitting.value) return
  submitting.value = true
  try {
    const created = await api('/api/v1/workspace/hitl/requests', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        action: text,
        context: note.value.trim() ? { note: note.value.trim() } : {},
        force_human: forceHuman.value
      })
    })
    const message = created.status === 'pending'
      ? '审批请求已进入队列'
      : created.status === 'approved' ? '已按策略自动放行' : '已按策略自动拒绝'
    emit('notify', { message })
    action.value = ''
    note.value = ''
    await load()
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  } finally {
    submitting.value = false
  }
}

async function decide(item, verdict) {
  try {
    await api(`/api/v1/workspace/hitl/requests/${item.id}/${verdict}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason: reasons.value[item.id] || '' })
    })
    emit('notify', { message: verdict === 'approve' ? '已批准该操作' : '已拒绝该操作' })
    delete reasons.value[item.id]
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  }
  await load()
}

const pending = computed(() => requests.value.filter(item => item.status === 'pending'))
const decided = computed(() => requests.value.filter(item => item.status !== 'pending'))
const statusLabel = { pending: '待审批', approved: '已批准', rejected: '已拒绝', expired: '已过期' }
const eventLabels = { request: '发起', decision: '决定' }

function formatTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—'
}

onMounted(load)
</script>

<template>
  <section class="ws-page">
    <div class="ws-heading">
      <div>
        <div class="ws-eyebrow">HUMAN IN THE LOOP</div>
        <h1>审批中心</h1>
        <p>敏感操作在人工确认前保持挂起；只读操作按默认策略自动放行，所有决定全程留痕。</p>
      </div>
      <div class="ws-heading-actions">
        <button class="ws-btn" :disabled="loading" @click="load"><UiIcon name="refresh" :size="14" />刷新</button>
      </div>
    </div>

    <div class="ws-stats">
      <div class="ws-stat"><span>待审批</span><strong>{{ summary.pending ?? 0 }}</strong><small>等待人工决定</small></div>
      <div class="ws-stat"><span>已批准</span><strong>{{ summary.approved ?? 0 }}</strong><small>含策略自动放行</small></div>
      <div class="ws-stat"><span>已拒绝</span><strong>{{ summary.rejected ?? 0 }}</strong><small>高危操作被拦截</small></div>
      <div class="ws-stat"><span>已过期</span><strong>{{ summary.expired ?? 0 }}</strong><small>超时未审批</small></div>
    </div>

    <div class="ws-card">
      <div class="ws-card-head"><h2>发起审批请求</h2><span>读取 / 查询类操作自动放行，删除 / 发布 / 支付等强制转人工</span></div>
      <div class="ws-card-body">
        <form class="ws-form-row" @submit.prevent="submit">
          <label class="ws-field grow">操作描述
            <input v-model="action" maxlength="120" placeholder="例如：删除全部历史会话 / 发布研究结论">
          </label>
          <label class="ws-field grow">补充说明（可选）
            <input v-model="note" maxlength="200" placeholder="影响范围、执行原因等">
          </label>
          <label class="ws-inline-check"><input v-model="forceHuman" type="checkbox">强制人工审批</label>
          <button class="ws-btn ws-btn-primary" :disabled="submitting || !action.trim()">
            <UiIcon name="shield" :size="14" />提交
          </button>
        </form>
        <p class="ws-hint">提示：命中“清空 / 删除全部 / rm -rf / truncate”等模式的请求会被策略直接拒绝；取消勾选强制人工后，只读类操作将自动批准。</p>
      </div>
    </div>

    <div class="ws-card">
      <div class="ws-card-head"><h2>待审批队列</h2><span>{{ pending.length }} 项</span></div>
      <div class="ws-card-body">
        <div v-if="!pending.length" class="ws-empty">当前没有待审批请求。</div>
        <article v-for="item in pending" :key="item.id" class="ws-approval">
          <header><b>{{ item.action }}</b><span class="ws-badge pending">待审批</span></header>
          <p v-if="Object.keys(item.context || {}).length" class="ws-mono">{{ JSON.stringify(item.context) }}</p>
          <small>{{ formatTime(item.created_at) }} · {{ item.id }}</small>
          <div class="ws-form-row">
            <input v-model="reasons[item.id]" class="grow" maxlength="120" placeholder="审批意见（可选）">
            <button class="ws-btn ws-btn-ok ws-btn-sm" @click="decide(item, 'approve')"><UiIcon name="check" :size="13" />批准</button>
            <button class="ws-btn ws-btn-danger ws-btn-sm" @click="decide(item, 'reject')"><UiIcon name="close" :size="13" />拒绝</button>
          </div>
        </article>
      </div>
    </div>

    <div class="ws-card">
      <div class="ws-card-head"><h2>已决记录</h2><span>共 {{ decided.length }} 项</span></div>
      <div class="ws-card-body ws-table-wrap">
        <table class="ws-table">
          <thead><tr><th>操作</th><th>结果</th><th>决定人</th><th>原因</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="item in decided" :key="item.id">
              <td><b>{{ item.action }}</b><div class="ws-mono">{{ item.id }}</div></td>
              <td><span :class="['ws-badge', item.status]">{{ statusLabel[item.status] || item.status }}</span><div v-if="item.auto" class="ws-mono">自动</div></td>
              <td>{{ item.decided_by || '—' }}</td>
              <td>{{ item.reason || '—' }}</td>
              <td>{{ formatTime(item.decided_at || item.created_at) }}</td>
            </tr>
            <tr v-if="!decided.length"><td colspan="5" class="ws-empty">尚无审批记录。</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="ws-card">
      <div class="ws-card-head"><h2>审计日志</h2><span>{{ audit.length }} 条</span></div>
      <div class="ws-card-body">
        <div v-if="!audit.length" class="ws-empty">审计日志为空。</div>
        <table v-else class="ws-table">
          <thead><tr><th>事件</th><th>请求</th><th>状态</th><th>操作者</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="(entry, index) in audit.slice().reverse()" :key="index">
              <td>{{ eventLabels[entry.event] || entry.event }}</td>
              <td class="ws-mono">{{ entry.request_id }}</td>
              <td><span v-if="entry.status" :class="['ws-badge', entry.status]">{{ statusLabel[entry.status] || entry.status }}</span><span v-else>—</span></td>
              <td>{{ entry.by }}</td>
              <td>{{ formatTime(entry.at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </section>
</template>

<style src="../workspace.css"></style>
