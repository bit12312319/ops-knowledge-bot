<template>
  <aside class="sidebar">
    <div class="sidebar-header">
      <span class="sidebar-title">会话</span>
      <el-button
        type="primary"
        size="small"
        :icon="Plus"
        circle
        title="新建会话"
        @click="$emit('create')"
      />
    </div>

    <div class="sidebar-list">
      <div
        v-for="conv in conversations"
        :key="conv.id"
        class="conv-item"
        :class="{ active: conv.id === activeId }"
        @click="$emit('switch', conv.id)"
      >
        <span class="conv-title">{{ conv.title || '新会话' }}</span>
        <el-button
          class="conv-delete"
          size="small"
          text
          :icon="Delete"
          title="删除会话"
          @click.stop="$emit('remove', conv.id)"
        />
      </div>
      <div v-if="!conversations.length" class="sidebar-empty">暂无会话</div>
    </div>
  </aside>
</template>

<script setup>
import { Plus, Delete } from '@element-plus/icons-vue'

defineProps({
  conversations: { type: Array, default: () => [] },
  activeId: { type: String, default: null },
})

defineEmits(['create', 'switch', 'remove'])
</script>

<style scoped>
.sidebar {
  width: 240px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
  border-right: 1px solid #e4e7ed;
}

.sidebar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 12px 12px 16px;
  border-bottom: 1px solid #e4e7ed;
}

.sidebar-title {
  font-size: 14px;
  font-weight: 600;
  color: #303133;
}

.sidebar-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
}

.conv-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  padding: 8px 10px;
  border-radius: 6px;
  cursor: pointer;
  margin-bottom: 2px;
}

.conv-item:hover {
  background: #f5f7fa;
}

.conv-item.active {
  background: #ecf5ff;
}

.conv-title {
  flex: 1;
  font-size: 13px;
  color: #606266;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conv-delete {
  opacity: 0;
  transition: opacity 0.15s;
}

.conv-item:hover .conv-delete {
  opacity: 1;
}

.sidebar-empty {
  padding: 24px 0;
  text-align: center;
  color: #909399;
  font-size: 13px;
}
</style>
