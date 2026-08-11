import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 120000,
})

/**
 * SSE 流式聊天（POST 方式，用 fetch + ReadableStream 替代 EventSource）
 * @param {string} query - 用户提问
 * @param {string} conversationId - 会话 id（前端权威生成；后端兜底生成会经 start 事件回传）
 * @param {object} callbacks - { onStart, onWorkerStart, onWorkerDone, onFinalAnswer, onError, onEnd }
 * @returns {AbortController} 可用于取消请求
 */
export async function chatStream(query, conversationId, callbacks) {
  const controller = new AbortController()

  try {
    const response = await fetch('/api/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, conversation_id: conversationId }),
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
      const lines = buffer.split('\n')
      buffer = lines.pop() || ''  // 最后一个不完整行保留到下次

      for (const line of lines) {
        if (!line.trim()) continue

        // 解析 SSE 格式: "event: xxx\ndata: {...}"
        let eventType = ''
        let eventData = ''

        if (line.startsWith('event: ')) {
          eventType = line.slice(7).trim()
          // data 在下一行，继续解析
          continue
        }
        if (line.startsWith('data: ')) {
          eventData = line.slice(6)
        } else {
          // 整行可能是 "data: {...}" 格式
          eventData = line
        }

        if (!eventData) continue

        // 心跳跳过
        if (eventType === 'ping' || eventData.includes('"ping"')) continue

        try {
          const data = JSON.parse(eventData)
          const type = data.type

          switch (type) {
            case 'start':
              callbacks.onStart?.(data)
              break
            case 'round_start':
              callbacks.onRoundStart?.(data)
              break
            case 'round_end':
              callbacks.onRoundEnd?.(data)
              break
            case 'worker_start':
              callbacks.onWorkerStart?.(data)
              break
            case 'worker_done':
              callbacks.onWorkerDone?.(data)
              break
            case 'final_answer':
              callbacks.onFinalAnswer?.(data)
              break
            case 'error':
              callbacks.onError?.(data)
              break
            case 'end':
              callbacks.onEnd?.()
              break
          }
        } catch {
          // 非 JSON 行，跳过
        }
      }
    }
  } catch (err) {
    if (err.name !== 'AbortError') {
      callbacks.onError?.({ message: `连接失败: ${err.message}` })
    }
  }

  return controller
}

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
