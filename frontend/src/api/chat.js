import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 120000,
})

/**
 * SSE 流式聊天（POST，fetch + ReadableStream）
 * @param {string} query
 * @param {string} conversationId
 * @param {object} callbacks - { onStart, onRoundStart, onRoundEnd, onTaskPlan, onWorkerStart,
 *   onWorkerDone, onAmpMessage, onFinalAnswer, onApprovalPending, onActionResult, onError, onEnd }
 * @returns {AbortController}
 */
export async function chatStream(query, conversationId, callbacks) {
  return consumeSSE('/api/chat/stream', { query, conversation_id: conversationId }, callbacks)
}

/**
 * 告警触发主动排查（POST /api/alerts/trigger，SSE）
 * 复用 chatStream 同一套事件回调；后端 start 事件带 source: "alert"
 * @param {object} alertPayload - { labels: {alertname, severity, service}, annotations, startsAt, conversation_id? }
 * @param {object} callbacks - 与 chatStream 相同
 * @returns {AbortController}
 */
export async function alertStream(alertPayload, callbacks) {
  return consumeSSE('/api/alerts/trigger', alertPayload, callbacks)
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
      // 按空行分隔完整事件块（SSE 规范 event:\ndata:\n\n）。
      // sse-starlette 实际用 \r\n 作为行分隔（DEFAULT_SEPARATOR="\r\n"），
      // 故按 /\r?\n\r?\n/ 切块，兼容 CRLF 与 LF 两种线上格式，杜绝整个流积压只触发最后一个事件。
      const blocks = splitSSEBlocks(buffer)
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

/** 按 SSE 规范把原始字节缓冲切成完整事件块（\r\n\r\n 与 \n\n 都视为分隔） */
export function splitSSEBlocks(buffer) {
  return buffer.split(/\r?\n\r?\n/)
}

/** 解析单个事件块并分发到对应回调（导出以便 Node 独立验证） */
export function handleEventBlock(block, callbacks) {
  let eventType = ''
  const dataLines = []
  for (const line of block.split(/\r?\n/)) {
    const l = line.trim()
    if (l.startsWith('event:')) eventType = l.slice(6).trim()
    else if (l.startsWith('data:')) dataLines.push(l.slice(5).trim())
  }
  // SSE 规范：同一事件块内多条 data: 行按 \n 拼接（后端当前单行，拼接是廉价保险）
  const eventData = dataLines.join('\n')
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
    case 'task_plan': callbacks.onTaskPlan?.(data); break
    case 'worker_start': callbacks.onWorkerStart?.(data); break
    case 'worker_done': callbacks.onWorkerDone?.(data); break
    case 'amp_message': callbacks.onAmpMessage?.(data); break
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

/**
 * 提交根因结论纠错 → 写回长期记忆
 * @param {string} conversationId
 * @param {string} correctedConclusion - 纠正后的根因结论
 * @param {string} originalConclusion - 原文（可选，用于展示纠正前）
 * @returns {Promise<{status: string}>}
 */
export async function submitCorrection(conversationId, correctedConclusion, originalConclusion = '') {
  const { data } = await api.post(`/conversations/${conversationId}/correction`, {
    corrected_conclusion: correctedConclusion,
    original_conclusion: originalConclusion,
  })
  return data
}

export default api
