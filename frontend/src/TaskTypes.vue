<script setup lang="ts">
import { computed, inject, nextTick, onMounted, ref } from 'vue'
import { api, ApiError } from './api'
import type { Category } from './types'

const props = defineProps<{ admin: boolean }>()
const can = inject<(key: string) => boolean>('can', () => false)

const categories = ref<Category[]>([])
const loading = ref(true), error = ref('')
const adding = ref<null | 'public' | 'personal'>(null)
const newPublicName = ref(''), newPersonalName = ref('')
const editingId = ref<number | null>(null), editDraft = ref('')
const editInput = ref<HTMLInputElement | null>(null)
const pendingDelete = ref<Category | null>(null)
const deleteCancel = ref<HTMLButtonElement | null>(null)
const deleting = ref(false)
const draggingId = ref<number | null>(null)
const dropTarget = ref<{ id: number; after: boolean } | null>(null)
const savingOrder = ref(false)
let editSaving = false

const publicTypes = computed(() => categories.value.filter(item => item.is_public))
const personalTypes = computed(() => categories.value.filter(item => !item.is_public))
const canCreatePublic = computed(() => props.admin && can('categories:create'))
const canCreatePersonal = computed(() => can('categories:create'))

function message(cause: unknown) {
  return cause instanceof ApiError ? cause.message : '操作失败，请重试。'
}
function canEditType(category: Category) {
  return can('categories:update') && (!category.is_public || props.admin)
}
function canDeleteType(category: Category) {
  return can('categories:delete') && (!category.is_public || props.admin)
}
async function reload() {
  categories.value = await api<Category[]>('/categories')
}
onMounted(async () => {
  try { await reload() }
  catch (cause) { error.value = message(cause) }
  finally { loading.value = false }
})
async function addType(isPublic: boolean) {
  const target = isPublic ? newPublicName : newPersonalName
  const name = target.value.trim()
  if (!name || adding.value) return
  error.value = ''
  adding.value = isPublic ? 'public' : 'personal'
  try {
    await api('/categories', 'POST', { name, is_public: isPublic })
    target.value = ''
    await reload()
  } catch (cause) { error.value = message(cause) }
  finally { adding.value = null }
}
function bindEditInput(element: unknown) {
  editInput.value = element instanceof HTMLInputElement ? element : null
}
function startEdit(category: Category) {
  if (!canEditType(category)) return
  error.value = ''
  editingId.value = category.id
  editDraft.value = category.name
  void nextTick(() => {
    editInput.value?.focus()
    editInput.value?.select()
  })
}
function cancelEdit() {
  editingId.value = null
  editDraft.value = ''
}
async function commitEdit(category: Category) {
  if (editingId.value !== category.id || editSaving) return
  const name = editDraft.value.trim()
  if (!name || name === category.name) { cancelEdit(); return }
  editingId.value = null
  editSaving = true
  error.value = ''
  try {
    await api(`/categories/${category.id}`, 'PATCH', { name })
    await reload()
  } catch (cause) { error.value = message(cause) }
  finally { editSaving = false }
}
function askDelete(category: Category) {
  if (!canDeleteType(category) || deleting.value) return
  error.value = ''
  pendingDelete.value = category
  void nextTick(() => deleteCancel.value?.focus())
}
function canDragType(category: Category) {
  return canEditType(category) && editingId.value !== category.id && !savingOrder.value && !deleting.value
}
function startDrag(event: DragEvent, category: Category) {
  if (!canDragType(category) || !event.dataTransfer) {
    event.preventDefault()
    return
  }
  draggingId.value = category.id
  event.dataTransfer.effectAllowed = 'move'
  event.dataTransfer.setData('text/plain', String(category.id))
}
function dragOver(event: DragEvent, category: Category) {
  const dragged = categories.value.find(item => item.id === draggingId.value)
  if (!dragged || dragged.id === category.id || dragged.is_public !== category.is_public) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  dropTarget.value = { id: category.id, after: event.clientX > rect.left + rect.width / 2 }
}
function endDrag() {
  draggingId.value = null
  dropTarget.value = null
}
async function moveCategory(dragged: Category, target: Category, after: boolean) {
  const publicItems = [...publicTypes.value]
  const personalItems = [...personalTypes.value]
  const section = dragged.is_public ? publicItems : personalItems
  const fromIndex = section.findIndex(item => item.id === dragged.id)
  const targetIndex = section.findIndex(item => item.id === target.id)
  if (fromIndex < 0 || targetIndex < 0) return
  section.splice(fromIndex, 1)
  const insertIndex = section.findIndex(item => item.id === target.id)
  section.splice(insertIndex + Number(after), 0, dragged)
  categories.value = dragged.is_public ? [...section, ...personalItems] : [...publicItems, ...section]
  savingOrder.value = true
  error.value = ''
  try {
    await api('/categories/order', 'PUT', { ids: section.map(item => item.id) })
  } catch (cause) {
    error.value = message(cause)
    try { await reload() } catch { /* 保留当前错误提示 */ }
  } finally { savingOrder.value = false }
}
function dropCategory(event: DragEvent, category: Category) {
  const dragged = categories.value.find(item => item.id === draggingId.value)
  if (!dragged || dragged.id === category.id || dragged.is_public !== category.is_public) {
    endDrag()
    return
  }
  event.preventDefault()
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const after = event.clientX > rect.left + rect.width / 2
  endDrag()
  void moveCategory(dragged, category, after)
}
function closeDelete() {
  if (deleting.value) return
  pendingDelete.value = null
  error.value = ''
}
async function confirmDelete() {
  const category = pendingDelete.value
  if (!category || deleting.value) return
  deleting.value = true
  error.value = ''
  try {
    await api(`/categories/${category.id}`, 'DELETE')
    pendingDelete.value = null
    await reload()
  } catch (cause) { error.value = message(cause) }
  finally { deleting.value = false }
}
</script>

