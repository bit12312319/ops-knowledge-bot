<!-- 审批卡片：展示待批准动作，提供批准/拒绝 -->
<template>
  <div class="approval-card">
    <div class="approval-title">⚠️ 待人工批准的操作</div>
    <div class="approval-row">
      <el-tag size="small" :type="riskTag" effect="dark">{{ action.action_type }}</el-tag>
      <span class="approval-service">{{ action.target_service }}</span>
      <el-tag v-if="action.commit_id" size="small" type="info">回滚至 {{ action.commit_id }}</el-tag>
    </div>
    <div class="approval-desc">{{ action.description || action.question || '' }}</div>
    <el-input
      v-model="comment"
      type="textarea"
      :rows="2"
      placeholder="备注（可选）：拒绝时建议填写原因"
      class="approval-comment"
    />
    <div class="approval-actions">
      <el-button type="success" size="small" :loading="loading" @click="$emit('approve', comment)">
        批准执行
      </el-button>
      <el-button type="danger" size="small" :loading="loading" @click="$emit('reject', comment)">
        拒绝
      </el-button>
    </div>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'

const props = defineProps({
  action: { type: Object, required: true },
  loading: { type: Boolean, default: false },
})
defineEmits(['approve', 'reject'])

const comment = ref('')
const riskTag = computed(() => {
  const map = { low: 'success', medium: 'warning', high: 'danger' }
  return map[props.action.risk_level] || 'warning'
})
</script>

<style scoped>
.approval-card { border: 1px solid #e6a23c; border-radius: 8px; padding: 12px; margin-top: 8px; background: #fffbe6; }
.approval-title { font-weight: 600; color: #b88230; margin-bottom: 8px; }
.approval-row { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.approval-service { font-weight: 500; }
.approval-desc { color: #555; margin-bottom: 8px; font-size: 13px; }
.approval-comment { margin-bottom: 8px; }
.approval-actions { display: flex; gap: 8px; }
</style>
