<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import UiIcon from './ui/UiIcon.vue'
import { api } from '../api/client'

const emit = defineEmits(['notify'])
const router = useRouter()

const documents = ref([])
const stats = ref({})
const loading = ref(true)
const loadError = ref('')
const page = ref(1)
const pageSize = 12
const chunksBusy = ref(false)
const chunksError = ref('')
let chunksRequest = 0
let knowledgeRequest = 0
const actionIds = ref([])
const uploadBusy = ref(false)
const selectedIds = ref([])
const search = ref('')
const statusFilter = ref('all')
const categoryFilter = ref('all')
const uploadInput = ref(null)
const collections = ref([])
const collectionFilter = ref('all')
const showCollectionForm = ref(false)
const newCollectionName = ref('')
const collectionBusy = ref(false)
const uploadSettings = reactive({ category: 'clinical_guideline', source_type: 'internal', authority_level: 'high', collection_id: '' })
const previewDoc = ref(null)
const editDoc = ref(null)
const editForm = reactive({ category: '', source_type: '', authority_level: '', tags: '', corpus_id: '' })
const chunksDoc = ref(null)
const chunks = ref([])
const chunkQuery = ref('')
const chunkPage = ref(1)
const chunkPages = ref(1)
const chunkTotal = ref(0)
const jobsDoc = ref(null)
const jobs = ref([])
const expandedChunk = ref(null)
const confirmState = reactive({ open: false, title: '', message: '', danger: false, action: null, busy: false })
let pollTimer

const categories = [
  ['unclassified', '未分类'],
  ['clinical_guideline', '临床指南'],
  ['drug_label', '药品说明书'],
  ['textbook', '医学教材'],
  ['research', '研究论文'],
]

const filteredDocuments = computed(() => {
  const keyword = search.value.trim().toLowerCase()
  return documents.value.filter(doc => {
    if (collectionFilter.value !== 'all' && doc.corpus_id !== collectionFilter.value) return false
    return !keyword || [doc.filename, doc.category, doc.publisher, doc.external_id, doc.corpus_id, ...(doc.tags || [])].join(' ').toLowerCase().includes(keyword)
  })
})
const allSelected = computed(() => filteredDocuments.value.length > 0 && filteredDocuments.value.every(doc => selectedIds.value.includes(doc.id)))
const pageCount = computed(() => Math.max(1, Math.ceil(filteredDocuments.value.length / pageSize)))
const pagedDocuments = computed(() => filteredDocuments.value.slice((page.value - 1) * pageSize, page.value * pageSize))
watch([search, statusFilter, categoryFilter], () => { page.value = 1 })
watch(pageCount, count => { page.value = Math.min(page.value, count) })
const processingCount = computed(() => (stats.value.processing || 0) + (stats.value.indexing || 0))


function notify(message, type = 'success') { emit('notify', { message, type }) }

async function loadKnowledge(silent = false) {
  const request = ++knowledgeRequest
  if (!silent) loading.value = true
  try {
    const query = new URLSearchParams()
    if (statusFilter.value !== 'all') query.set('status', statusFilter.value)
    if (categoryFilter.value !== 'all') query.set('category', categoryFilter.value)
    const [items, summary] = await Promise.all([
      api(`/api/v1/knowledge/documents${query.toString() ? `?${query}` : ''}`),
      api('/api/v1/knowledge/stats'),
    ])
    if (request !== knowledgeRequest) return
    loadError.value = ''
    documents.value = items
    stats.value = summary
    selectedIds.value = selectedIds.value.filter(id => items.some(doc => doc.id === id))
  } catch (error) {
    if (request === knowledgeRequest) loadError.value = error.message
  } finally { if (request === knowledgeRequest) loading.value = false }
}

async function loadCollections() {
  try { collections.value = await api('/api/v1/knowledge/collections') }
  catch (error) { notify(`集合加载失败：${error.message}`, 'error') }
}

async function createCollection() {
  const name = newCollectionName.value.trim()
  if (!name || collectionBusy.value) return
  collectionBusy.value = true
  try {
    const collection = await api('/api/v1/knowledge/collections', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })
    newCollectionName.value = ''
    showCollectionForm.value = false
    await loadCollections()
    collectionFilter.value = collection.id
    notify(`已创建集合「${collection.name}」`)
  } catch (error) { notify(error.message, 'error') }
  finally { collectionBusy.value = false }
}

