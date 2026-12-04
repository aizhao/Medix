export interface ApiError extends Error {
  status?: number
}

export interface AuthUser {
  id: string
  username: string
  role: string
  created_at?: string
}

export interface AuthResponse {
  token: string
  token_type: string
  expires_in: number
  user: AuthUser
}

const TOKEN_KEY = 'medix-token'

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || ''
  } catch {
    return ''
  }
}

export function setToken(token: string): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    /* storage may be unavailable; auth simply won't persist */
  }
}

export function authHeaders(base: HeadersInit = {}): Headers {
  const headers = new Headers(base)
  const token = getToken()
  if (token && !headers.has('Authorization')) headers.set('Authorization', `Bearer ${token}`)
  return headers
}

function detailMessage(detail: unknown): string {
  if (!detail) return '请求失败'
  if (typeof detail === 'string') return detail
  if (typeof detail === 'object' && detail !== null && 'message' in detail) {
    return String((detail as { message?: unknown }).message || '请求失败')
  }
  try {
    return JSON.stringify(detail)
  } catch {
    return '请求失败'
  }
}

export async function api<T = unknown>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, { ...options, headers: authHeaders(options.headers) })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    const error = new Error(detailMessage((data as { detail?: unknown })?.detail)) as ApiError
    error.status = response.status
    throw error
  }
  return data as T
}

export function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
  return fetch(path, { ...options, headers: authHeaders(options.headers) })
}
