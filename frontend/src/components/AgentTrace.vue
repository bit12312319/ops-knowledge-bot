<template>
  <div class="agent-trace">
    <div class="trace-header">
      <h3>Agent 执行过程</h3>
      <el-tag :type="allDone ? 'success' : 'warning'" size="small">
        {{ allDone ? '已完成' : `${runningCount} / ${workers.length} 执行中` }}
      </el-tag>
    </div>

    <!-- 排查任务 DAG（显式任务计划 + 状态 + 依赖解锁） -->
    <div v-if="taskDag.length" class="task-dag">
      <div class="dag-header">
        <h4>排查任务 DAG</h4>
        <el-tag size="small" type="info">{{ taskDag.length }} 个任务</el-tag>
      </div>
      <div v-for="(round, rIdx) in taskRounds" :key="`dag-${rIdx}`" class="dag-round">
        <div class="dag-round-title">Round {{ round.round + 1 }}</div>
        <div
          v-for="t in round.tasks"
          :key="t.task_id"
          :class="['dag-task', `dag-${t.status}`]"
        >
          <div class="dag-task-line">
            <el-tag :type="taskStatusType(t.status)" size="small" effect="plain">
              {{ taskStatusText(t.status) }}
            </el-tag>
            <span class="dag-worker">{{ formatWorkerName(t.worker_type) }}</span>
            <span v-if="t.depends_on?.length" class="dag-deps">
              <el-tag
                v-for="d in t.depends_on"
                :key="d"
                size="small"
                type="info"
                effect="plain"
              >依赖: {{ d }}</el-tag>
            </span>
          </div>
          <div v-if="t.status === 'skipped' && t.skipped_reason" class="dag-reason">
            ⚠️ {{ t.skipped_reason }}
          </div>
        </div>
      </div>
    </div>

    <!-- 按 Round 分组 -->
    <div v-if="rounds.length" class="round-list">
      <div v-for="(round, rIdx) in rounds" :key="rIdx" class="round-group">
        <div class="round-header">
          <el-tag size="small" type="primary">Round {{ rIdx + 1 }}</el-tag>
          <span class="round-reasoning" v-if="round.reasoning">{{ round.reasoning }}</span>
        </div>

        <div
          v-for="(w, wIdx) in round.workers"
          :key="`${rIdx}-${wIdx}`"
          :class="['worker-card', w.status]"
        >
          <div class="worker-card-header">
            <div class="worker-name">
              <el-icon v-if="w.status === 'running'" class="is-loading"><Loading /></el-icon>
              <el-icon v-else-if="w.status === 'done'"><CircleCheckFilled /></el-icon>
              <span>{{ formatWorkerName(w.name) }}</span>
            </div>
            <span class="worker-time" v-if="w.startTime">{{ formatTime(w.startTime) }}</span>
          </div>
          <div class="worker-instruction" v-if="w.instruction">
            {{ truncate(w.instruction, 100) }}
          </div>
          <div class="worker-output" v-if="w.output">
            {{ truncate(w.output, 200) }}
          </div>
          <div v-if="w.status === 'running'" class="worker-loading">
            <el-progress :percentage="100" :indeterminate="true" :stroke-width="2" :show-text="false" />
          </div>
        </div>
      </div>
    </div>

    <!-- Worker 列表（无 round 数据时回退） -->
    <div v-else-if="workers.length" class="worker-list">
      <div
        v-for="(w, idx) in workers"
        :key="idx"
        :class="['worker-card', w.status]"
      >
        <div class="worker-card-header">
          <div class="worker-name">
            <el-icon v-if="w.status === 'running'" class="is-loading"><Loading /></el-icon>
            <el-icon v-else-if="w.status === 'done'"><CircleCheckFilled /></el-icon>
            <span>{{ formatWorkerName(w.name) }}</span>
          </div>
          <span class="worker-time" v-if="w.startTime">
            {{ formatTime(w.startTime) }}
          </span>
        </div>
        <div class="worker-output" v-if="w.output">
          {{ truncate(w.output, 200) }}
        </div>
        <div v-if="w.status === 'running'" class="worker-loading">
          <el-progress :percentage="100" :indeterminate="true" :stroke-width="2" :show-text="false" />
        </div>
      </div>
    </div>

    <!-- 空状态 -->
    <div v-else class="trace-empty">
      <el-empty description="等待 Supervisor 调度 Worker" :image-size="80" />
    </div>

    <!-- AMP 消息链（证据链可视化） -->
    <div v-if="protocolMessages?.length" class="amp-chain">
      <div class="amp-header">
        <h4>证据链（AMP 消息）</h4>
        <el-tag size="small" type="info">{{ protocolMessages.length }} 条</el-tag>
      </div>
      <div
        v-for="(m, mIdx) in protocolMessages"
        :key="mIdx"
        :class="['amp-message', `amp-${m.type.toLowerCase()}`]"
      >
        <div class="amp-msg-header">
          <span class="amp-type">{{ m.type }}</span>
          <span class="amp-source">{{ formatWorkerName(m.source) }}</span>
          <span class="amp-round" v-if="m.round !== undefined">R{{ m.round }}</span>
        </div>
        <div class="amp-payload">
          <template v-if="m.type === 'REPORT'">{{ truncate(m.payload?.summary || '', 120) }}</template>
          <template v-else-if="m.type === 'ASK'">❓ {{ truncate(m.payload?.question || '', 120) }}</template>
          <template v-else-if="m.type === 'PROPOSE'">💡 {{ truncate(m.payload?.suggestion || '', 120) }}</template>
        </div>
        <div class="amp-refs" v-if="m.references?.length">
          引用 {{ m.references.length }} 条证据
        </div>
      </div>
    </div>

    <!-- 最终答案摘要 -->
    <div v-if="finalAnswer" class="final-answer-summary">
      <h4>最终答案</h4>
      <p>{{ truncate(finalAnswer, 300) }}</p>
    </div>

    <!-- 降级提示（依赖跳过 + 执行失败两类来源） -->
    <div v-if="degradedWorkers?.length" class="degraded-banner">
      <el-alert
        title="部分服务降级"
        :description="`以下 Worker 未执行或执行失败：${degradedWorkers.join(', ')}`"
        type="warning"
        :closable="false"
        show-icon
      />
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { Loading, CircleCheckFilled } from '@element-plus/icons-vue'