<template>
  <section class="panel task-types-panel">
    <p class="task-types-intro">公共任务类型所有成员均可选择，由管理员维护；个人任务类型仅自己使用。修改或删除类型后，历史任务仍保留原名称。</p>
    <p v-if="error && !pendingDelete" class="message error" role="alert">{{ error }}</p>
    <p v-if="loading" role="status">正在加载任务类型…</p>
    <template v-else>
      <section class="task-type-section" aria-labelledby="public-types-title">
        <div class="type-section-head">
          <h2 id="public-types-title">公共类型</h2>
          <span class="type-count">{{ publicTypes.length }}</span>
          <span v-if="!admin" class="type-hint">仅管理员可维护</span>
        </div>
        <form v-if="canCreatePublic" class="inline-form type-add-form" @submit.prevent="addType(true)">
          <label>新增公共类型<input v-model="newPublicName" maxlength="100" required placeholder="例如：公共类型" /></label>
          <button class="primary-button" type="submit" :disabled="adding === 'public'">{{ adding === 'public' ? '新增中…' : '新增公共类型' }}</button>
        </form>
        <div v-if="publicTypes.length" class="type-tag-list" role="list" aria-label="公共类型">
          <div v-for="category in publicTypes" :key="category.id" class="type-tag" role="listitem" :draggable="canDragType(category)" :class="{ dragging: draggingId === category.id, 'drop-before': dropTarget?.id === category.id && !dropTarget.after && draggingId !== category.id, 'drop-after': dropTarget?.id === category.id && dropTarget.after && draggingId !== category.id }" @dragstart="startDrag($event, category)" @dragover="dragOver($event, category)" @drop="dropCategory($event, category)" @dragend="endDrag">
            <template v-if="editingId === category.id">
              <input :ref="bindEditInput" v-model="editDraft" class="type-tag-input" :aria-label="`修改任务类型 ${category.name}`" maxlength="100" @keydown.enter.prevent="commitEdit(category)" @keydown.esc.prevent="cancelEdit" @blur="commitEdit(category)" />
            </template>
            <template v-else>
              <button v-if="canEditType(category)" type="button" class="type-tag-name" title="点击修改" :draggable="canDragType(category)" @click="startEdit(category)">{{ category.name }}</button>
              <span v-else class="type-tag-name">{{ category.name }}</span>
              <button v-if="canDeleteType(category)" type="button" class="type-tag-remove" :aria-label="`删除任务类型 ${category.name}`" title="删除" @click="askDelete(category)">×</button>
            </template>
          </div>
        </div>
        <div v-else class="empty">还没有公共任务类型。</div>
      </section>
      <section class="task-type-section" aria-labelledby="personal-types-title">
        <div class="type-section-head">
          <h2 id="personal-types-title">个人类型</h2>
          <span class="type-count">{{ personalTypes.length }}</span>
        </div>
        <form v-if="canCreatePersonal" class="inline-form type-add-form" @submit.prevent="addType(false)">
          <label>新增任务类型<input v-model="newPersonalName" maxlength="100" required placeholder="例如：产品开发" /></label>
          <button class="primary-button" type="submit" :disabled="adding === 'personal'">{{ adding === 'personal' ? '新增中…' : '新增个人类型' }}</button>
        </form>
        <div v-if="personalTypes.length" class="type-tag-list" role="list" aria-label="个人类型">
          <div v-for="category in personalTypes" :key="category.id" class="type-tag" role="listitem" :draggable="canDragType(category)" :class="{ dragging: draggingId === category.id, 'drop-before': dropTarget?.id === category.id && !dropTarget.after && draggingId !== category.id, 'drop-after': dropTarget?.id === category.id && dropTarget.after && draggingId !== category.id }" @dragstart="startDrag($event, category)" @dragover="dragOver($event, category)" @drop="dropCategory($event, category)" @dragend="endDrag">
            <template v-if="editingId === category.id">
              <input :ref="bindEditInput" v-model="editDraft" class="type-tag-input" :aria-label="`修改任务类型 ${category.name}`" maxlength="100" @keydown.enter.prevent="commitEdit(category)" @keydown.esc.prevent="cancelEdit" @blur="commitEdit(category)" />
            </template>
            <template v-else>
              <button v-if="canEditType(category)" type="button" class="type-tag-name" title="点击修改" :draggable="canDragType(category)" @click="startEdit(category)">{{ category.name }}</button>
              <span v-else class="type-tag-name">{{ category.name }}</span>
              <button v-if="canDeleteType(category)" type="button" class="type-tag-remove" :aria-label="`删除任务类型 ${category.name}`" title="删除" @click="askDelete(category)">×</button>
            </template>
          </div>
        </div>
        <div v-else class="empty">还没有个人任务类型，可在上方新增。</div>
      </section>
    </template>
  </section>
  <Teleport to="body">
    <div v-if="pendingDelete" class="modal-scrim" @click.self="closeDelete" @keydown.esc="closeDelete">
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="delete-type-title">
        <h2 id="delete-type-title">删除任务类型？</h2>
        <p>确认删除{{ pendingDelete.is_public ? '公共' : '个人' }}任务类型「{{ pendingDelete.name }}」？已有任务仍保留原名称。</p>
        <p v-if="error" class="message error" role="alert">{{ error }}</p>
        <div class="modal-actions">
          <button ref="deleteCancel" class="secondary-button" type="button" :disabled="deleting" @click="closeDelete">取消</button>
          <button class="primary-button danger" type="button" :disabled="deleting" @click="confirmDelete">{{ deleting ? '删除中…' : '确认删除' }}</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.task-types-panel { gap: 24px; }
