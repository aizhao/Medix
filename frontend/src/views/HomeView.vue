<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import UiIcon from '../components/ui/UiIcon.vue'
import { useSessionStore } from '../stores/sessions'
import { classifyQuestion, decisionSummary } from '../lib/dispatch'

const router = useRouter()
const sessions = useSessionStore()

const question = ref('')
const override = ref<'auto' | 'quick' | 'research'>('auto')

const autoDecision = computed(() => classifyQuestion(question.value))
const effectiveMode = computed(() => (override.value === 'auto' ? autoDecision.value.mode : override.value))
const summary = computed(() => {
  if (override.value !== 'auto') return override.value === 'research' ? '手动选择：深度研究' : '手动选择：快速循证问答'
  return decisionSummary(autoDecision.value)
})
const canSubmit = computed(() => Boolean(question.value.trim()) && !sessions.busy)

const examples = [
  '请系统综述 SGLT2 抑制剂在心力衰竭患者中的疗效与安全性证据',
  '高血压患者如何进行生活方式管理？',
  '对比二甲双胍与 GLP-1 受体激动剂在 2 型糖尿病中的心血管获益',
]

function useExample(text: string): void { question.value = text }

function dispatch(): void {
  const text = question.value.trim()
  if (!text || sessions.busy) return
  if (effectiveMode.value === 'research') {
    router.push({ path: '/research/new', query: { q: text } })
    return
  }
  sessions.select(null)
  router.push({ path: '/chat', query: { q: text } })
}
</script>

<template>
  <section class="home-page">
    <div class="home-hero">
      <div class="welcome-label">MEDIX · EVIDENCE OS</div>
      <h1>从一个问题开始。</h1>
      <p>系统按问题复杂度自动分流：轻量问题进入循证问答，复杂问题进入深度研究并产出可下载的交付物。</p>

      <form class="home-ask" @submit.prevent="dispatch">
        <textarea
          v-model="question"
          aria-label="医学问题"
          rows="4"
          maxlength="4000"
          placeholder="描述你的医学问题，例如：请系统综述 SGLT2 抑制剂在心力衰竭患者中的疗效与安全性证据"
        ></textarea>
        <div class="home-ask-foot">
          <span class="route-chip" :class="effectiveMode"><UiIcon :name="effectiveMode === 'research' ? 'layers' : 'chat'" :size="14" />{{ effectiveMode === 'research' ? '深度研究' : '快速问答' }}</span>
          <select v-model="override" aria-label="处理方式">
            <option value="auto">自动判断</option>
            <option value="quick">快速循证问答</option>
            <option value="research">深度研究</option>
          </select>
          <button class="primary-button" type="submit" :disabled="!canSubmit"><UiIcon name="right" :size="16" />开始</button>
        </div>
        <p class="route-note" :class="effectiveMode">{{ summary }}</p>
      </form>

      <div class="home-examples">
        <span>试试</span>
        <button v-for="example in examples" :key="example" @click="useExample(example)">{{ example }}</button>
      </div>
    </div>

    <div class="home-cards">
      <button class="home-card" @click="router.push('/research/new')">
        <UiIcon name="layers" :size="20" />
        <b>深度研究</b>
        <small>PICO 拆解、PubMed 与知识库并行检索、证据门禁与五件套交付</small>
        <span>发起研究 <UiIcon name="right" :size="13" /></span>
      </button>
      <button class="home-card" @click="router.push('/chat')">
        <UiIcon name="chat" :size="20" />
        <b>临床问答</b>
        <small>带引用与证据核验的单轮问答，适合明确的临床问题</small>
        <span>进入问答 <UiIcon name="right" :size="13" /></span>
      </button>
      <button class="home-card" @click="router.push('/tasks')">
        <UiIcon name="gantt" :size="20" />
        <b>任务中心</b>
        <small>查看运行中任务、事件时间线与已完成交付物</small>
        <span>查看任务 <UiIcon name="right" :size="13" /></span>
      </button>
    </div>
  </section>
</template>

<style scoped>
.home-page { max-width: 960px; margin: 0 auto; padding: 36px 0 60px; display: flex; flex-direction: column; gap: 28px; }
.home-hero { background: var(--surface); border: 1px solid var(--line); border-radius: 18px; padding: 44px 44px 30px; box-shadow: var(--shadow); }
.home-hero h1 { font-size: 34px; font-weight: 550; letter-spacing: -0.02em; margin: 12px 0 10px; color: var(--ink); }
.home-hero > p { margin: 0 0 26px; color: var(--ink-2); font-size: 13px; line-height: 1.8; }
.home-ask { border: 1px solid var(--line-strong); border-radius: 14px; background: var(--inset); padding: 14px; }
.home-ask textarea { width: 100%; border: 0; outline: none; resize: vertical; min-height: 96px; background: transparent; color: var(--ink); font-size: 14px; line-height: 1.7; }
.home-ask-foot { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.home-ask-foot select { border: 1px solid var(--line-strong); border-radius: 8px; padding: 8px 10px; background: var(--surface); color: var(--ink-2); font-size: 12px; }
.home-ask-foot .primary-button { margin-left: auto; }
.route-chip { display: inline-flex; align-items: center; gap: 6px; font-size: 11px; font-weight: 600; border-radius: 999px; padding: 4px 11px; }
.route-chip.quick { background: var(--accent-tint); color: var(--accent-ink); }
.route-chip.research { background: var(--green-tint); color: var(--green); }
.route-note { margin: 10px 2px 0; font-size: 11px; color: var(--ink-3); }
.route-note.research { color: var(--green); }
.home-examples { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 18px; }
.home-examples > span { font-size: 11px; color: var(--ink-3); }
.home-examples button { border: 1px solid var(--line); background: var(--surface); color: var(--ink-2); border-radius: 999px; padding: 6px 12px; font-size: 11px; }
.home-examples button:hover { border-color: var(--line-strong); background: var(--hover); color: var(--ink); }
.home-cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.home-card { text-align: left; display: flex; flex-direction: column; gap: 7px; padding: 20px; border: 1px solid var(--line); border-radius: 14px; background: var(--surface); color: var(--ink-2); box-shadow: var(--shadow); }
.home-card:hover { border-color: var(--line-strong); transform: translateY(-1px); }
.home-card b { color: var(--ink); font-size: 15px; font-weight: 600; }
.home-card small { color: var(--ink-3); font-size: 11px; line-height: 1.7; min-height: 38px; }
.home-card span { display: inline-flex; align-items: center; gap: 4px; color: var(--accent-ink); font-size: 11px; margin-top: 4px; }
.home-card > .ui-icon { color: var(--ink-2); }
@media (max-width: 900px) { .home-cards { grid-template-columns: 1fr; } .home-hero { padding: 28px 22px 22px; } .home-hero h1 { font-size: 26px; } .home-page { padding: 18px 0 40px; } }
</style>
