import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 120000,
})

/**
 * SSE 流式聊天（POST，fetch + ReadableStream）
 * @param {string} query
 * @param {string} conversationId
 * @param {object} callbacks - { onStart, onRoundStart, onRoundEnd, onWorkerStart,
 *   onWorkerDone, onFinalAnswer, onApprovalPending, onActionResult, onError, onEnd }
 * @returns {AbortController}
 */
export async function chatStream(query, conversationId, callbacks) {
  return consumeSSE('/api/chat/stream', { query, conversation_id: conversationId }, callbacks)
}

/**
 * 审批续跑（POST /api/chat/resume，SSE）
 * @param {string} conversationId
 * @param {'approve'|'reject'} decision
 * @param {string} comment
 * @param {object} callbacks - { onActionResult, onError, onEnd }
 * @returns {AbortController}
 */
export async function resumeChat(conversationId, decision, comment, callbacks) {
  return consumeSSE('/api/chat/resume', { conversation_id: conversationId, decision, comment }, callbacks)
}

async function consumeSSE(url, body, callbacks) {
  const controller = new AbortController()
  try {
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal,
    })
    if (!response.ok) {
      callbacks.onError?.({ message: `HTTP ${response.status}: ${response.statusText}` })
      return controller
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      // 按空行分隔完整事件块（SSE 规范：event:\ndata:\n\n），每块内配对，杜绝跨事件状态残留
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() || ''
      for (const block of blocks) handleEventBlock(block, callbacks)
    }
    if (buffer.trim()) handleEventBlock(buffer, callbacks)
  } catch (err) {
    if (err.name !== 'AbortError') {
      callbacks.onError?.({ message: `连接失败: ${err.message}` })
    }
  }
  return controller
}

function handleEventBlock(block, callbacks) {
  let eventType = ''
  let eventData = ''
  for (const line of block.split('\n')) {
    const l = line.trim()
    if (l.startsWith('event:')) eventType = l.slice(6).trim()
    else if (l.startsWith('data:')) eventData = l.slice(5).trim()
  }
  if (!eventData || eventType === 'ping') return
  let data
  try {
    data = JSON.parse(eventData)
  } catch {
    return
  }
  const type = data.type
  switch (type) {
    case 'start': callbacks.onStart?.(data); break
    case 'round_start': callbacks.onRoundStart?.(data); break
    case 'round_end': callbacks.onRoundEnd?.(data); break
    case 'worker_start': callbacks.onWorkerStart?.(data); break
    case 'worker_done': callbacks.onWorkerDone?.(data); break
    case 'final_answer': callbacks.onFinalAnswer?.(data); break
    case 'approval_pending': callbacks.onApprovalPending?.(data); break
    case 'action_result': callbacks.onActionResult?.(data); break
    case 'error': callbacks.onError?.(data); break
    case 'end': callbacks.onEnd?.(); break
  }
}

// chat / getConversations / getConversation / deleteConversation / getStats 保持不变

/**
 * 非流式聊天（降级方案）
 */
export async function chat(query) {
  const { data } = await api.post('/chat', { query })
  return data
}

/**
 * 会话管理 API
 */
export async function getConversations() {
  const { data } = await api.get('/conversations')
  return data.conversations || []
}

export async function getConversation(id) {
  const { data } = await api.get(`/conversations/${id}`)
  return data
}

export async function deleteConversation(id) {
  const { data } = await api.delete(`/conversations/${id}`)
  return data
}

/**
 * 获取服务状态
 */
export async function getStats() {
  const { data } = await api.get('/stats')
  return data
}

export default api