async function renameCollection(collection) {
  const name = window.prompt('新的集合名称', collection.name)?.trim()
  if (!name || name === collection.name) return
  try {
    await api(`/api/v1/knowledge/collections/${collection.id}`, {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })
    await loadCollections()
    notify('集合已重命名')
  } catch (error) { notify(error.message, 'error') }
}

async function removeCollection(collection) {
  askConfirm('删除集合？', `「${collection.name}」中的文档会保留，但会移出该集合。`, async () => {
    await api(`/api/v1/knowledge/collections/${collection.id}`, { method: 'DELETE' })
    if (collectionFilter.value === collection.id) collectionFilter.value = 'all'
    if (uploadSettings.collection_id === collection.id) uploadSettings.collection_id = ''
    await Promise.all([loadCollections(), loadKnowledge(true)])
    notify('集合已删除')
  }, true)
}

function collectionName(id) {
  return collections.value.find(item => item.id === id)?.name || ''
}

function currentCollection() {
  return collections.value.find(item => item.id === collectionFilter.value) || null
}

async function uploadDocuments(event) {
  const files = [...(event.target.files || [])]
  if (!files.length) return
  uploadBusy.value = true
  let succeeded = 0
  for (const file of files) {
    const body = new FormData()
    body.append('file', file)
    body.append('category', uploadSettings.category)
    body.append('source_type', uploadSettings.source_type)
    body.append('authority_level', uploadSettings.authority_level)
    if (uploadSettings.collection_id) body.append('collection_id', uploadSettings.collection_id)
    try {
      await api('/api/v1/knowledge/upload', { method: 'POST', body })
      succeeded += 1
    } catch (error) {
      notify(`${file.name}：${error.message}`, 'error')
    }
  }
  if (succeeded) notify(`已上传 ${succeeded} 个文件`)
  uploadBusy.value = false
  event.target.value = ''
  await Promise.all([loadKnowledge(true), loadCollections()])
}

async function runAction(doc, action, successMessage) {
  if (actionIds.value.includes(doc.id)) return
  actionIds.value.push(doc.id)
  try {
    await api(`/api/v1/knowledge/documents/${doc.id}/${action}`, { method: 'POST' })
    notify(successMessage)
    await loadKnowledge(true)
  } catch (error) { notify(error.message, 'error') }
  finally { actionIds.value = actionIds.value.filter(id => id !== doc.id) }
}

function prepare(doc) { return runAction(doc, 'prepare', '已开始解析并切片') }
function retry(doc) { return runAction(doc, 'retry', '已重新提交失败任务') }
function reparse(doc) {
  askConfirm('重新解析文档？', '将重新生成切片并使当前向量失效，完成后需要重新生成向量。', () => runAction(doc, 'reparse', '已开始重新解析'))
}
function indexDoc(doc, reindex = false) {
  askConfirm(reindex ? '重新生成向量？' : '生成向量？', `将把 ${doc.total_chunks || 0} 个切片写入向量知识库。`, () => runAction(doc, reindex ? 'reindex' : 'index', reindex ? '已开始重新生成向量' : '已开始生成向量'))
}

function askConfirm(title, message, action, danger = false) {
  Object.assign(confirmState, { open: true, title, message, action, danger, busy: false })
}
async function confirmAction() {
  confirmState.busy = true
  try { await confirmState.action?.(); confirmState.open = false }
  catch (error) { notify(error.message, 'error') }
  finally { confirmState.busy = false }
}

async function analyzeDocument(doc) {
  try {
    const task = await api('/api/v1/tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mode: 'document',
        message: `分析文档《${doc.filename}》的结构与内容`,
        title: `文档分析 · ${doc.filename}`,
        document_id: doc.id,
      }),
    })
    notify('已创建文档分析任务')
    router.push(`/tasks/${task.id}`)
  } catch (error) { notify(error.message, 'error') }
}

