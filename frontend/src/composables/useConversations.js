import { ref, reactive } from 'vue'
import {
  getConversations,
  getConversation,
  deleteConversation,
} from '../api/chat.js'

/**
 * 会话状态管理：多会话列表 + 本地缓存（ChatGPT 式侧边栏）。
 * 后端是唯一数据源；当前会话生成中的消息以本地缓存为准，切换会话不重新拉取。
 */
export function useConversations() {
  const conversations = ref([]) // [{id, title, summary, updated_at}]
  const activeId = ref(null)
  // 必须用 reactive：否则 SSE 回调里 push messages/workers 时 Vue 感知不到，
  // 界面不更新，只有切换会话（activeId 变化）触发重算才"刷新"出回复。
  const byId = reactive(new Map()) // id -> {messages, workers, finalAnswer, degradedWorkers, isRunning}

  function ensureSession(id) {
    if (!byId.has(id)) {
      byId.set(id, {
        messages: [],
        workers: [],
        taskDag: [],
        protocolMessages: [],
        finalAnswer: '',
        degradedWorkers: [],
        isRunning: false,
        pendingAction: null,
        pendingQuestion: '',
      })
    }
    return byId.get(id)
  }

  function generateId() {
    return crypto.randomUUID ? crypto.randomUUID() : `conv-${Date.now()}-${Math.random().toString(16).slice(2)}`
  }

  async function refreshList() {
    try {
      const list = await getConversations()
      const remoteById = new Map(list.map((c) => [c.id, c]))
      const localById = new Map(conversations.value.map((c) => [c.id, c]))
      // 后端为准更新已有会话；本地有、后端没有的（新建/尚未持久化）保留，
      // 避免"刷新即清空"（Bug：删一个会话后 refreshList 用空列表替换导致全部消失）
      const merged = list.map((c) => ({ ...(localById.get(c.id) || {}), ...c }))
      const localOnly = conversations.value.filter((c) => !remoteById.has(c.id))
      conversations.value = [...localOnly, ...merged]
    } catch (e) {
      console.error('拉取会话列表失败', e)
    }
  }

  function create() {
    const id = generateId()
    ensureSession(id)
    activeId.value = id
    // 新建会话先放进列表（标题占位，首轮后由后端更新）
    conversations.value.unshift({
      id,
      title: '新会话',
      summary: '',
      updated_at: new Date().toISOString(),
    })
    return id
  }

  async function switchTo(id) {
    if (activeId.value === id) return
    const cached = byId.get(id)
    if (cached) {
      activeId.value = id
      return cached
    }
    // 本地无缓存 → 从后端拉取 hydrate
    try {
      const conv = await getConversation(id)
      const session = ensureSession(id)
      session.messages = (conv.messages || []).map((m) => ({
        role: m.role,
        content: m.content,
        timestamp: m.created_at,
        roundData: m.round_data,
      }))
      session.finalAnswer = session.messages.filter((m) => m.role === 'assistant').pop()?.content || ''
      activeId.value = id
      return session
    } catch (e) {
      console.error('拉取会话失败', id, e)
      return null
    }
  }

  async function remove(id) {
    try {
      await deleteConversation(id)
    } catch (e) {
      console.error('删除会话失败', id, e)
    }
    byId.delete(id)
    conversations.value = conversations.value.filter((c) => c.id !== id)
    if (activeId.value === id) {
      // 当前会话被删 → 切到最近会话
      activeId.value = conversations.value[0]?.id || null
    }
  }

  function appendUser(content) {
    const session = ensureSession(activeId.value)
    session.messages.push({ role: 'user', content, timestamp: new Date().toISOString() })
    return session
  }

  function appendAssistant(content, extra = {}) {
    const session = ensureSession(activeId.value)
    session.messages.push({
      role: 'assistant',
      content,
      timestamp: new Date().toISOString(),
      workers: extra.workers || [],
      degradedWorkers: extra.degradedWorkers || [],
    })
    session.finalAnswer = content
    return session
  }

  function current() {
    return activeId.value ? byId.get(activeId.value) : null
  }

  return {
    conversations,
    activeId,
    byId,
    ensureSession,
    refreshList,
    create,
    switchTo,
    remove,
    appendUser,
    appendAssistant,
    current,
  }
}
