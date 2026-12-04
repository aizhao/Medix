import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api } from '../api/client'

export interface ChatSession {
  id: string | number
  title: string
  updated_at?: string
}

export const useSessionStore = defineStore('sessions', () => {
  const items = ref<ChatSession[]>([])
  const currentId = ref<string | number | null>(null)
  const busy = ref(false)
  const search = ref('')
  const openToken = ref(0)

  const visible = computed(() => {
    const keyword = search.value.trim().toLowerCase()
    return items.value
      .filter(item => !keyword || String(item.title || '').toLowerCase().includes(keyword))
      .slice(0, 12)
  })

  async function load(): Promise<void> {
    try {
      items.value = await api<ChatSession[]>('/api/v1/sessions')
    } catch {
      items.value = []
    }
  }

  function select(id: string | number | null): void {
    if (busy.value) return
    currentId.value = id
    openToken.value += 1
  }

  function setCurrentSilently(id: string | number | null): void {
    currentId.value = id
  }

  async function rename(id: string | number, title: string): Promise<void> {
    await api(`/api/v1/sessions/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title }),
    })
    await load()
  }

  async function remove(id: string | number): Promise<void> {
    await api(`/api/v1/sessions/${id}`, { method: 'DELETE' })
    if (currentId.value === id) select(null)
    await load()
  }

  return { items, currentId, busy, search, openToken, visible, load, select, setCurrentSilently, rename, remove }
})