async function deleteDocument(doc) {
  askConfirm('删除文档？', `“${doc.filename}”的原文件、切片、任务记录和向量将被永久删除。`, async () => {
    await api(`/api/v1/knowledge/documents/${doc.id}`, { method: 'DELETE' })
    notify('文档及关联数据已删除')
    selectedIds.value = selectedIds.value.filter(id => id !== doc.id)
    await Promise.all([loadKnowledge(true), loadCollections()])
  }, true)
}

function openEditor(doc) {
  editDoc.value = doc
  editForm.category = doc.category || 'unclassified'
  editForm.source_type = doc.source_type || 'internal'
  editForm.authority_level = doc.authority_level || 'unknown'
  editForm.corpus_id = doc.corpus_id || ''
  editForm.tags = (doc.tags || []).join('，')
}
async function saveMetadata() {
  try {
    await api(`/api/v1/knowledge/documents/${editDoc.value.id}`, {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...editForm, tags: editForm.tags.split(/[，,]/).map(item => item.trim()).filter(Boolean) }),
    })
    editDoc.value = null
    notify('文档信息已更新')
    await Promise.all([loadKnowledge(true), loadCollections()])
  } catch (error) { notify(error.message, 'error') }
}

async function openChunks(doc, page = 1) {
  const request = ++chunksRequest
  chunksBusy.value = true
  chunksError.value = ''
  chunks.value = []
  chunksDoc.value = doc
  chunkPage.value = page
  try {
    const query = new URLSearchParams({ q: chunkQuery.value, page: String(page), page_size: '12' })
    const data = await api(`/api/v1/knowledge/documents/${doc.id}/chunks/search?${query}`)
    if (request !== chunksRequest) return
    chunks.value = data.items
    chunkPages.value = data.pages
    chunkTotal.value = data.total
  } catch (error) { if (request === chunksRequest) chunksError.value = error.message }
  finally { if (request === chunksRequest) chunksBusy.value = false }
}
async function openJobs(doc) {
  jobsDoc.value = doc
  jobs.value = []
  try { jobs.value = await api(`/api/v1/knowledge/documents/${doc.id}/jobs`) }
  catch (error) { notify(error.message, 'error') }
}

function toggleAll() {
  const ids = filteredDocuments.value.map(doc => doc.id)
  selectedIds.value = allSelected.value ? selectedIds.value.filter(id => !ids.includes(id)) : [...new Set([...selectedIds.value, ...ids])]
}
async function batchAction(action) {
  const targets = documents.value.filter(doc => selectedIds.value.includes(doc.id))
  if (!targets.length) return
  const labels = { prepare: '解析并切片', index: '生成向量', delete: '删除' }
  askConfirm(`批量${labels[action]}？`, `将处理已选择的 ${targets.length} 个文档。`, async () => {
    let completed = 0
    for (const doc of targets) {
      try {
        if (action === 'delete') await api(`/api/v1/knowledge/documents/${doc.id}`, { method: 'DELETE' })
        else await api(`/api/v1/knowledge/documents/${doc.id}/${action}`, { method: 'POST' })
        completed += 1
      } catch (error) { notify(`${doc.filename}：${error.message}`, 'error') }
    }
    notify(`已提交 ${completed}/${targets.length} 个文档`)
    selectedIds.value = []
    await loadKnowledge(true)
  }, action === 'delete')
}

