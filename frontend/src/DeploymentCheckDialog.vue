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
      <h3>{{ item.title }}</h3>
      <p>{{ item.project_name }} · {{ item.site_name }} · {{ item.version_number }}</p>
      <DeploymentCheckContent :item="item" :plan-id="planId" :removed="item.removed" />
    </article>
    <p v-else-if="error" class="review-error" role="alert">{{ error }}</p>
    <p v-else role="status">正在加载备忘检查详情…</p>
  </dialog>
</template>

<style scoped>
article h3 { overflow-wrap: anywhere; }
article p { margin-block: .35rem; }
</style>
