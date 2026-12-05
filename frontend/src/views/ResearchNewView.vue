<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import UiIcon from '../components/ui/UiIcon.vue'
import { api } from '../api/client'

interface Task { id: string; title: string; status: string }
interface Collection { id: string; name: string; document_count: number }

const route = useRoute()
const router = useRouter()

const question = ref('')
const title = ref('')
const collectionId = ref('')
const collections = ref<Collection[]>([])
const submitting = ref(false)
const error = ref('')

const canSubmit = computed(() => Boolean(question.value.trim()) && !submitting.value)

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
    router.push(`/research/${task.id}`)
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    submitting.value = false
  }
}

onMounted(() => {
  const preset = String(route.query.q || '').trim()
  if (preset) question.value = preset
  loadCollections()
})
</script>

<template>
  <section class="research-page">
    <header class="page-heading">
      <div>
        <div class="welcome-label">DEEP RESEARCH</div>
        <h1>发起深度研究</h1>
        <p>系统会拆解 PICO、并行检索 PubMed 与私有知识库，由检索子 Agent 自主迭代，最后评估证据支持并生成交付物。</p>
      </div>
      <button class="secondary-button" @click="router.push('/')"><UiIcon name="chevron" :size="15" class="flip" />返回首页</button>
    </header>

    <div class="research-grid">
      <form class="research-form" @submit.prevent="submit">
        <label class="field">
          <span>研究问题 <b>必填</b></span>
          <textarea v-model="question" rows="6" maxlength="8000" placeholder="例如：请系统综述 SGLT2 抑制剂在射血分数降低的心力衰竭患者中的疗效与安全性证据"></textarea>
        </label>
        <label class="field">
          <span>任务标题 <small>可选，默认取问题前 60 字</small></span>
          <input v-model="title" maxlength="60" placeholder="给这次研究起一个简短标题">
        </label>
        <label class="field">
          <span>检索集合 <small>可选，仅检索该集合内的私有资料</small></span>
          <select v-model="collectionId">
            <option value="">全部可用资料（本人 + 共享）</option>
            <option v-for="collection in collections" :key="collection.id" :value="collection.id">
              {{ collection.name }}（{{ collection.document_count }} 份）
            </option>
          </select>
        </label>
        <p v-if="error" class="research-error" role="alert">{{ error }}</p>
        <div class="research-actions">
          <span class="hint">提交后自动进入深度研究工作台，可实时查看进度与下载交付物。</span>
          <button class="primary-button" type="submit" :disabled="!canSubmit">{{ submitting ? '正在提交…' : '发起研究' }}<UiIcon name="right" :size="16" /></button>
        </div>
      </form>

      <aside class="research-brief">
        <h2>研究流程</h2>
        <ol>
          <li><b>PICO 拆解</b><span>明确人群、干预、对照与结局。</span></li>
          <li><b>并行检索</b><span>PubMed 元数据与摘要 + 私有知识库切片。</span></li>
          <li><b>自主迭代</b><span>检索子 Agent 在预算内补全证据缺口。</span></li>
          <li><b>证据评估</b><span>保留完整生成内容，标注引用覆盖与待核验项。</span></li>
          <li><b>交付物</b><span>报告、证据表、BibTeX、参考来源与轨迹。</span></li>
        </ol>
        <p class="research-note">仅检索公开元数据与摘要，不下载全文；所有结论保留可追溯引用。</p>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.research-page { padding: 30px 34px 60px; display: flex; flex-direction: column; gap: 22px; }
.research-grid { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 18px; align-items: start; }
.research-form, .research-brief { background: var(--surface); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--shadow); padding: 24px; }
.field { display: flex; flex-direction: column; gap: 8px; margin-bottom: 18px; }
.field > span { font-size: 12px; font-weight: 600; color: var(--ink); }
.field > span b { color: var(--red); font-size: 10px; margin-left: 6px; }
.field > span small { color: var(--ink-3); font-weight: 400; margin-left: 8px; font-size: 11px; }
.field textarea, .field input, .field select { border: 1px solid var(--line-strong); border-radius: 10px; padding: 12px 14px; background: var(--inset); color: var(--ink); font-size: 13px; line-height: 1.7; outline: none; }
.field textarea:focus, .field input:focus, .field select:focus { border-color: var(--accent); background: var(--surface); }
.research-error { background: var(--red); color: #fff; border-radius: 9px; padding: 10px 13px; font-size: 12px; margin: 0 0 14px; }
.research-actions { display: flex; align-items: center; gap: 14px; }
.research-actions .hint { flex: 1; color: var(--ink-3); font-size: 11px; line-height: 1.7; }
.research-brief h2 { font-size: 14px; margin: 0 0 14px; color: var(--ink); }
.research-brief ol { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 14px; counter-reset: step; }
.research-brief li { position: relative; padding-left: 30px; counter-increment: step; }
.research-brief li::before { content: counter(step); position: absolute; left: 0; top: 1px; width: 20px; height: 20px; border-radius: 50%; background: var(--green-tint); color: var(--green); font-size: 10px; font-weight: 700; display: grid; place-items: center; }
.research-brief li b { display: block; font-size: 12px; color: var(--ink); margin-bottom: 3px; }
.research-brief li span { font-size: 11px; color: var(--ink-3); line-height: 1.6; }
.research-note { border-top: 1px solid var(--line); margin: 18px 0 0; padding-top: 14px; font-size: 11px; color: var(--ink-3); line-height: 1.7; }
.flip { transform: rotate(180deg); }
@media (max-width: 1000px) { .research-grid { grid-template-columns: 1fr; } .research-page { padding: 20px 16px 40px; } .research-actions { flex-direction: column; align-items: stretch; } }
</style>