const props = defineProps({
  workers: { type: Array, default: () => [] },
  taskDag: { type: Array, default: () => [] },
  protocolMessages: { type: Array, default: () => [] },
  finalAnswer: { type: String, default: '' },
  degradedWorkers: { type: Array, default: () => [] },
})

const runningCount = computed(() => props.workers.filter(w => w.status === 'running').length)
const allDone = computed(() => props.workers.length > 0 && props.workers.every(w => w.status === 'done'))

const rounds = computed(() => {
  const groups = []
  let currentRound = null

  for (const w of props.workers) {
    const r = w.round ?? 0
    if (r !== currentRound) {
      currentRound = r
      groups.push({
        round: r,
        reasoning: w.roundReasoning || '',
        workers: [],
      })
    }
    groups[groups.length - 1].workers.push(w)
  }
  return groups
})

// 排查任务 DAG：按 round 分组（task_plan 按轮序推来，天然有序）
const taskRounds = computed(() => {
  const groups = []
  let current = null
  for (const t of props.taskDag) {
    const r = t.round ?? 0
    if (!current || r !== current.round) {
      current = { round: r, tasks: [] }
      groups.push(current)
    }
    current.tasks.push(t)
  }
  return groups
})

function taskStatusText(status) {
  return {
    pending: '待执行',
    in_progress: '执行中',
    completed: '已完成',
    failed: '失败',
    skipped: '已跳过',
  }[status] || status
}

function taskStatusType(status) {
  return {
    pending: 'info',
    in_progress: 'primary',
    completed: 'success',
    failed: 'danger',
    skipped: 'warning',
  }[status] || 'info'
}

function formatWorkerName(name) {
  const map = {
    metrics: 'Worker 1: 指标分析',
    logs: 'Worker 2: 日志分析',
    trace: 'Worker 3: 链路追踪',
    change: 'Worker 4: 变更审查',
    history: 'Worker 5: 历史案例',
    topology: 'Worker 6: 资源拓扑',
    alert: 'Worker 7: 告警分析',
    supervisor: 'Supervisor 编排',
  }
  return map[name] || name
}

function formatTime(date) {
  const d = new Date(date)
  return `${d.getHours().toString().padStart(2, '0')}:${d.getMinutes().toString().padStart(2, '0')}:${d.getSeconds().toString().padStart(2, '0')}`
}

function truncate(text, maxLen) {
  if (!text) return ''
  return text.length > maxLen ? text.slice(0, maxLen) + '...' : text
}
</script>

<style scoped>
.agent-trace {
  padding: 16px;
  height: 100%;
  display: flex;
  flex-direction: column;
}

.trace-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}