.task-types-intro { color: #333; }
.task-type-section { display: grid; gap: 14px; }
.task-type-section + .task-type-section { border-top: 2px solid #000; padding-top: 20px; }
.type-section-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.type-section-head h2 { margin: 0; font-size: 18px; }
.type-count { display: inline-grid; place-items: center; min-width: 24px; padding: 2px 7px; border: 2px solid #000; background: #00d9ff; font-size: 12px; font-weight: 900; }
.type-hint { margin-left: auto; font-size: 11px; font-weight: 700; color: #555; }
.type-add-form { align-items: end; }
.type-tag-list { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.type-tag { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; min-height: 34px; padding: 4px 5px 4px 11px; border: 2px solid #000; background: #ccff00; box-shadow: 2px 2px 0 #000; }
.type-tag[draggable="true"] { cursor: grab; }
.type-tag.dragging { opacity: .45; cursor: grabbing; }
.type-tag.drop-before { box-shadow: -6px 2px 0 #ff006e; }
.type-tag.drop-after { box-shadow: 6px 2px 0 #ff006e; }
.type-tag-name { border: 0; padding: 2px 0; background: transparent; font-size: 13px; font-weight: 900; overflow-wrap: anywhere; text-align: left; }
button.type-tag-name:hover { text-decoration: underline; }
.type-tag-input { width: 160px; max-width: 100%; padding: 3px 6px; border-width: 1px; font-size: 13px; font-weight: 900; }
.type-tag-remove { display: inline-grid; place-items: center; width: 22px; height: 22px; padding: 0; border: 1px solid #000; background: #fff; font-size: 15px; font-weight: 900; line-height: 1; }
.type-tag-remove:hover { background: #ff006e; color: #fff; }
@media (max-width: 480px) {
  .type-tag-input { width: 120px; }
  .type-hint { margin-left: 0; }
}
</style>
