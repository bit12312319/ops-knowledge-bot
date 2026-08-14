<template>
  <div class="chat-window">
    <!-- 消息列表 -->
    <div class="messages-container" ref="messagesContainer">
      <ChatMessage
        v-for="(msg, idx) in messages"
        :key="idx"
        :message="msg"
        :correctable="isDiagnostic(msg)"
        @correct="(content) => $emit('correct', content)"
      />

      <!-- 加载中 -->
      <div v-if="loading && !readonly" class="loading-indicator">
        <el-icon class="is-loading"><Loading /></el-icon>
        <span>Supervisor 正在分析...</span>
      </div>
    </div>

    <!-- 审批卡（消息列表之后、输入框之前） -->
    <div v-if="pendingAction && !loading" class="approval-slot">
      <ApprovalCard
        :action="{ ...pendingAction, question: pendingQuestion }"
        @approve="(c) => $emit('approve', c)"
        @reject="(c) => $emit('reject', c)"
      />
    </div>

    <!-- 输入框 -->
    <div v-if="!readonly" class="input-area">
      <el-input
        v-model="inputText"
        type="textarea"
        :rows="2"
        placeholder="描述你的问题，例如：支付系统 p99 延迟突然飙升到 5 秒，帮我排查一下"
        :disabled="loading"
        @keydown.enter.exact="handleSend"
        resize="none"
      />
      <el-button
        type="primary"
        :disabled="!inputText.trim() || loading"
        @click="handleSend"
        :loading="loading"
      >
        发送
      </el-button>
    </div>
  </div>
</template>

<script setup>
import { ref, nextTick, watch } from 'vue'
import { Loading } from '@element-plus/icons-vue'
import ChatMessage from './ChatMessage.vue'
import ApprovalCard from './ApprovalCard.vue'

const props = defineProps({
  messages: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  readonly: { type: Boolean, default: false },
  pendingAction: { type: Object, default: null },
  pendingQuestion: { type: String, default: '' },
})

const emit = defineEmits(['send', 'approve', 'reject', 'correct'])

const inputText = ref('')
const messagesContainer = ref(null)

function handleSend() {
  const text = inputText.value.trim()
  if (!text || props.loading) return
  emit('send', text)
  inputText.value = ''
}

// 只有"诊断报告"（含 ## 根因分析 段落的助手消息）可纠错；
// 错误提示、审批结果等非诊断消息不展示纠错按钮
function isDiagnostic(msg) {
  return msg.role === 'assistant' && !msg.error && typeof msg.content === 'string' && msg.content.includes('## 根因分析')
}

// 自动滚动到底部
watch(
  () => props.messages.length,
  async () => {
    await nextTick()
    if (messagesContainer.value) {
      messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight
    }
  }
)
</script>

<style scoped>
.chat-window {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: #fff;
}

.messages-container {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
}

.loading-indicator {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 16px;
  color: #909399;
  font-size: 13px;
}

.approval-slot {
  padding: 0 20px 8px;
}

.input-area {
  display: flex;
  gap: 12px;
  padding: 16px 20px;
  border-top: 1px solid #e4e7ed;
  background: #fafafa;
}

.input-area .el-button {
  align-self: flex-end;
  flex-shrink: 0;
}
</style>