.trace-header h3 {
  font-size: 15px;
  font-weight: 600;
  color: #303133;
  margin: 0;
}

/* 排查任务 DAG 视图 */
.task-dag {
  margin-bottom: 16px;
  padding: 12px;
  background: #f8f8ff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
}

.dag-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.dag-header h4 {
  font-size: 13px;
  font-weight: 600;
  color: #303133;
  margin: 0;
}

.dag-round {
  margin-bottom: 8px;
}

.dag-round:last-child {
  margin-bottom: 0;
}

.dag-round-title {
  font-size: 11px;
  color: #909399;
  margin-bottom: 4px;
}

.dag-task {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 4px 8px;
  border-radius: 4px;
  background: #fff;
  margin-bottom: 4px;
  border-left: 3px solid #dcdfe6;
}

.dag-task-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.dag-worker {
  font-size: 12px;
  font-weight: 500;
  color: #303133;
}

.dag-deps {
  display: inline-flex;
  gap: 4px;
}

.dag-reason {
  font-size: 11px;
  color: #b88230;
}

.dag-in_progress {
  border-left-color: #409eff;
}

.dag-completed {
  border-left-color: #67c23a;
}

.dag-failed {
  border-left-color: #f56c6c;
}

.dag-skipped {
  border-left-color: #e6a23c;
}

.worker-list {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.round-list {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 16px;
  overflow-y: auto;
}

.round-group {
  border: 1px solid #ebeef5;
  border-radius: 10px;
  padding: 12px;
  background: #fafafa;
}

.round-header {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.round-reasoning {
  font-size: 12px;
  color: #909399;
  font-style: italic;
}

.worker-instruction {
  font-size: 11px;
  color: #909399;
  margin-top: 2px;
  padding-left: 22px;
}

.worker-card {
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px;
  transition: all 0.3s;
}

.worker-card.running {
  border-color: #409eff;
  background: #ecf5ff;
}

.worker-card.done {
  border-color: #67c23a;
}

.worker-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}

.worker-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: #303133;
}

.worker-name .el-icon {
  color: #409eff;
}

.worker-card.done .worker-name .el-icon {
  color: #67c23a;
}

.worker-time {
  font-size: 11px;
  color: #c0c4cc;
}

.worker-output {
  font-size: 12px;
  color: #606266;
  line-height: 1.5;
  background: rgba(0,0,0,0.03);
  border-radius: 4px;
  padding: 6px 8px;
  margin-top: 4px;
}

.worker-loading {
  margin-top: 8px;
}

.trace-empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

.amp-chain {
  margin-top: 16px;
  padding: 12px;
  background: #f4f4f5;
  border-radius: 8px;
  border: 1px solid #e4e7ed;
}

.amp-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.amp-header h4 {
  font-size: 13px;
  font-weight: 600;
  color: #303133;
  margin: 0;
}

.amp-message {
  border-radius: 6px;
  padding: 8px 10px;
  margin-bottom: 8px;
  background: #fff;
  border-left: 3px solid #909399;
}

.amp-message:last-child {
  margin-bottom: 0;
}

.amp-report {
  border-left-color: #409eff;
}

.amp-ask {
  border-left-color: #e6a23c;
}

.amp-propose {
  border-left-color: #67c23a;
}

.amp-msg-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.amp-type {
  font-size: 10px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 3px;
  background: #f0f2f5;
  color: #606266;
}

.amp-report .amp-type {
  background: #ecf5ff;
  color: #409eff;
}

.amp-ask .amp-type {
  background: #fdf6ec;
  color: #e6a23c;
}

.amp-propose .amp-type {
  background: #f0f9eb;
  color: #67c23a;
}

.amp-source {
  font-size: 12px;
  font-weight: 500;
  color: #303133;
}

.amp-round {
  font-size: 11px;
  color: #909399;
}

.amp-payload {
  font-size: 12px;
  color: #606266;
  line-height: 1.5;
}

.amp-refs {
  font-size: 11px;
  color: #c0c4cc;
  margin-top: 2px;
}

.final-answer-summary {
  margin-top: 16px;
  padding: 12px;
  background: #f0f9eb;
  border-radius: 8px;
  border: 1px solid #e1f3d8;
}

.final-answer-summary h4 {
  font-size: 13px;
  font-weight: 600;
  color: #67c23a;
  margin: 0 0 6px;
}

.final-answer-summary p {
  font-size: 12px;
  color: #606266;
  line-height: 1.6;
  margin: 0;
}

.degraded-banner {
  margin-top: 12px;
}
</style>
