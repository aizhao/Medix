<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import UiIcon from './ui/UiIcon.vue'
import { api } from '../api/client'

const emit = defineEmits(['notify'])
const router = useRouter()
const history = ref([])
const current = ref(null)
const loading = ref(false)
const uploading = ref(false)
const fileInput = ref(null)


async function load() {
  loading.value = true
  try {
    history.value = await api('/api/v1/workspace/analysis')
    if (!current.value && history.value.length) await open(history.value[0])
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  } finally {
    loading.value = false
  }
}

async function open(record) {
  try {
    current.value = await api(`/api/v1/workspace/analysis/${record.id}`)
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  }
}

async function onFile(event) {
  const file = event.target.files?.[0]
  if (!file) return
  uploading.value = true
  try {
    const form = new FormData()
    form.append('file', file)
    const upload = await api('/api/v1/tasks/uploads', { method: 'POST', body: form })
    const task = await api('/api/v1/tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mode: 'data',
        message: `分析数据表 ${file.name}`,
        title: `数据分析 · ${file.name}`,
        upload_id: upload.upload_id,
      }),
    })
    emit('notify', { message: '已创建数据分析任务' })
    router.push(`/tasks/${task.id}`)
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  } finally {
    uploading.value = false
    event.target.value = ''
  }
}

const result = computed(() => current.value?.result || null)
const missingTotal = computed(() => (result.value?.columns || []).reduce((sum, col) => sum + (col.missing || 0), 0))

function fmt(value, digits = 3) {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value !== 'number') return String(value)
  if (Number.isInteger(value)) return String(value)
  return Math.abs(value) >= 1e6 || (value !== 0 && Math.abs(value) < 1e-4)
    ? value.toExponential(2)
    : String(Number(value.toFixed(digits)))
}

function columnDetails(col) {
  if (col.type === 'numeric') {
    return [
      ['样本 / 缺失', `${col.valid ?? 0} / ${col.missing ?? 0}`],
      ['均值', fmt(col.mean)],
      ['中位数', fmt(col.median)],
      ['标准差', fmt(col.std)],
      ['范围', `${fmt(col.min)} ~ ${fmt(col.max)}`],
      ['Q1 / Q3', `${fmt(col.q1)} / ${fmt(col.q3)}`]
    ]
  }
  if (col.type === 'categorical') {
    return [
      ['类别数', fmt(col.n_unique)],
      ['众数', fmt(col.mode)],
      ['缺失', fmt(col.missing)],
      ['前几类', (col.top || []).slice(0, 3).map(item => `${item.value}×${item.count}`).join('，') || '—']
    ]
  }
  if (col.type === 'datetime') {
    return [
      ['有效 / 缺失', `${col.valid ?? 0} / ${col.missing ?? 0}`],
      ['范围', col.min || col.max ? `${col.min || '—'} ~ ${col.max || '—'}` : '—'],
      ['跨度', col.span_days != null ? `${col.span_days} 天` : '—']
    ]
  }
  return [
    ['唯一值', fmt(col.n_unique)],
    ['平均长度', fmt(col.avg_length)],
    ['缺失', fmt(col.missing)]
  ]
}

function formatTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—'
}

const typeLabels = { numeric: '数值', categorical: '类别', datetime: '时间', text: '文本', empty: '空列' }

onMounted(load)
</script>

