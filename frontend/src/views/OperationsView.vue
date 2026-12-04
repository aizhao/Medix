<script setup>
import { onMounted, ref } from 'vue'
import UiIcon from '../components/ui/UiIcon.vue'
import { api } from '../api/client'

const health = ref('checking')
const readiness = ref(null)
const knowledgeStats = ref(null)
const checkedAt = ref('')

async function checkHealth() {
  try { await api('/api/v1/health'); health.value = 'ok' } catch { health.value = 'error' }
  const results = await Promise.allSettled([api('/api/v1/ready'), api('/api/v1/knowledge/stats')])
  readiness.value = results[0].status === 'fulfilled' ? results[0].value : null
  knowledgeStats.value = results[1].status === 'fulfilled' ? results[1].value : null
  checkedAt.value = new Date().toLocaleTimeString('zh-CN')
}

onMounted(checkHealth)
</script>

<template>
  <section class="page-content ops-page">
    <div class="page-heading"><div><div class="welcome-label">WORKSPACE HEALTH</div><h1>运行监控</h1><p>查看当前服务连接、知识库状态与持久化配置。</p></div><button class="secondary-button" @click="checkHealth"><UiIcon name="refresh" :size="16" />重新检查</button></div>
    <div class="ops-banner"><div><span class="health-pill" :class="health"><i></i>API 连接</span><h2>{{ health === 'ok' ? '服务可连接' : health === 'checking' ? '正在检查连接' : '无法连接服务' }}</h2><p>{{ readiness?.status === 'ok' ? '数据库、上传目录和模型密钥配置检查通过。' : '依赖检查尚未全部通过，请查看下方状态。' }}</p></div><UiIcon name="activity" :size="44" /></div>
    <div class="ops-grid"><div class="ops-card"><span>API 服务</span><strong>{{ health === 'ok' ? '在线' : '待检查' }}</strong><small>最后检查 {{ checkedAt || '—' }}</small></div><div class="ops-card"><span>知识库文档</span><strong>{{ knowledgeStats?.total ?? '—' }}</strong><small>{{ knowledgeStats?.indexed ?? '—' }} 份可检索</small></div><div class="ops-card"><span>待处理异常</span><strong>{{ knowledgeStats ? (knowledgeStats.failed || 0) + (knowledgeStats.interrupted || 0) : '—' }}</strong><small>失败和中断的任务</small></div><div class="ops-card"><span>持久化存储</span><strong>{{ readiness?.checks?.database === 'ok' ? '可访问' : '待检查' }}</strong><small>文档、切片与会话记录</small></div></div>
    <div class="roadmap-card"><h2>依赖检查</h2><div v-for="(value, key) in readiness?.checks || {}" :key="key" class="dependency-row"><UiIcon :name="value === 'ok' || value === 'configured' ? 'check' : 'activity'" :size="17" /><b>{{ ({ database: '数据库', uploads: '上传目录', llm_key: '模型密钥配置' })[key] || key }}</b><span>{{ ({ ok: '检查通过', configured: '已配置', missing: '未配置' })[value] || value }}</span></div><p v-if="!readiness" class="rail-empty">暂时无法获取依赖检查结果。</p><p class="ops-footnote">密钥已配置不代表模型调用成功；此页面不执行付费模型请求。</p></div>
  </section>
</template>
