<script setup>
import { computed, onMounted, ref } from 'vue'
import UiIcon from './ui/UiIcon.vue'

const emit = defineEmits(['notify'])
const history = ref([])
const current = ref(null)
const loading = ref(false)
const uploading = ref(false)
const fileInput = ref(null)

async function api(path, options = {}) {
  const response = await fetch(path, options)
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.detail || '请求失败')
  return data
}

async function load() {
  loading.value = true
  try {
    history.value = await api('/api/v1/workspace/archive')
    if (!current.value && history.value.length) await open(history.value[0])
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  } finally {
    loading.value = false
  }
}

async function open(record) {
  try {
    current.value = await api(`/api/v1/workspace/archive/${record.id}`)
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
    const record = await api('/api/v1/workspace/archive', { method: 'POST', body: form })
    current.value = record
    emit('notify', { message: `档案分析完成：${record.summary?.file_count ?? 0} 个文件` })
    await load()
  } catch (error) {
    emit('notify', { message: error.message, type: 'error' })
  } finally {
    uploading.value = false
    event.target.value = ''
  }
}

const summary = computed(() => current.value?.summary || {})
const members = computed(() => (summary.value.members || []).filter(item => !item.is_dir))

function formatBytes(bytes) {
  if (bytes == null) return '—'
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${bytes} B`
}

function formatTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—'
}

const categoryLabels = { text: '文本', document: '文档', table: '表格', image: '图片', archive: '归档', other: '其他' }

onMounted(load)
</script>

<template>
  <section class="ws-page">
    <div class="ws-heading">
      <div>
        <div class="ws-eyebrow">ARCHIVE INSPECTOR</div>
        <h1>档案分析</h1>
        <p>上传 zip / tar 归档，概览成员构成与类型分布，并安全抽取文本内容——不落盘解压，免疫 zip-slip。</p>
      </div>
      <div class="ws-heading-actions">
        <button class="ws-btn" :disabled="loading" @click="load"><UiIcon name="refresh" :size="14" />刷新</button>
      </div>
    </div>

    <div class="ws-dropzone">
      <b>{{ uploading ? '正在解析归档…' : '上传归档文件' }}</b>
      <p>支持 .zip / .tar / .tar.gz / .tgz / .tar.bz2 / .tar.xz，最大 20MB。文本类成员会抽取前 3000 字符预览。</p>
      <input ref="fileInput" type="file" accept=".zip,.tar,.gz,.tgz,.bz2,.xz" @change="onFile">
      <button class="ws-btn ws-btn-primary" :disabled="uploading" @click="fileInput?.click()">
        <UiIcon name="upload" :size="14" />{{ uploading ? '解析中…' : '选择归档' }}
      </button>
    </div>

    <div v-if="current" class="ws-stats">
      <div class="ws-stat"><span>文件数</span><strong>{{ summary.file_count ?? 0 }}</strong><small>{{ current.filename }}</small></div>
      <div class="ws-stat"><span>目录数</span><strong>{{ summary.dir_count ?? 0 }}</strong><small>格式 {{ summary.format || '—' }}</small></div>
      <div class="ws-stat"><span>解压总大小</span><strong>{{ formatBytes(summary.total_size) }}</strong><small>成员累计</small></div>
      <div class="ws-stat"><span>文本抽取</span><strong>{{ current.text_count ?? 0 }}</strong><small>文本类成员数</small></div>
    </div>

    <div class="ws-split">
      <div class="ws-card">
        <div class="ws-card-head"><h2>分析历史</h2><span>{{ history.length }} 条</span></div>
        <div class="ws-list">
          <button v-for="item in history" :key="item.id" :class="['ws-list-item', { active: current?.id === item.id }]" @click="open(item)">
            <b>{{ item.filename }}</b>
            <small>{{ item.file_count ?? 0 }} 个文件 · {{ formatBytes(item.total_size) }} · {{ formatTime(item.created_at) }}</small>
          </button>
          <div v-if="!history.length" class="ws-empty">还没有档案记录，上传一个 zip 开始。</div>
        </div>
      </div>

      <div class="ws-card">
        <div class="ws-card-head"><h2>{{ current?.filename || '档案概览' }}</h2><span v-if="current">{{ members.length }} 个文件成员</span></div>
        <div class="ws-card-body">
          <template v-if="current">
            <div v-if="Object.keys(summary.categories || {}).length" class="ws-chip-list" style="margin-bottom:16px">
              <span v-for="(count, category) in summary.categories" :key="category" class="ws-chip">{{ categoryLabels[category] || category }} · {{ count }}</span>
            </div>

            <h3 class="ws-subhead">文件成员</h3>
            <div class="ws-table-wrap" style="max-height:360px">
              <table class="ws-table">
                <thead><tr><th>名称</th><th>类型</th><th>大小</th></tr></thead>
                <tbody>
                  <tr v-for="member in members" :key="member.name">
                    <td><b class="ws-mono">{{ member.name }}</b></td>
                    <td>{{ categoryLabels[member.category] || member.category }}</td>
                    <td>{{ formatBytes(member.size) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <template v-if="current.texts?.length">
              <h3 class="ws-subhead" style="margin-top:20px">文本预览（{{ current.texts.length }}）</h3>
              <details v-for="text in current.texts" :key="text.name" class="ws-details">
                <summary>{{ text.name }}</summary>
                <pre class="ws-report" style="margin-top:6px">{{ text.content }}</pre>
              </details>
            </template>

            <details class="ws-details" style="margin-top:18px">
              <summary>Markdown 概览报告</summary>
              <pre class="ws-report" style="margin-top:8px">{{ current.markdown }}</pre>
            </details>
          </template>
          <div v-else class="ws-empty">上传归档后，这里会显示成员清单、类型分布和文本内容预览。</div>
        </div>
      </div>
    </div>
  </section>
</template>

<style src="../workspace.css"></style>
