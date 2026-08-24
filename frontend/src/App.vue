<template>
  <div class="app-container">
    <!-- 顶部 Header -->
    <header class="app-header">
      <div class="header-left">
        <h1>运维知识库助手</h1>
        <span class="header-subtitle">Supervisor Multi-Agent System</span>
      </div>
      <div class="header-right">
        <el-tag :type="statusType" size="small">{{ statusText }}</el-tag>
      </div>
    </header>

    <!-- 主体区域 -->
    <div class="app-main">
      <!-- 左侧：会话列表 -->
      <Sidebar
        :conversations="conversations"
        :activeId="activeId"
        @create="handleCreate"
        @switch="handleSwitch"
        @remove="handleRemove"
      />

      <!-- 中间：聊天窗口 -->
      <div class="chat-panel">
        <ChatWindow
          :messages="currentMessages"
          :loading="currentSession?.isRunning"
          :readonly="isHistoryView"
          :pendingAction="currentSession?.pendingAction"
          :pendingQuestion="currentSession?.pendingQuestion"
          @send="handleSend"
          @approve="handleApprove"
          @reject="handleReject"
          @correct="handleCorrect"
        />
      </div>

      <!-- 右侧：Agent Trace 面板 -->
      <div v-if="tracePanelVisible" class="trace-panel">
        <AgentTrace
          :workers="currentSession?.workers || []"
          :protocolMessages="currentSession?.protocolMessages || []"
          :finalAnswer="currentSession?.finalAnswer || ''"
          :degradedWorkers="currentSession?.degradedWorkers || []"
        />
      </div>
    </div>
  </div>

  <!-- 结论纠错弹框 -->
  <el-dialog v-model="correctionDialog" title="纠正根因结论" width="520px" :close-on-click-modal="false">
    <p class="correction-hint">诊断报告可能有误，请填写你确认的根因结论。提交后写入长期记忆，下次相似问题自动带出。</p>
    <el-input v-model="correctionText" type="textarea" :rows="5" placeholder="输入纠正后的根因结论..." />
    <template #footer>
      <el-button @click="correctionDialog = false">取消</el-button>
      <el-button type="primary" :loading="correctionSubmitting" @click="handleSubmitCorrection">
        {{ correctionDone ? '✓ 已写入长期记忆' : '提交纠错' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import ChatWindow from './components/ChatWindow.vue'
import Sidebar from './components/Sidebar.vue'
import AgentTrace from './components/AgentTrace.vue'
import { chatStream, resumeChat } from './api/chat.js'
import { submitCorrection } from './api/chat.js'
import { useConversations } from './composables/useConversations.js'

const {
  conversations,
  activeId,
  ensureSession,
  refreshList,
  create,
  switchTo,
  remove,
  appendUser,
  appendAssistant,
  current,
} = useConversations()

const tracePanelVisible = ref(true)

const currentSession = computed(() => current())
const currentMessages = computed(() => currentSession.value?.messages || [])

// 历史只读：本实现"切换即激活"，没有独立的只读历史视图。
// 输入框始终可用（生成中由 ChatWindow 的 loading 禁用），避免回复完成后被锁死无法追问。
const isHistoryView = computed(() => false)

// 服务状态
const statusText = computed(() => currentSession.value?.isRunning ? '诊断中...' : '就绪')
const statusType = computed(() => currentSession.value?.isRunning ? 'warning' : 'success')

onMounted(async () => {
  await refreshList()
  // 有历史会话 → 自动切到最近一个；否则新建一个
  if (conversations.value.length) {
    await switchTo(conversations.value[0].id)
  } else {
    handleCreate()
  }
})

function handleCreate() {
  create()
}

async function handleSwitch(id) {
  await switchTo(id)
}

async function handleRemove(id) {
  await remove(id)
  if (conversations.value.length && !activeId.value) {
    await switchTo(conversations.value[0].id)
  }
  await refreshList()
}

function handleSend(query) {
  const session = currentSession.value
  if (!query.trim() || !activeId.value || session?.isRunning) return

  // 添加用户消息
  appendUser(query)

  // 重置状态
  const s = ensureSession(activeId.value)
  s.workers = []
  s.protocolMessages = []
  s.finalAnswer = ''
  s.degradedWorkers = []
  // 清除上一轮的审批卡：新查询会 supersede 线程上挂起的 interrupt，
  // 残留卡片在续跑时会报"无挂起审批"，必须随新查询一起清掉
  s.pendingAction = null
  s.pendingQuestion = ''
  s.isRunning = true
  let currentRoundReasoning = ''

  // SSE 流式请求
  chatStream(query, activeId.value, {
    onStart(data) {
      // 后端兜底回传 conversation_id 时，若本地无 id 则采用（本实现前端权威，一般不会发生）
      console.log('诊断开始:', data.query, '会话:', data.conversation_id)
    },
    onRoundStart(data) {
      console.log('Round', data.round, '开始')
    },
    onRoundEnd(data) {
      currentRoundReasoning = data.reasoning || ''
    },
    onWorkerStart(data) {
      s.workers.push({
        name: data.name,
        status: 'running',
        output: '',
        startTime: new Date(),
        round: data.round ?? 0,
        instruction: data.instruction || '',
        roundReasoning: currentRoundReasoning,
      })
      currentRoundReasoning = ''
    },
    onWorkerDone(data) {
      // 更新对应 Worker 的状态（名字 + 轮次双重匹配，避免跨轮同名 Worker 对错号）
      const round = data.round ?? 0
      const worker = s.workers.find(w => w.name === data.name && (w.round ?? 0) === round)
      if (worker) {
        worker.status = 'done'
        worker.output = data.output || ''
        worker.resultKey = data.result_key
        worker.endTime = new Date()
      }
    },
    onAmpMessage(data) {
      // AMP 消息链：累积 signal_extract 推来的 REPORT/ASK/PROPOSE
      const msgs = data.messages || []
      if (msgs.length) {
        s.protocolMessages = [...(s.protocolMessages || []), ...msgs]
      }
    },
    onFinalAnswer(data) {
      s.finalAnswer = data.content
      s.degradedWorkers = data.degraded_workers || []

      appendAssistant(data.content, {
        workers: [...s.workers],
        degradedWorkers: data.degraded_workers,
      })
      s.isRunning = false
      // 完成后刷新侧边栏（标题/摘要由后端更新）
      refreshList()
    },
    onApprovalPending(data) {
      // data = { action: {...}, question: '...' } —— 冻结在审批卡片
      s.pendingAction = data.action || {}
      s.pendingQuestion = data.question || ''
      s.isRunning = false
      s.finalAnswer = s.finalAnswer || ''
    },
    onError(data) {
      appendAssistant(`❌ 诊断过程出错：${data.message}`, { error: true })
      s.isRunning = false
    },
    onEnd() {
      // 确保 loading 状态结束
      const cur = currentSession.value
      if (cur?.isRunning) {
        cur.isRunning = false
      }
    },
  })
}

function handleApprove(comment) {
  submitDecision('approve', comment)
}

function handleReject(comment) {
  submitDecision('reject', comment)
}

function submitDecision(decision, comment) {
  const s = currentSession.value
  if (!s || !s.pendingAction || s.isRunning) return
  s.isRunning = true
  const cid = activeId.value
  resumeChat(cid, decision, comment || '', {
    onActionResult(data) {
      appendAssistant(data.content, { actionResult: true })
      s.pendingAction = null
      s.pendingQuestion = ''
    },
    onError(data) {
      appendAssistant(`❌ 执行结果获取失败：${data.message}`, { error: true })
      s.pendingAction = null
      s.pendingQuestion = ''
    },
    onEnd() {
      s.isRunning = false
      refreshList()
    },
  })
}

// ===== 结论纠错（写回长期记忆）=====
const correctionDialog = ref(false)
const correctionOriginal = ref('')
const correctionText = ref('')
const correctionDone = ref(false)
const correctionSubmitting = ref(false)

function handleCorrect(content) {
  // original 只存提取出的"根因分析"段落，不存整篇报告——写入记忆的"（纠正前：...）"才有对比意义
  correctionOriginal.value = extractRootCause(content)
  correctionText.value = extractRootCause(content)
  correctionDone.value = false
  correctionDialog.value = true
}

// 从诊断报告提取 "## 根因分析" 段落；提取失败返回空（运维手写，不假装系统知道原文）
function extractRootCause(content) {
  const m = (content || '').match(/## 根因分析\s*\n([\s\S]*?)(?=\n## |$)/)
  return m ? m[1].trim() : ''
}

async function handleSubmitCorrection() {
  // 双击/重复提交守卫
  if (correctionSubmitting.value) return
  const text = correctionText.value.trim()
  if (!text || !activeId.value) return
  correctionSubmitting.value = true
  try {
    const res = await submitCorrection(activeId.value, text, correctionOriginal.value)
    if (res?.status === 'degraded') {
      // 后端已降级（add_correction 内部不抛）：如实告知，不假装写入成功
      ElMessage.warning('记忆写入失败（ChromaDB 不可用），请稍后重试')
      return
    }
    correctionDone.value = true
    setTimeout(() => { correctionDialog.value = false }, 1200)
  } catch (e) {
    console.error('纠错提交失败', e)
    ElMessage.error('提交失败，请检查网络')
  } finally {
    correctionSubmitting.value = false
  }
}
</script>

<style scoped>
.app-container {
  height: 100vh;
  display: flex;
  flex-direction: column;
  background: #f5f7fa;
}

.app-header {
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 20px;
  background: #fff;
  border-bottom: 1px solid #e4e7ed;
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.header-left h1 {
  font-size: 18px;
  font-weight: 600;
  color: #303133;
  margin: 0;
}

.header-subtitle {
  font-size: 12px;
  color: #909399;
}

.app-main {
  flex: 1;
  display: flex;
  overflow: hidden;
}

.chat-panel {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.trace-panel {
  width: 380px;
  flex-shrink: 0;
  border-left: 1px solid #e4e7ed;
  background: #fff;
  overflow-y: auto;
}
</style>
