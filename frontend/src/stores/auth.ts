import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api, getToken, setToken, type AuthResponse, type AuthUser } from '../api/client'

export const useAuthStore = defineStore('auth', () => {
  const token = ref(getToken())
  const user = ref<AuthUser | null>(null)
  const loading = ref(false)
  const error = ref('')

  const isAuthenticated = computed(() => Boolean(token.value))
  const isAdmin = computed(() => user.value?.role === 'admin')

  function apply(response: AuthResponse): void {
    token.value = response.token
    user.value = response.user
    setToken(response.token)
  }

  function logout(): void {
    token.value = ''
    user.value = null
    setToken('')
  }

  async function submit(path: string, username: string, password: string): Promise<AuthUser> {
    loading.value = true
    error.value = ''
    try {
      const response = await api<AuthResponse>(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      })
      apply(response)
      return response.user
    } catch (cause) {
      error.value = (cause as Error)?.message || '请求失败'
      throw cause
    } finally {
      loading.value = false
    }
  }

  function login(username: string, password: string): Promise<AuthUser> {
    return submit('/api/v1/auth/login', username, password)
  }

  function register(username: string, password: string): Promise<AuthUser> {
    return submit('/api/v1/auth/register', username, password)
  }

  async function fetchMe(): Promise<AuthUser | null> {
    if (!token.value) return null
    try {
      user.value = await api<AuthUser>('/api/v1/auth/me')
      return user.value
    } catch (cause) {
      if ((cause as { status?: number }).status === 401) logout()
      return null
    }
  }

  return { token, user, loading, error, isAuthenticated, isAdmin, login, register, fetchMe, logout }
})
