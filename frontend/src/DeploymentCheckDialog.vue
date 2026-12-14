<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from './api'
import DeploymentCheckContent from './DeploymentCheckContent.vue'
import type { DeploymentCheckItem } from './types'

const props = defineProps<{ planId: number; cardId: number }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement | null>(null)
const item = ref<(DeploymentCheckItem & { project_name: string; site_name: string; version_number: string }) | null>(null)
const error = ref('')

onMounted(async () => {
  dialog.value?.showModal()
  try {
    item.value = await api<NonNullable<typeof item.value>>(`/deployments/plans/${props.planId}/checklist/cards/${props.cardId}`)
  } catch (cause) {
    error.value = (cause as Error).message
  }
})
</script>

<template>
  <dialog ref="dialog" class="review-dialog summary-dialog" aria-labelledby="board-check-title" @close="emit('close')">
    <header class="review-summary-head">
      <h2 id="board-check-title">备忘检查详情</h2>
      <button class="mini-button" type="button" @click="dialog?.close()">关闭</button>
    </header>
    <article v-if="item">
      <h3>{{ item.project_name }} · {{ item.site_name }} · {{ item.version_number }}</h3>
      <DeploymentCheckContent task-detail :item="item" :plan-id="planId" :removed="item.removed" />
    </article>
    <p v-else-if="error" class="review-error" role="alert">{{ error }}</p>
    <p v-else role="status">正在加载备忘检查详情…</p>
  </dialog>
</template>

<style scoped>
/* 短内容按原宽一半展示，长内容居中展开，窄屏保留边距。 */
.summary-dialog {
  width: max-content;
  min-width: min(410px, calc(100% - 40px));
  max-width: min(820px, calc(100% - 40px));
}
article h3 { margin: 1rem 0; overflow-wrap: anywhere; }
</style>
