<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import UiIcon from '../components/ui/UiIcon.vue'
import { api } from '../api/client'

interface ModelSettings {
  enabled: boolean
  provider: string
  base_url: string
  model_name: string
  strong_model: string
  fast_model: string
  has_api_key: boolean
  key_source: 'user' | 'global' | 'none'
  temperature: number
  max_tokens: number
  updated_at: string | null
}

const providers = [
  { id: 'openai', label: 'OpenAI', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
  { id: 'deepseek', label: 'DeepSeek', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
  { id: 'qwen', label: '通义千问', baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
  { id: 'doubao', label: '豆包', baseUrl: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-seed-1-6-250615' },
  { id: 'custom', label: '自定义', baseUrl: '', model: '' },
]
const defaults: ModelSettings = {
  enabled: false, provider: 'custom', base_url: '', model_name: '', strong_model: '', fast_model: '',
  has_api_key: false, key_source: 'none', temperature: 0.7, max_tokens: 8192, updated_at: null,
}
const form = reactive<ModelSettings>({ ...defaults })
const saved = ref<ModelSettings>({ ...defaults })
const apiKey = ref('')
const loading = ref(true)
const saving = ref(false)
const testing = ref(false)
const error = ref('')
const notice = ref('')
const testResult = ref<{ latency_ms: number } | null>(null)

const dirty = computed(() => JSON.stringify({ ...form, updated_at: null }) !== JSON.stringify({ ...saved.value, updated_at: null }) || Boolean(apiKey.value))
const keyHint = computed(() => {
  if (apiKey.value) return '将使用新输入的 Key 替换已保存的 Key'
  if (form.key_source === 'user') return '已保存用户 Key，留空则保持不变'
  if (form.key_source === 'global') return '未填写时沿用服务全局 Key'
  return '请填写该模型服务的 API Key'
})

function applyPreset(): void {
  const preset = providers.find(item => item.id === form.provider)
  if (!preset) return
  form.base_url = preset.baseUrl
  form.model_name = preset.model
  form.strong_model = ''
  form.fast_model = ''
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const settings = await api<ModelSettings>('/api/v1/model-settings')
    Object.assign(form, settings)
    Object.assign(saved.value, settings)
  } catch (reason) {
    error.value = (reason as Error).message
  } finally {
    loading.value = false
  }
}

function validate(): boolean {
  if (form.enabled && !form.model_name.trim()) {
    error.value = '启用自定义模型前请填写默认模型'
    return false
  }
  if (form.enabled && !form.base_url.trim()) {
    error.value = '启用自定义模型前请填写接口地址'
    return false
  }
  return true
}

async function save(): Promise<void> {
  if (!validate()) return
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    const settings = await api<ModelSettings>('/api/v1/model-settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...form, api_key: apiKey.value }),
    })
    Object.assign(form, settings)
    Object.assign(saved.value, settings)
    apiKey.value = ''
    notice.value = '模型配置已保存，新任务将立即使用该配置'
  } catch (reason) {
    error.value = (reason as Error).message
  } finally {
    saving.value = false
  }
}

async function testConnection(): Promise<void> {
  if (!validate()) return
  testing.value = true
  error.value = ''
  notice.value = ''
  testResult.value = null
  try {
    testResult.value = await api<{ status: string; latency_ms: number }>('/api/v1/model-settings/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...form, api_key: apiKey.value }),
    })
    notice.value = '连接成功，模型可以正常响应'
  } catch (reason) {
    error.value = (reason as Error).message
  } finally {
    testing.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="page-content model-settings-page">
    <div class="page-heading">
      <div><div class="welcome-label">MODEL SETTINGS</div><h1>模型配置</h1><p>为当前账号配置 OpenAI 兼容模型，未启用时使用服务全局配置。</p></div>
      <span class="config-status" :class="{ active: form.enabled }"><i></i>{{ form.enabled ? '自定义模型已启用' : '使用全局模型' }}</span>
    </div>

    <div v-if="loading" class="settings-loading"><i class="ui-spinner"></i>正在读取模型配置…</div>
    <template v-else>
      <div class="settings-layout">
        <form class="settings-card" @submit.prevent="save">
          <div class="settings-section-heading"><div><h2>模型服务</h2><p>支持 OpenAI 及兼容接口，配置仅对当前账号生效。</p></div><UiIcon name="bot" :size="24" /></div>
          <label class="switch-row"><span><b>启用自定义模型</b><small>启用后，咨询与任务运行时会优先使用下面的配置。</small></span><input v-model="form.enabled" type="checkbox" role="switch" aria-label="启用自定义模型"></label>

          <div class="settings-fields">
            <label>模型提供商
              <select v-model="form.provider" :disabled="!form.enabled" @change="applyPreset">
                <option v-for="provider in providers" :key="provider.id" :value="provider.id">{{ provider.label }}</option>
              </select>
            </label>
            <label>接口地址
              <input v-model="form.base_url" :disabled="!form.enabled" type="url" maxlength="500" placeholder="https://api.example.com/v1" autocomplete="off">
              <small>填写 OpenAI 兼容 API 的基础地址，通常以 /v1 结尾。</small>
            </label>
            <label class="full-field">API Key
              <input v-model="apiKey" :disabled="!form.enabled" type="password" maxlength="4096" :placeholder="form.has_api_key ? '已保存，留空保持不变' : 'sk-…'" autocomplete="new-password">
              <small>{{ keyHint }}</small>
            </label>
            <label>默认模型
              <input v-model="form.model_name" :disabled="!form.enabled" maxlength="160" placeholder="例如 gpt-4o-mini">
            </label>
            <label>强模型（可选）
              <input v-model="form.strong_model" :disabled="!form.enabled" maxlength="160" placeholder="留空则使用默认模型">
            </label>
            <label>快速模型（可选）
              <input v-model="form.fast_model" :disabled="!form.enabled" maxlength="160" placeholder="留空则使用默认模型">
            </label>
            <label>温度
              <input v-model.number="form.temperature" :disabled="!form.enabled" type="number" min="0" max="2" step="0.1">
            </label>
            <label>最大输出 Token
              <input v-model.number="form.max_tokens" :disabled="!form.enabled" type="number" min="256" max="131072" step="1">
            </label>
          </div>

          <div v-if="error" class="settings-message error" role="alert"><UiIcon name="activity" :size="16" />{{ error }}</div>
          <div v-else-if="notice" class="settings-message success" role="status"><UiIcon name="checkCircle" :size="16" />{{ notice }}<span v-if="testResult">（{{ testResult.latency_ms }} ms）</span></div>
          <div class="settings-actions">
            <span>{{ dirty ? '有未保存的修改' : saved.updated_at ? '配置已保存' : '尚未保存自定义配置' }}</span>
            <div><button type="button" class="secondary-button" :disabled="testing || !form.enabled" @click="testConnection"><UiIcon name="activity" :size="15" />{{ testing ? '正在测试…' : '测试连接' }}</button><button class="primary-button" :disabled="saving || !dirty"><UiIcon name="check" :size="15" />{{ saving ? '正在保存…' : '保存配置' }}</button></div>
          </div>
        </form>

        <aside class="settings-aside">
          <div class="aside-card"><UiIcon name="shield" :size="21" /><h3>密钥安全</h3><p>API Key 加密存储在服务端，页面仅显示保存状态，不会回显明文。</p></div>
          <div class="aside-card"><UiIcon name="sliders" :size="21" /><h3>模型分层</h3><p>深度研究使用强模型完成规划与证据合成，使用快速模型执行文献检索。两者留空时均使用默认模型。</p></div>
          <div class="aside-card"><UiIcon name="globe" :size="21" /><h3>接口限制</h3><p>默认仅允许公网 HTTP/HTTPS 接口。如需连接内网或本地模型，请由服务管理员开放相应配置。</p></div>
        </aside>
      </div>
    </template>
  </section>
</template>

<style scoped>
.model-settings-page { padding: 34px; color: var(--ink); }
.config-status { display: inline-flex; align-items: center; gap: 7px; padding: 7px 10px; border: 1px solid var(--line); border-radius: 7px; color: var(--ink-2); background: var(--surface); font-size: 11px; white-space: nowrap; }
.config-status i { width: 6px; height: 6px; border-radius: 50%; background: var(--ink-3); }
.config-status.active { color: var(--green); border-color: color-mix(in srgb, var(--green) 30%, var(--line)); }
.config-status.active i { background: var(--green); }
.settings-loading { display: flex; align-items: center; gap: 10px; padding: 50px; color: var(--ink-2); font-size: 12px; }
.settings-layout { display: grid; grid-template-columns: minmax(0, 1fr) 270px; gap: 20px; align-items: start; }
.settings-card, .aside-card { background: var(--surface); border: 1px solid var(--line); border-radius: 12px; box-shadow: var(--shadow); }
.settings-card { min-width: 0; padding: 25px; }
.settings-section-heading { display: flex; justify-content: space-between; gap: 20px; padding-bottom: 20px; border-bottom: 1px solid var(--line); }
.settings-section-heading h2 { font-size: 17px; font-weight: 550; }
.settings-section-heading p { margin-top: 6px; color: var(--ink-3); font-size: 11px; line-height: 1.7; }
.settings-section-heading > .ui-icon { color: var(--ink-3); }
.switch-row { display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 21px 0; border-bottom: 1px solid var(--line); }
.switch-row span { display: flex; flex-direction: column; gap: 5px; }
.switch-row b { font-size: 12px; font-weight: 550; }
.switch-row small { color: var(--ink-3); font-size: 10px; line-height: 1.6; }
.switch-row input { width: 34px; height: 19px; flex-shrink: 0; }
.settings-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 19px 16px; padding: 23px 0; }
.settings-fields label { display: flex; flex-direction: column; gap: 8px; min-width: 0; color: var(--ink-2); font-size: 11px; }
.settings-fields input, .settings-fields select { width: 100%; height: 39px; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: 7px; outline: none; background: var(--surface); color: var(--ink); font-size: 12px; }
.settings-fields input:focus, .settings-fields select:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-tint); }
.settings-fields input:disabled, .settings-fields select:disabled { background: var(--inset); color: var(--ink-3); cursor: not-allowed; }
.settings-fields small { color: var(--ink-3); font-size: 10px; line-height: 1.6; }
.full-field { grid-column: 1 / -1; }
.settings-message { display: flex; align-items: center; gap: 8px; margin-bottom: 17px; padding: 11px 12px; border: 1px solid var(--line); border-radius: 8px; font-size: 11px; line-height: 1.6; }
.settings-message.error { color: var(--red); border-color: color-mix(in srgb, var(--red) 25%, var(--line)); background: color-mix(in srgb, var(--red) 5%, var(--surface)); }
.settings-message.success { color: var(--green); border-color: color-mix(in srgb, var(--green) 25%, var(--line)); background: var(--green-tint); }
.settings-message span { color: var(--ink-3); }
.settings-actions { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding-top: 19px; border-top: 1px solid var(--line); }
.settings-actions > span { color: var(--ink-3); font-size: 10px; }
.settings-actions > div { display: flex; gap: 9px; }
.settings-aside { display: flex; flex-direction: column; gap: 13px; }
.aside-card { padding: 19px; }
.aside-card > .ui-icon { color: var(--ink-3); }
.aside-card h3 { margin: 12px 0 7px; font-size: 12px; font-weight: 550; }
.aside-card p { color: var(--ink-2); font-size: 11px; line-height: 1.8; }
@media (max-width: 1100px) { .settings-layout { grid-template-columns: 1fr; }.settings-aside { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 760px) {
  .model-settings-page { padding: 24px 16px; }
  .page-heading { align-items: flex-start; flex-direction: column; }
  .settings-card { padding: 19px; }
  .settings-fields { grid-template-columns: 1fr; }
  .settings-aside { grid-template-columns: 1fr; }
  .settings-actions { align-items: flex-start; flex-direction: column; }
  .settings-actions > div { width: 100%; }
  .settings-actions button { flex: 1; }
}
</style>