function statusLabel(status) {
  return ({ uploaded: '待解析', processing: '解析切片中', parsed: '待向量化', indexing: '向量化中', indexed: '可检索', failed: '处理失败', interrupted: '任务中断' })[status] || status
}
function stageLabel(stage) {
  return ({ uploaded: '等待处理', parse_queued: '等待解析队列', parsing: '读取和解析内容', chunking: '生成逻辑切片', parsed: '切片已保存', index_queued: '等待向量化队列', embedding: '生成语义向量', milvus_insert: '写入向量库', indexed: '处理完成', parse_failed: '解析失败', index_failed: '向量化失败' })[stage] || stage || '等待处理'
}
function categoryLabel(value) { return categories.find(item => item[0] === value)?.[1] || value }
function fileKind(doc) { const name = doc.filename?.toLowerCase() || ''; return name.endsWith('.pdf') ? 'PDF' : /\.(docx?)$/.test(name) ? 'DOC' : /\.(xlsx?|xlsm)$/.test(name) ? 'XLS' : 'TXT' }
function formatBytes(value) { if (!value) return '0 KB'; return value > 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(value / 1024)} KB` }
function formatTime(value) { return value ? new Date(value).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—' }
function previewable(doc) { return fileKind(doc) === 'PDF' || fileKind(doc) === 'TXT' }

onMounted(() => {
  loadKnowledge()
  loadCollections()
  pollTimer = window.setInterval(() => { if (processingCount.value && !document.hidden) loadKnowledge(true) }, 4000)
})
onUnmounted(() => window.clearInterval(pollTimer))
</script>

<template>
  <section class="kb-workspace">
    <header class="kb-hero">
      <div>
        <p>KNOWLEDGE LIBRARY</p>
        <h2>你的医学知识库</h2>
        <span>整理资料、查看切片，让每一份知识成为回答的依据。</span>
      </div>
      <div class="kb-hero-actions">
        <button class="secondary-button" @click="loadKnowledge()"><UiIcon name="refresh" :size="15" />刷新</button>
        <button class="primary-button" :disabled="uploadBusy" @click="uploadInput?.click()"><UiIcon name="upload" :size="16" />{{ uploadBusy ? '正在上传…' : '上传资料' }}</button>
        <input ref="uploadInput" hidden type="file" multiple accept=".pdf,.docx,.xlsm,.xlsx,.txt,.md" @change="uploadDocuments">
      </div>
    </header>

    <div class="kb-summary">
      <div><strong>{{ stats.total || 0 }}</strong><span>全部文档</span></div>
      <div class="summary-ready"><strong>{{ stats.indexed || 0 }}</strong><span>可参与检索</span></div>
      <div><strong>{{ processingCount }}</strong><span>正在处理</span></div>
      <div class="summary-error"><strong>{{ (stats.failed || 0) + (stats.interrupted || 0) }}</strong><span>需要处理</span></div>

    </div>

    <div class="collection-bar">
      <button :class="{ active: collectionFilter === 'all' }" @click="collectionFilter = 'all'">全部资料</button>
      <button v-for="collection in collections" :key="collection.id" :class="{ active: collectionFilter === collection.id }" @click="collectionFilter = collection.id">
        {{ collection.name }} <span>{{ collection.document_count }}</span>
      </button>
      <form v-if="showCollectionForm" class="collection-new" @submit.prevent="createCollection">
        <input v-model="newCollectionName" maxlength="80" placeholder="集合名称" autofocus>
        <button type="submit" :disabled="collectionBusy || !newCollectionName.trim()">创建</button>
        <button type="button" @click="showCollectionForm = false; newCollectionName = ''">取消</button>
      </form>
      <button v-else class="collection-add" @click="showCollectionForm = true">+ 新建集合</button>
      <template v-if="currentCollection()">
        <button class="collection-manage" @click="renameCollection(currentCollection())">重命名</button>
        <button class="collection-manage danger-text" @click="removeCollection(currentCollection())">删除集合</button>
      </template>
    </div>

    <div v-if="loadError" class="load-error" role="alert"><span>资料加载失败：{{ loadError }}</span><button @click="loadKnowledge()">重试</button></div>
    <div class="kb-controls">
      <label class="search-field"><span>搜索</span><input v-model="search" placeholder="搜索文件名、机构或标签…"></label>
      <label><span>分类</span><select v-model="categoryFilter" @change="loadKnowledge()"><option value="all">全部分类</option><option v-for="item in categories" :key="item[0]" :value="item[0]">{{ item[1] }}</option></select></label>
      <label><span>状态</span><select v-model="statusFilter" @change="loadKnowledge()"><option value="all">全部状态</option><option value="uploaded">待解析</option><option value="processing">解析中</option><option value="indexing">向量化中</option><option value="parsed">待向量化</option><option value="indexed">可检索</option><option value="failed">失败</option><option value="interrupted">中断</option></select></label>
      <details class="upload-settings"><summary>上传默认设置</summary><div><label>资料分类<select v-model="uploadSettings.category"><option v-for="item in categories" :key="item[0]" :value="item[0]">{{ item[1] }}</option></select></label><label>归属集合<select v-model="uploadSettings.collection_id"><option value="">不归属</option><option v-for="collection in collections" :key="collection.id" :value="collection.id">{{ collection.name }}</option></select></label><label>来源类型<select v-model="uploadSettings.source_type"><option value="internal">内部资料</option><option value="external">外部资料</option></select></label><label>权威等级<select v-model="uploadSettings.authority_level"><option value="high">高</option><option value="medium">中</option><option value="unknown">未评估</option></select></label></div></details>
    </div>

    <div v-if="selectedIds.length" class="batch-bar">
      <span>已选择 <b>{{ selectedIds.length }}</b> 项</span>
      <button @click="batchAction('prepare')">解析并切片</button>
      <button @click="batchAction('index')">生成向量</button>
      <button class="danger-text" @click="batchAction('delete')">删除</button>
      <button @click="selectedIds = []">取消选择</button>
    </div>

    <div class="records-panel"><div class="records-heading"><div><UiIcon name="file" :size="16" /><b>全部资料</b><span class="subtle-badge">{{ filteredDocuments.length }}</span></div><span>上传 · 解析切片 · 向量化 · 检索</span></div>
    <div class="kb-table-head"><label><input type="checkbox" :checked="allSelected" :aria-label="`选择全部 ${filteredDocuments.length} 份匹配文档`" @change="toggleAll"><span>文档</span></label><span>处理状态</span><span>生命周期</span><span>操作</span></div>
    <div v-if="loading" class="kb-loading"><i v-for="item in 4" :key="item"></i></div>
    <div v-else-if="!filteredDocuments.length" class="kb-empty"><UiIcon name="library" :size="34" /><h3>这里还没有匹配的资料</h3><p>上传 PDF、Word、Excel、Markdown 或文本文件，建立第一条证据链。</p><button class="primary-button" @click="uploadInput?.click()">选择文件</button></div>
    <div v-else class="kb-document-list">
      <article v-for="doc in pagedDocuments" :key="doc.id" class="kb-document" :class="{ selected: selectedIds.includes(doc.id) }">
        <div class="document-identity"><input v-model="selectedIds" type="checkbox" :value="doc.id" :aria-label="`选择 ${doc.filename}`"><span class="file-badge" :data-kind="fileKind(doc)">{{ fileKind(doc) }}</span><div><button class="document-name" :title="doc.filename" @click="previewDoc = doc">{{ doc.filename }}</button><p>{{ categoryLabel(doc.category) }} · {{ collectionName(doc.corpus_id) ? `集合：${collectionName(doc.corpus_id)}` : (doc.publisher || '内部资料') }} · {{ formatBytes(doc.size_bytes) }} · v{{ doc.version || 1 }}</p><div class="document-tags"><span v-for="tag in doc.tags" :key="tag">{{ tag }}</span></div></div></div>
        <div class="document-status"><span class="status-dot" :class="doc.status"></span><div><b>{{ statusLabel(doc.status) }}</b><small>{{ stageLabel(doc.current_stage) }}</small><em v-if="doc.error_message">{{ doc.error_message }}</em></div></div>
        <div class="document-progress"><div><i :style="{ width: `${Math.min(100, doc.progress || 0)}%` }"></i></div><span>{{ doc.progress || 0 }}%</span><small :class="{ 'count-warning': doc.total_chunks && doc.indexed_chunks > doc.total_chunks }">{{ doc.total_chunks ? (doc.indexed_chunks > doc.total_chunks ? '历史向量数不一致，请重新生成' : `${doc.indexed_chunks || 0}/${doc.total_chunks} 个切片已入库`) : formatTime(doc.updated_at) }}</small></div>
        <div class="document-actions"><button @click="previewDoc = doc">原文</button><button v-if="doc.total_chunks" @click="chunkQuery = ''; openChunks(doc)">切片</button><button v-if="doc.status === 'uploaded'" class="action-main" :disabled="actionIds.includes(doc.id)" @click="prepare(doc)">解析并切片</button><button v-else-if="doc.status === 'parsed'" class="action-main" :disabled="actionIds.includes(doc.id)" @click="indexDoc(doc)">生成向量</button><button v-else-if="doc.status === 'failed' || doc.status === 'interrupted'" class="action-main" :disabled="actionIds.includes(doc.id)" @click="retry(doc)">重试</button><details class="row-menu"><summary aria-label="更多文档操作">···</summary><div><button @click="openEditor(doc)">编辑信息</button><button @click="analyzeDocument(doc)">文档分析</button><button @click="openJobs(doc)">任务记录</button><button v-if="doc.total_chunks" @click="reparse(doc)">重新解析</button><button v-if="doc.status === 'indexed'" @click="indexDoc(doc, true)">重新生成向量</button><a :href="`/api/v1/knowledge/documents/${doc.id}/file`" download>下载原文件</a><button class="danger-text" @click="deleteDocument(doc)">删除文档</button></div></details></div>
      </article>
    </div>

    <footer class="records-footer"><span>共 {{ filteredDocuments.length }} 份资料</span><div><button :disabled="page <= 1" @click="page--">上一页</button><span>{{ page }} / {{ pageCount }}</span><button :disabled="page >= pageCount" @click="page++">下一页</button></div></footer></div>

    <div v-if="previewDoc" v-dialog="() => previewDoc = null" class="product-modal" @click.self="previewDoc = null"><section class="preview-dialog" role="dialog" aria-modal="true" aria-label="原文件预览"><header><div><h3>{{ previewDoc.filename }}</h3><p>{{ categoryLabel(previewDoc.category) }} · 原文件预览</p></div><div><a :href="`/api/v1/knowledge/documents/${previewDoc.id}/file`" download>下载</a><button @click="previewDoc = null">关闭</button></div></header><iframe title="原文件预览" v-if="previewable(previewDoc)" :src="`/api/v1/knowledge/documents/${previewDoc.id}/preview`"></iframe><div v-else class="office-fallback"><b>{{ fileKind(previewDoc) }}</b><h4>浏览器无法直接预览此格式</h4><p>可以下载原文件，或查看解析后的结构化切片。</p><button v-if="previewDoc.total_chunks" class="primary-button" @click="chunksDoc = previewDoc; previewDoc = null; openChunks(chunksDoc)">查看切片</button></div></section></div>

    <div v-if="editDoc" v-dialog="() => editDoc = null" class="product-modal" @click.self="editDoc = null"><section class="form-dialog" role="dialog" aria-modal="true" aria-label="编辑文档信息"><header><div><h3>文档与来源信息</h3><p>{{ editDoc.filename }}</p></div><button @click="editDoc = null">关闭</button></header><div class="form-grid"><label>资料分类<select v-model="editForm.category"><option v-for="item in categories" :key="item[0]" :value="item[0]">{{ item[1] }}</option></select></label><label>归属集合<select v-model="editForm.corpus_id"><option value="">不归属集合</option><option v-for="collection in collections" :key="collection.id" :value="collection.id">{{ collection.name }}</option></select></label><label>来源类型<select v-model="editForm.source_type"><option value="internal">内部资料</option><option value="external">外部资料</option><option value="public_external">公开权威来源</option></select></label><label>权威等级<select v-model="editForm.authority_level"><option value="high">高</option><option value="medium">中</option><option value="low">低</option><option value="unknown">未评估</option></select></label><label class="full-field">标签<input v-model="editForm.tags" placeholder="使用逗号分隔，例如：高血压，2024指南"></label><div v-if="editDoc.publisher || editDoc.source_url" class="provenance-card full-field"><div><span>出版机构</span><b>{{ editDoc.publisher || '—' }}</b></div><div><span>发布日期 / 语种</span><b>{{ editDoc.published_at || '—' }} · {{ editDoc.language || '—' }}</b></div><div><span>外部 ID</span><b>{{ editDoc.external_id || '—' }}</b></div><div><span>语料集</span><b>{{ editDoc.corpus_id || '—' }}</b></div><div class="provenance-license"><span>许可</span><b>{{ editDoc.license || '未声明' }}</b></div><a v-if="editDoc.source_url" :href="editDoc.source_url" target="_blank" rel="noopener noreferrer">打开官方原始来源 ↗</a></div></div><footer><button @click="editDoc = null">取消</button><button class="primary-button" @click="saveMetadata">保存更改</button></footer></section></div>

    <div v-if="chunksDoc" v-dialog="() => chunksDoc = null" class="product-modal" @click.self="chunksDoc = null"><section class="chunks-dialog" role="dialog" aria-modal="true" aria-label="切片预览"><header><div><h3>切片预览</h3><p>{{ chunksDoc.filename }} · 共 {{ chunkTotal }} 个切片</p></div><button @click="chunksDoc = null">关闭</button></header><form class="chunk-search" @submit.prevent="openChunks(chunksDoc, 1)"><input v-model="chunkQuery" placeholder="搜索切片正文或标题路径"><button>搜索</button></form><div class="chunk-results"><div v-if="chunksBusy" class="mini-empty" role="status">正在读取切片…</div><div v-else-if="chunksError" class="load-error" role="alert">{{ chunksError }}<button @click="openChunks(chunksDoc, chunkPage)">重试</button></div><article v-for="chunk in chunks" :key="chunk.id" tabindex="0" @keydown.enter.self="expandedChunk = chunk" @click="expandedChunk = chunk"><div><b>#{{ String(chunk.chunk_index + 1).padStart(3, '0') }}</b><span>{{ chunk.metadata?.heading_path || chunk.metadata?.path || '正文' }}</span><small>{{ chunk.content.length }} 字</small></div><p>{{ chunk.content }}</p><button>展开全文</button></article><div v-if="!chunksBusy && !chunksError && !chunks.length" class="mini-empty">没有匹配的切片</div></div><footer class="pagination"><button :disabled="chunkPage <= 1" @click="openChunks(chunksDoc, chunkPage - 1)">上一页</button><span>{{ chunkPage }} / {{ chunkPages }}</span><button :disabled="chunkPage >= chunkPages" @click="openChunks(chunksDoc, chunkPage + 1)">下一页</button></footer></section></div>

    <div v-if="expandedChunk" v-dialog="() => expandedChunk = null" class="product-modal nested" @click.self="expandedChunk = null"><section class="chunk-detail" role="dialog" aria-modal="true" aria-label="切片详情"><header><div><h3>切片 #{{ expandedChunk.chunk_index + 1 }}</h3><p>{{ expandedChunk.metadata?.heading_path || expandedChunk.metadata?.path || '正文' }}</p></div><button @click="expandedChunk = null">关闭</button></header><pre>{{ expandedChunk.content }}</pre></section></div>

    <div v-if="jobsDoc" v-dialog="() => jobsDoc = null" class="product-modal" @click.self="jobsDoc = null"><section class="jobs-dialog" role="dialog" aria-modal="true" aria-label="任务记录"><header><div><h3>任务记录</h3><p>{{ jobsDoc.filename }}</p></div><button @click="jobsDoc = null">关闭</button></header><div v-if="jobs.length" class="job-list"><article v-for="job in jobs" :key="job.id"><span class="status-dot" :class="job.status"></span><div><b>{{ job.operation }} · {{ stageLabel(job.stage) }}</b><p>{{ job.error_message || `进度 ${job.progress}%` }}</p></div><time>{{ formatTime(job.created_at) }}</time></article></div><div v-else class="mini-empty">暂无任务记录</div></section></div>

    <div v-if="confirmState.open" v-dialog="() => { if (!confirmState.busy) confirmState.open = false }" class="product-modal nested" @click.self="confirmState.open = false"><section class="confirm-dialog" role="dialog" aria-modal="true" aria-label="确认操作"><h3>{{ confirmState.title }}</h3><p>{{ confirmState.message }}</p><footer><button @click="confirmState.open = false">取消</button><button :class="confirmState.danger ? 'danger-button' : 'primary-button'" :disabled="confirmState.busy" @click="confirmAction">{{ confirmState.busy ? '处理中' : '确认' }}</button></footer></section></div>
  </section>
</template>

<style src="../knowledge.css"></style>
