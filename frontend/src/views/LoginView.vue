<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

type Mode = 'login' | 'register'
const mode = ref<Mode>('login')
const username = ref('')
const password = ref('')

const isRegister = computed(() => mode.value === 'register')
const submitLabel = computed(() => (isRegister.value ? '创建账号' : '登录'))
const canSubmit = computed(() => username.value.trim().length >= 3 && password.value.length >= 8 && !auth.loading)

function switchMode(next: Mode): void {
  if (auth.loading) return
  mode.value = next
  auth.error = ''
}

async function submit(): Promise<void> {
  if (!canSubmit.value) return
  try {
    if (isRegister.value) await auth.register(username.value.trim(), password.value)
    else await auth.login(username.value.trim(), password.value)
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    await router.replace(redirect || '/')
  } catch {
    /* auth.error already carries the message */
  }
}
</script>

<template>
  <main class="auth-page">
    <section class="auth-card" aria-label="登录 MediX">
      <div class="auth-brand">
        <div class="auth-mark">＋</div>
        <div>
          <strong>MediX</strong>
          <span>医学证据工作台</span>
        </div>
      </div>

      <div class="auth-tabs" role="tablist">
        <button :class="{ active: mode === 'login' }" role="tab" :aria-selected="mode === 'login'" @click="switchMode('login')">登录</button>
        <button :class="{ active: mode === 'register' }" role="tab" :aria-selected="mode === 'register'" @click="switchMode('register')">注册</button>
      </div>

      <p class="auth-hint">{{ isRegister ? '创建一个账号以保存你的会话与证据。' : '登录后即可发起循证问答与研究工作流。' }}</p>

      <form class="auth-form" @submit.prevent="submit">
        <label>
          <span>用户名</span>
          <input v-model="username" autocomplete="username" name="username" placeholder="3–32 位用户名" maxlength="32" required />
        </label>
        <label>
          <span>密码</span>
          <input
            v-model="password"
            type="password"
            :autocomplete="isRegister ? 'new-password' : 'current-password'"
            name="password"
            placeholder="至少 8 位"
            minlength="8"
            maxlength="128"
            required
          />
        </label>

        <p v-if="auth.error" class="auth-error" role="alert">{{ auth.error }}</p>

        <button class="auth-submit" type="submit" :disabled="!canSubmit">
          {{ auth.loading ? '请稍候…' : submitLabel }}
        </button>
      </form>

      <p class="auth-foot">回答仅供参考，不能替代专业医生的诊断和治疗。</p>
    </section>
  </main>
</template>

<style scoped>
.auth-page {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px;
  background: radial-gradient(1200px 600px at 15% 0%, #eaf6f0 0%, transparent 55%), #f4f6f5;
}
.auth-card {
  width: min(420px, 100%);
  background: #ffffff;
  border: 1px solid #e2e8e5;
  border-radius: 18px;
  padding: 32px 28px;
  box-shadow: 0 24px 60px rgba(16, 45, 42, 0.12);
}
.auth-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 24px;
}
.auth-brand strong {
  display: block;
  font-size: 20px;
  color: #102d2a;
  letter-spacing: 0.04em;
}
.auth-brand span {
  font-size: 12px;
  color: #6b7c78;
}
.auth-mark {
  width: 40px;
  height: 40px;
  border-radius: 12px;
  display: grid;
  place-items: center;
  background: #102d2a;
  color: #b8f0d9;
  font-size: 22px;
  font-weight: 700;
}
.auth-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  padding: 5px;
  background: #eef3f1;
  border-radius: 12px;
  margin-bottom: 14px;
}
.auth-tabs button {
  border: 0;
  background: transparent;
  padding: 9px 0;
  border-radius: 9px;
  font-size: 14px;
  font-weight: 600;
  color: #5a6b67;
  cursor: pointer;
}
.auth-tabs button.active {
  background: #ffffff;
  color: #102d2a;
  box-shadow: 0 1px 3px rgba(16, 45, 42, 0.12);
}
.auth-hint {
  font-size: 13px;
  color: #6b7c78;
  margin: 0 0 18px;
  line-height: 1.6;
}
.auth-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.auth-form label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  color: #37474a;
}
.auth-form input {
  border: 1px solid #d7e0dc;
  border-radius: 10px;
  padding: 11px 13px;
  font-size: 14px;
  color: #102d2a;
  outline: none;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.auth-form input:focus {
  border-color: #2f7d68;
  box-shadow: 0 0 0 3px rgba(47, 125, 104, 0.14);
}
.auth-error {
  margin: 0;
  font-size: 13px;
  color: #b3261e;
  background: #fdecea;
  border-radius: 8px;
  padding: 8px 11px;
}
.auth-submit {
  margin-top: 4px;
  border: 0;
  border-radius: 10px;
  padding: 12px;
  font-size: 15px;
  font-weight: 600;
  color: #eafff7;
  background: #16624f;
  cursor: pointer;
  transition: background 0.15s, opacity 0.15s;
}
.auth-submit:hover:not(:disabled) {
  background: #114e3f;
}
.auth-submit:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.auth-foot {
  margin: 20px 0 0;
  font-size: 11px;
  color: #8a9995;
  text-align: center;
}
</style>