<template>
  <section class="ws-page">
    <div class="ws-heading">
      <div>
        <div class="ws-eyebrow">DATA WORKBENCH</div>
        <h1>数据分析</h1>
        <p>上传 CSV / TSV 表格即可创建数据分析任务：自动推断列类型、统计分布与相关性，并产出 Word 报告、Markdown 与 Excel 工作簿。</p>
      </div>
      <div class="ws-heading-actions">
        <button class="ws-btn" :disabled="loading" @click="load"><UiIcon name="refresh" :size="14" />刷新</button>
      </div>
    </div>

    <div class="ws-dropzone">
      <b>{{ uploading ? '正在创建任务…' : '上传表格数据' }}</b>
      <p>支持 .csv / .tsv / .txt，最大 20MB。文件仅保存在本服务的数据卷中。</p>
      <input ref="fileInput" type="file" accept=".csv,.tsv,.txt,.tab" @change="onFile">
      <button class="ws-btn ws-btn-primary" :disabled="uploading" @click="fileInput?.click()">
        <UiIcon name="upload" :size="14" />{{ uploading ? '创建中…' : '选择文件' }}
      </button>
    </div>

    <div v-if="result" class="ws-stats">
      <div class="ws-stat"><span>数据行数</span><strong>{{ result.row_count }}</strong><small>{{ current.filename }}</small></div>
      <div class="ws-stat"><span>列数</span><strong>{{ result.headers.length }}</strong><small>{{ result.columns.filter(c => c.type === 'numeric').length }} 个数值列</small></div>
      <div class="ws-stat"><span>相关性对</span><strong>{{ result.correlations.length }}</strong><small>Pearson，样本 ≥ 3</small></div>
      <div class="ws-stat"><span>缺失值</span><strong>{{ missingTotal }}</strong><small>全部列合计</small></div>
    </div>

    <div class="ws-split">
      <div class="ws-card">
        <div class="ws-card-head"><h2>分析历史</h2><span>{{ history.length }} 条</span></div>
        <div class="ws-list">
          <button v-for="item in history" :key="item.id" :class="['ws-list-item', { active: current?.id === item.id }]" @click="open(item)">
            <b>{{ item.filename }}</b>
            <small>{{ item.row_count }} 行 × {{ item.column_count }} 列 · {{ formatTime(item.created_at) }}</small>
          </button>
          <div v-if="!history.length" class="ws-empty">还没有分析记录，上传一个 CSV 开始。</div>
        </div>
      </div>

      <div class="ws-card">
        <div class="ws-card-head">
          <h2>{{ current?.filename || '分析结果' }}</h2>
          <div v-if="current" class="ws-inline-tools">
            <a class="ws-btn ws-btn-sm" :href="`/api/v1/workspace/analysis/${current.id}/export?fmt=docx`"><UiIcon name="file" :size="13" />导出 Word</a>
            <a class="ws-btn ws-btn-sm" :href="`/api/v1/workspace/analysis/${current.id}/export?fmt=xlsx`"><UiIcon name="file" :size="13" />导出 Excel</a>
          </div>
        </div>
        <div class="ws-card-body">
          <template v-if="result">
            <h3 class="ws-subhead">列概览</h3>
            <div class="ws-grid-2">
              <div v-for="col in result.columns" :key="col.name" class="ws-col-card">
                <header><b>{{ col.name || '（未命名）' }}</b><span :class="['ws-badge', col.type === 'numeric' ? 'ok' : '']">{{ typeLabels[col.type] || col.type }}</span></header>
                <dl>
                  <template v-for="([label, value]) in columnDetails(col)" :key="label">
                    <dt>{{ label }}</dt><dd :title="String(value)">{{ value }}</dd>
                  </template>
                </dl>
              </div>
            </div>

            <template v-if="result.correlations.length">
              <h3 class="ws-subhead" style="margin-top:20px">相关性（按 |r| 降序）</h3>
              <div class="ws-table-wrap">
                <table class="ws-table">
                  <thead><tr><th>列 A</th><th>列 B</th><th>样本数</th><th>Pearson r</th></tr></thead>
                  <tbody>
                    <tr v-for="(pair, index) in result.correlations" :key="index">
                      <td>{{ pair.x }}</td><td>{{ pair.y }}</td><td>{{ pair.n }}</td><td><b>{{ fmt(pair.pearson) }}</b></td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </template>

            <h3 class="ws-subhead" style="margin-top:20px">数据预览（前 {{ result.preview.length }} 行）</h3>
            <div class="ws-table-wrap">
              <table class="ws-table">
                <thead><tr><th v-for="header in result.headers" :key="header">{{ header }}</th></tr></thead>
                <tbody>
                  <tr v-for="(row, index) in result.preview" :key="index">
                    <td v-for="(cell, cellIndex) in row" :key="cellIndex">{{ cell }}</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <details class="ws-details" style="margin-top:18px">
              <summary>Markdown 报告全文</summary>
              <pre class="ws-report" style="margin-top:8px">{{ current.markdown }}</pre>
            </details>
          </template>
          <div v-else class="ws-empty">上传表格后，这里会显示每个列的统计摘要、相关性和数据预览。</div>
        </div>
      </div>
    </div>
  </section>
</template>

<style src="../workspace.css"></style>
