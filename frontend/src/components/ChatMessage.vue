<template>
  <div :class="['message', message.role]">
    <div class="message-avatar">
      <el-icon v-if="message.role === 'user'" :size="20"><UserFilled /></el-icon>
      <el-icon v-else :size="20"><Monitor /></el-icon>
    </div>
    <div class="message-body">
      <div class="message-header">
        <span class="message-role">{{ message.role === 'user' ? '你' : '运维助手' }}</span>
        <span class="message-time">{{ formatTime(message.timestamp) }}</span>
      </div>
      <div
        :class="['message-content', { error: message.error }]"
        v-html="renderContent(message.content)"
      />
      <!-- Worker 执行摘要 -->
      <div v-if="message.workers && message.workers.length" class="worker-summary">
        <el-collapse>
          <el-collapse-item title="查看 Agent 执行详情">
            <div v-for="w in message.workers" :key="w.name" class="worker-item">
              <el-tag :type="w.status === 'done' ? 'success' : 'info'" size="small">
                {{ w.name }}
              </el-tag>
              <span class="worker-duration" v-if="w.startTime && w.endTime">
                {{ ((w.endTime - w.startTime) / 1000).toFixed(1) }}s
              </span>
            </div>
          </el-collapse-item>
        </el-collapse>
      </div>
      <!-- 降级提示 -->
      <div v-if="message.degradedWorkers?.length" class="degraded-notice">
        ⚠️ 以下服务降级：{{ message.degradedWorkers.join(', ') }}
      </div>
      <!-- 结论纠错入口 -->
      <div v-if="correctable" class="message-correct">
        <el-button size="small" text type="primary" @click="emit('correct', message.content)">
          纠正结论
        </el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { UserFilled, Monitor } from '@element-plus/icons-vue'

const props = defineProps({
  message: { type: Object, required: true },
  correctable: { type: Boolean, default: false },
})
const emit = defineEmits(['correct'])

function formatTime(date) {
  if (!date) return ''
  const d = new Date(date)
  return `${d.getHours().toString().padStart(2, '0')}:${d.getMinutes().toString().padStart(2, '0')}`
}

function renderContent(content) {
  if (!content) return ''
  // 简易 Markdown 渲染：代码块和换行
  let html = content
    .replace(/```(\w*)\n([\s\S]*?)```/g, '<pre><code>$2</code></pre>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\n/g, '<br>')
  return html
}
</script>

<style scoped>
.message {
  display: flex;
  gap: 12px;
  margin-bottom: 20px;
}

.message.user {
  flex-direction: row-reverse;
}

.message-avatar {
  width: 36px;
  height: 36px;
  border-radius: 8px;
  background: #ecf5ff;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #409eff;
  flex-shrink: 0;
}

.message.user .message-avatar {
  background: #f0f9eb;
  color: #67c23a;
}

.message-body {
  max-width: 75%;
}

.message-header {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 4px;
}

.message-role {
  font-size: 13px;
  font-weight: 500;
  color: #303133;
}

.message.user .message-role {
  display: none;
}

.message-time {
  font-size: 11px;
  color: #c0c4cc;
}

.message-content {
  background: #f5f7fa;
  border-radius: 12px;
  padding: 12px 16px;
  font-size: 14px;
  line-height: 1.7;
  color: #303133;
  word-break: break-word;
}

.message-content.error {
  background: #fef0f0;
  color: #f56c6c;
}

.message.user .message-content {
  background: #409eff;
  color: #fff;
}

.message-content :deep(pre) {
  background: #2d2d2d;
  color: #f8f8f2;
  padding: 12px;
  border-radius: 8px;
  overflow-x: auto;
  font-size: 12px;
  margin: 8px 0;
}

.message-content :deep(code) {
  background: rgba(0,0,0,0.06);
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 12px;
}

.message.user .message-content :deep(code) {
  background: rgba(255,255,255,0.2);
}

.worker-summary {
  margin-top: 8px;
}

.worker-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 0;
}

.worker-duration {
  font-size: 12px;
  color: #909399;
}

.degraded-notice {
  margin-top: 8px;
  padding: 6px 10px;
  background: #fdf6ec;
  border-radius: 6px;
  font-size: 12px;
  color: #e6a23c;
}

.message-correct {
  margin-top: 6px;
}
</style>
