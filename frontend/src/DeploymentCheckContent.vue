<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue'
import { deploymentMemoNotes } from './deploymentMemoNotes'
import type { DeploymentCheckItem } from './types'

const props = defineProps<{ item: DeploymentCheckItem; planId: number; removed: boolean }>()
const notes = computed(() => deploymentMemoNotes(props.item.notes))
const ReviewCode = defineAsyncComponent(() => import('./ReviewCode.vue'))

function attachmentUrl(id: number) {
  return `${import.meta.env.BASE_URL}api/deployments/plans/${props.planId}/checklist/${props.item.id}/attachments/${id}`
}
</script>

<template>
  <div class="check-item-meta">
    <small class="check-item-author" :title="item.author">创建人 {{ item.author }}</small>
    <small>{{ removed ? '本次已移除' : item.done ? '已完成' : '待检查' }}</small>
    <small>{{ item.dispatched ? '已派发' : '未派发' }}</small>
  </div>
  <small v-if="item.source_version" class="check-item-source">来源版本 {{ item.source_version }}</small>
  <div class="check-item-notes">
    <template v-for="(block, index) in notes" :key="index">
      <ReviewCode v-if="block.language" :source="block.source" :language="block.language" />
      <p v-else>{{ block.source }}</p>
    </template>
  </div>
  <ul v-if="item.attachments?.length" class="check-item-attachments" aria-label="备忘附件">
    <li v-for="file in item.attachments" :key="file.id"><a :href="attachmentUrl(file.id)">{{ file.name }}</a></li>
  </ul>
</template>

<style scoped>
.check-item-meta { display: flex; gap: .75rem; align-items: baseline; white-space: nowrap; margin-top: .25rem; }
.check-item-author { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.check-item-source { display: block; margin-top: .25rem; }
.check-item-notes { display: grid; gap: .75rem; margin-top: .75rem; }
.check-item-notes p { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.check-item-notes :deep(pre) { white-space: pre; overflow-wrap: normal; }
.check-item-attachments { display: grid; gap: .35rem; padding-inline-start: 1.25rem; overflow-wrap: anywhere; }
</style>
