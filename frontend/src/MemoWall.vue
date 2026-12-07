<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Animate, App, Box, DragEvent, PointerEvent, Rect, Text } from 'leafer-game'
import { EditorEvent } from '@leafer-in/editor'
import '@leafer-in/resize'
import '@leafer-in/viewport'
import '@leafer-in/view'
import { api } from './api'
import MemoColorPicker from './MemoColorPicker.vue'
import { lightPaper, memoColor, memoSwatches } from './memoColors'

const props = defineProps<{
  target?: number
  notificationPermission: NotificationPermission | 'unsupported'
}>()
defineEmits<{ enableNotifications: [] }>()

interface Position { x: number; y: number; scale: number; rotation: number }
interface Memo extends Position {
  id: number; content: string; color: string; remind_at: string | null; confirmed_at: string | null
}
interface Card {
  box: Box; paper: Box; rules: Rect[]; text: Text; footer: Text; halo: Rect
  reminderMotion?: { mode: 'bounce' | 'pulse'; animation: Animate }
}

const WIDTH = 216, HEIGHT = 180
const reminderUnits = { hour: 3600_000, day: 24 * 3600_000, week: 7 * 24 * 3600_000 }
interface MemoDraft {
  content: string
  color: string
  reminderEnabled: boolean
  reminderMode: 'relative' | 'exact'
  reminderAmount: number | ''
  reminderUnit: keyof typeof reminderUnits
  reminderDate: string
}
const board = ref<HTMLElement>(), dialog = ref<HTMLDialogElement>()
const menuElement = ref<HTMLElement>()
const menu = ref<{ id: number; x: number; y: number }>()
const notes = ref<Memo[]>([]), selectedId = ref<number>(), editingId = ref<number>()
const selected = computed(() => notes.value.find(note => note.id === selectedId.value))
const draft = ref<MemoDraft>(newDraft())
const loading = ref(true), busy = ref(false), error = ref('')
const now = ref(Date.now())
const due = (note: Memo) => !!note.remind_at && !note.confirmed_at && Date.parse(note.remind_at) <= now.value
const pending = computed(() => notes.value.filter(due))
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
let app: App | undefined
let timer: number
const cards = new Map<number, Card>()

function reminderInput(value: string | null) {
  return value ? new Date(Date.parse(value) + 8 * 3600_000).toISOString().slice(0, 16) : ''
}

function showError(cause: unknown) { error.value = (cause as Error).message }
function assign(note: Memo) {
  const row = notes.value.find(item => item.id === note.id)
  if (row) Object.assign(row, note)
  else notes.value.push(note)
}

function focus(id: number) {
  const card = cards.get(id)
  if (!app || !card) return
  app.tree.zoom(card.box, 55)
  // 聚焦时最高保持原始字号，避免单张标签占满整张墙。
  if ((app.tree.zoomLayer.scaleX ?? 1) > 1) app.tree.zoom(1)
  app.editor.select(card.box)
}

function syncReminderMotion(card: Card, overdue: boolean) {
  const mode = overdue ? (reducedMotion.matches ? 'pulse' : 'bounce') : undefined
  if (card.reminderMotion?.mode === mode) return

  card.reminderMotion?.animation.destroy()
  card.reminderMotion = undefined
  card.paper.set({ x: 0, y: 0, rotation: 0 })
  card.halo.set({ visible: mode === 'pulse', opacity: .25 })
  if (!mode) return

  // 到期只驱动纸张或外圈，编辑框与持久化的标签坐标继续由外层控制。
  const animation = mode === 'pulse'
    ? new Animate(card.halo, [{ opacity: .25 }, { opacity: 1 }, { opacity: .25 }],
      { duration: 1.5, loop: true, autoplay: false })
    : new Animate(card.paper, [
      { style: { x: 0, y: 0, rotation: 0 } },
      { style: { x: -4, y: -13, rotation: -4 }, duration: .24, easing: 'ease-out' },
      { style: { x: 4, y: -8, rotation: 3.5 }, duration: .26 },
      { style: { x: -2, y: -3, rotation: -2 }, duration: .23 },
      { style: { x: 0, y: 0, rotation: 0 }, duration: .27 },
      { style: { x: 0, y: 0, rotation: 0 }, duration: .35 },
    ], { loop: true, autoplay: false })
  card.reminderMotion = { mode, animation }
  animation.play()
}

function syncCards() {
  if (!app) return
  for (const [id, card] of cards) {
    if (notes.value.some(note => note.id === id)) continue
    if (app.editor.element === card.box) app.editor.cancel()
    card.reminderMotion?.animation.destroy()
    card.box.destroy()
    cards.delete(id)
  }
  for (const note of notes.value) {
    let card = cards.get(note.id)
    if (!card) {
      const box = new Box({ width: WIDTH, height: HEIGHT, fill: 'transparent', editable: true, hitChildren: false, lockRatio: true })
      const paper = new Box({ width: WIDTH, height: HEIGHT, cornerRadius: 2,
        shadow: { x: 2, y: 8, blur: 14, color: '#35302035' }, origin: 'center' })
      const rules = Array.from({ length: 5 }, (_, index) =>
        new Rect({ x: 14, y: 50 + 24 * index, width: WIDTH - 28, height: 1 }))
      // 胶带和横线与纸张一起移动，外层标签仍承担选中及变换。
      const tape = (x: number, rotation: number) => new Rect({ x, y: 8, width: 64, height: 20,
        origin: 'center', rotation, fill: '#f0dfaaad', stroke: '#d1b97428', strokeWidth: 1 })
      const text = new Text({ x: 14, y: 29, width: WIDTH - 28, height: 118, fontSize: 16,
        fontWeight: 600, lineHeight: 24, fontFamily: 'system-ui', textOverflow: 'ellipsis', textWrap: 'break' })
      const footer = new Text({ x: 14, y: 156, fontSize: 12, fontFamily: 'system-ui' })
      paper.add([...rules, text, footer, tape(-13, -32), tape(WIDTH - 51, 32)])
      const halo = new Rect({ x: -5, y: -5, width: WIDTH + 10, height: HEIGHT + 10,
        cornerRadius: 5, strokeWidth: 5, strokeAlign: 'outside', visible: false, hittable: false })
      box.add([halo, paper])
      box.on(PointerEvent.DOUBLE_TAP, () => openEditor(notes.value.find(item => item.id === note.id)))
      box.on(PointerEvent.MENU, (event: PointerEvent) => openMenu(note.id, box, event))
      app.tree.add(box)
      card = { box, paper, rules, text, footer, halo }
      cards.set(note.id, card)
    }
    const color = memoColor(note.color)
    const light = lightPaper(color)
    const overdue = due(note)
    card.paper.fill = color
    card.paper.stroke = overdue ? (light ? '#a13b32' : '#ffc8ac') : undefined
    card.paper.strokeWidth = overdue ? 2 : 0
    card.rules.forEach(rule => { rule.fill = light ? '#5d3c472a' : '#fff5e943' })
    card.text.fill = light ? '#231e20' : '#fff9ef'
    card.text.text = note.content
    card.footer.text = overdue ? '●  已到期 · 待确认' : note.confirmed_at ? '✓  已确认'
      : note.remind_at ? clock.format(new Date(note.remind_at)) : ''
    card.footer.fill = overdue ? (light ? '#7f241e' : '#ffc8ac') : card.text.fill
    card.halo.stroke = light ? '#bd4c39' : '#db845d'
    syncReminderMotion(card, overdue)
  }
}

function renderPosition(note: Memo) {
  cards.get(note.id)?.box.set({
    x: note.x, y: note.y, rotation: note.rotation, scaleX: note.scale, scaleY: note.scale,
  })
}
function newDraft(note?: Memo): MemoDraft {
  return {
    content: note?.content ?? '',
    color: note ? memoColor(note.color) : memoSwatches[notes.value.length % memoSwatches.length]![0],
    reminderEnabled: !note || !!note.remind_at,
    // 编辑已有提醒时展示原定时间，单独修改文字或颜色不会重算提醒。
    reminderMode: note?.remind_at ? 'exact' : 'relative',
    reminderAmount: 1,
    reminderUnit: 'day',
    reminderDate: reminderInput(note?.remind_at ?? null),
  }
}

function openEditor(note?: Memo) {
  if (busy.value || dialog.value?.open) return
  error.value = ''
  editingId.value = note?.id
  draft.value = newDraft(note)
  dialog.value?.showModal()
}

async function request(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await action() }
  catch (cause) { showError(cause) }
  finally { busy.value = false }
}

function saveNote() {
  const original = notes.value.find(note => note.id === editingId.value)
  const value = draft.value
  let remind_at: string | null = null
  if (value.reminderEnabled) {
    if (value.reminderMode === 'relative') {
      const amount = Number(value.reminderAmount)
      if (!Number.isInteger(amount) || amount < 1 || amount > 9999) {
        error.value = '请输入 1 到 9999 之间的整数。'
        return
      }
      // 相对时间以保存时刻为起点，一天为 24 小时，一周为七天。
      remind_at = new Date(Date.now() + amount * reminderUnits[value.reminderUnit]).toISOString()
    } else {
      const exactTime = new Date(`${value.reminderDate}:00+08:00`)
      if (!Number.isFinite(exactTime.getTime())) {
        error.value = '请选择有效的提醒日期和时间。'
        return
      }
      remind_at = original && value.reminderDate === reminderInput(original.remind_at)
        ? original.remind_at : exactTime.toISOString()
    }
  }
  const content = { content: value.content.trim(), color: value.color, remind_at }
  if (!content.content) return
  void request(async () => {
    const columns = boardColumns()
    let slot = 0
    let point = gridPoint(slot, columns)
    // 新标签错开已有标签，保留轻微倾斜的纸条效果。
    while (notes.value.some(note => Math.abs(note.x - point.x) < WIDTH && Math.abs(note.y - point.y) < HEIGHT)) {
      point = gridPoint(++slot, columns)
    }
    const note = original
      ? await api<Memo>(`/memos/${original.id}`, 'PUT', content)
      : await api<Memo>('/memos', 'POST', { ...content, ...point, scale: 1, rotation: Math.round(Math.random() * 14 - 7) })
    assign(note)
    syncCards()
    renderPosition(note)
    dialog.value?.close()
    if (!original) focus(note.id)
  })
}

function persistPositions(updates: (Position & { id: number })[], fit = false) {
  void request(async () => {
    try {
      await api('/memos/layout', 'PATCH', { positions: updates })
      for (const position of updates) {
        const note = notes.value.find(item => item.id === position.id)
        if (!note) continue
        Object.assign(note, position)
        renderPosition(note)
      }
      if (fit) fitBoard()
    } catch (cause) {
      notes.value.forEach(renderPosition)
      throw cause
    }
  })
}

function fitBoard() {
  if (!app || !notes.value.length) return
  app.tree.zoom('fit', 42)
  if ((app.tree.zoomLayer.scaleX ?? 1) > 1) app.tree.zoom(1)
}

function boardColumns() {
  return Math.max(1, Math.floor(((board.value?.clientWidth ?? 800) - 56) / 248))
}

function gridPoint(index: number, columns: number) {
  return { x: 32 + index % columns * 248, y: 32 + Math.floor(index / columns) * 210 }
}

function tidy() {
  const columns = boardColumns()
  persistPositions(notes.value.map((note, index) => ({
    id: note.id, ...gridPoint(index, columns), scale: 1, rotation: 0,
  })), true)
}

function saveTransform() {
  const note = selected.value
  const box = note && cards.get(note.id)?.box
  if (!note || !box) return
  if (busy.value) { renderPosition(note); return }
  const scale = Math.max(.25, Math.min(4, box.scaleX ?? 1))
  const x = Math.max(-100000, Math.min(100000, box.x ?? 0))
  const y = Math.max(-100000, Math.min(100000, box.y ?? 0))
  const rotation = (((box.rotation ?? 0) + 180) % 360 + 360) % 360 - 180
  if (note.x === x && note.y === y && note.scale === scale && note.rotation === rotation) return
  persistPositions([{ id: note.id, x, y, scale, rotation }])
}

function confirm(note: Memo) {
  void request(async () => assign(await api<Memo>(`/memos/${note.id}/confirm`, 'POST')))
}
function remove(id: number) {
  void request(async () => {
    await api(`/memos/${id}`, 'DELETE')
    notes.value = notes.value.filter(note => note.id !== id)
    if (dialog.value?.open && editingId.value === id) dialog.value.close()
  })
}

function removeFromEditor() {
  if (editingId.value !== undefined && window.confirm('删除这张备忘标签及对应提醒？')) {
    remove(editingId.value)
  }
}

function openMenu(id: number, box: Box, event: PointerEvent) {
  if (!app || !board.value || busy.value || dialog.value?.open) return
  app.editor.select(box)
  const { clientWidth, clientHeight } = board.value
  menu.value = { id, x: Math.max(4, Math.min(event.x, clientWidth - 146)),
    y: Math.max(4, Math.min(event.y, clientHeight - 88)) }
  void nextTick(() => menuElement.value?.querySelector('button')?.focus())
}

function closeMenuOutside(event: Event) {
  if (menu.value && event.target instanceof Node && !menuElement.value?.contains(event.target)) {
    menu.value = undefined
  }
}

function menuAction(action: 'edit' | 'delete') {
  const id = menu.value?.id
  menu.value = undefined
  board.value?.focus({ preventScroll: true })
  const note = notes.value.find(item => item.id === id)
  if (!note) return
  if (action === 'edit') openEditor(note)
  else remove(note.id)
}

function useHistory(direction: 'undo' | 'redo') {
  menu.value = undefined
  void request(async () => {
    const wasEmpty = !notes.value.length
    notes.value = await api<Memo[]>(`/memos/history/${direction}`, 'POST')
    syncCards()
    notes.value.forEach(renderPosition)
    if (wasEmpty) fitBoard()
  })
}

function handleShortcut(event: KeyboardEvent) {
  if (event.key === 'Escape' && menu.value) {
    menu.value = undefined
    board.value?.focus({ preventScroll: true })
    return
  }
  const target = event.target
  // 编辑框和其他输入控件保留浏览器自身的文字编辑快捷键。
  if (event.defaultPrevented || event.isComposing || dialog.value?.open ||
      (target instanceof HTMLElement && (target.isContentEditable || target.closest('input, textarea, select')))) return
  if (event.altKey) return
  const command = event.ctrlKey || event.metaKey
  const key = event.key.toLowerCase()
  if (command && (key === 'z' || key === 'y')) {
    event.preventDefault()
    if (!event.repeat && !loading.value) useHistory(key === 'y' || event.shiftKey ? 'redo' : 'undo')
  } else if (!command && !event.shiftKey && (key === 'delete' || key === 'backspace') && selected.value) {
    event.preventDefault()
    if (!event.repeat && !busy.value) {
      menu.value = undefined
      remove(selected.value.id)
    }
  }
}

async function loadNotes() {
  loading.value = true
  error.value = ''
  try {
    notes.value = await api<Memo[]>('/memos')
    syncCards()
    notes.value.forEach(renderPosition)
    if (props.target && cards.has(props.target)) focus(props.target)
    else fitBoard()
  } catch (cause) { showError(cause) }
  finally { loading.value = false }
}
onMounted(() => {
  if (!board.value) return
  app = new App({ view: board.value, tree: { type: 'viewport' }, pointer: { preventDefaultMenu: true }, move: { drag: 'auto' },
    zoom: { min: .08, max: 4 },
    editor: { multiple: false, boxSelect: false, skewable: false, flipable: false, editSize: 'scale', stroke: '#426656',
      circle: { width: 16, height: 16, cornerRadius: 8, fill: '#d9eadf' }, circleDirection: 'top', circleMargin: 12 } })
  app.editor.on(EditorEvent.SELECT, () => {
    selectedId.value = [...cards].find(([, card]) => card.box === app?.editor.element)?.[0]
  })
  app.editor.on(DragEvent.END, saveTransform)
  timer = window.setInterval(() => { now.value = Date.now() }, 1000)
  reducedMotion.addEventListener('change', syncCards)
  window.addEventListener('keydown', handleShortcut)
  window.addEventListener('pointerdown', closeMenuOutside, true)
  void loadNotes()
})
onBeforeUnmount(() => {
  window.clearInterval(timer)
  reducedMotion.removeEventListener('change', syncCards)
  window.removeEventListener('keydown', handleShortcut)
  window.removeEventListener('pointerdown', closeMenuOutside, true)
  for (const card of cards.values()) card.reminderMotion?.animation.destroy()
  app?.destroy()
  app = undefined
})
watch(() => props.target, id => { if (id) focus(id) })
watch([notes, () => pending.value.map(note => note.id).join(',')], syncCards, { deep: true })
</script>

<template>
  <section class="memo-wall" aria-label="个人标签墙">
    <header class="memo-header">
      <div>
        <h2>我的标签墙</h2>
        <p>{{ notes.length }} 张标签 <span v-if="pending.length" class="memo-due">· {{ pending.length }} 张待确认</span></p>
      </div>
      <div class="memo-actions">
        <button v-if="notificationPermission === 'default'" type="button" @click="$emit('enableNotifications')">开启桌面通知</button>
        <button type="button" :disabled="busy || !notes.length" @click="tidy">一键整理</button>
        <button type="button" class="memo-primary" :disabled="loading || busy" @click="openEditor()">＋ 新建标签</button>
      </div>
    </header>
    <div v-if="pending.length" class="memo-pending" aria-label="待确认提醒">
      <button v-for="note in pending" :key="note.id" type="button" @click="focus(note.id)">● {{ note.content.slice(0, 24) }}</button>
    </div>
    <div class="memo-frame">
      <div ref="board" class="memo-canvas" tabindex="0" aria-label="可缩放和平移的备忘画布" @contextmenu.prevent></div>
      <div v-if="menu" ref="menuElement" class="memo-context" role="group" aria-label="便签右键菜单"
        :style="{ left: menu.x + 'px', top: menu.y + 'px' }" @contextmenu.prevent>
        <button type="button" @click="menuAction('edit')">编辑便签</button>
        <button type="button" class="memo-context-delete" @click="menuAction('delete')">删除便签</button>
      </div>
      <div v-if="loading || !notes.length" class="memo-empty">
        <strong>{{ loading ? '正在加载标签…' : error ? '标签墙加载失败' : '给待办留张纸条' }}</strong>
        <p v-if="!loading && !error">记下一件事，或设个时间提醒自己。</p>
        <button v-if="!loading && error" type="button" @click="loadNotes">重新加载</button>
      </div>
      <div class="memo-zoom">
        <button type="button" aria-label="缩小画布" @click="app?.tree.zoom('out')">−</button>
        <button type="button" @click="fitBoard">适应画布</button>
        <button type="button" aria-label="放大画布" @click="app?.tree.zoom('in')">＋</button>
      </div>
    </div>
    <footer class="memo-footer">
      <p>拖动空白处平移 · Ctrl / ⌘ + 滚轮缩放 · 拖拽四角缩放标签、顶部圆点旋转 · 右键操作 · Delete / Backspace 删除所选 · Ctrl / ⌘ + Z 撤销、Y 重做</p>
      <div v-if="selected" class="memo-actions">
        <button type="button" :disabled="busy" @click="openEditor(selected)">编辑标签</button>
        <button v-if="due(selected)" class="memo-primary" type="button" :disabled="busy" @click="confirm(selected)">确认提醒</button>
      </div>
    </footer>
    <p v-if="error" class="memo-error" role="alert">{{ error }}</p>

    <dialog ref="dialog" class="memo-dialog" aria-labelledby="memo-editor-title" @cancel="error = ''">
      <form @submit.prevent="saveNote">
        <h3 id="memo-editor-title">{{ editingId === undefined ? '新建标签' : '编辑标签' }}</h3>
        <label>备忘内容<textarea v-model="draft.content" autofocus required maxlength="2000" rows="3" placeholder="写下要记住的事…"></textarea></label>
        <MemoColorPicker v-model="draft.color" />
        <fieldset class="memo-reminder">
          <legend>提醒时间</legend>
          <label class="memo-reminder-enable"><input v-model="draft.reminderEnabled" type="checkbox" />开启提醒</label>
          <template v-if="draft.reminderEnabled">
            <div class="memo-reminder-modes">
              <label><input v-model="draft.reminderMode" type="radio" name="memo-reminder-mode" value="relative" />一段时间后</label>
              <label><input v-model="draft.reminderMode" type="radio" name="memo-reminder-mode" value="exact" />指定日期和时间</label>
            </div>
            <div v-if="draft.reminderMode === 'relative'" class="memo-reminder-relative">
              <input v-model.number="draft.reminderAmount" aria-label="提醒间隔" type="number"
                required min="1" max="9999" step="1" />
              <select v-model="draft.reminderUnit" aria-label="提醒单位">
                <option value="hour">小时</option><option value="day">天</option><option value="week">周</option>
              </select>
              <span>后提醒</span>
            </div>
            <label v-else>提醒时间（北京时间）<input v-model="draft.reminderDate" type="datetime-local" max="9999-12-31T23:59" required /></label>
          </template>
        </fieldset>
        <p v-if="error" class="memo-error" role="alert">{{ error }}</p>
        <div class="memo-actions">
          <button v-if="editingId !== undefined" class="memo-delete" type="button" :disabled="busy" @click="removeFromEditor">删除标签</button>
          <button type="button" :disabled="busy" @click="dialog?.close()">取消</button>
          <button class="memo-primary" type="submit" :disabled="busy || !draft.content.trim()">保存标签</button>
        </div>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.memo-wall { --ink: #262e26; --paper: #fcfbf6; --line: #dbdfd1; color: var(--ink); background: var(--paper); border: 1px solid var(--line); border-radius: 18px; overflow: hidden; }
.memo-header, .memo-footer { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; padding: 16px 22px; }
.memo-header h2 { margin: 0 0 4px; font-size: 24px; letter-spacing: -.035em; }
.memo-header p, .memo-footer p, .memo-empty p { margin: 0; color: #566052; font-size: 13px; }
.memo-due, .memo-error { color: #953b31; }
.memo-wall button { min-height: 36px; padding: 6px 12px; border: 1px solid var(--line); border-radius: 8px; background: #fffefa; color: var(--ink); font-weight: 600; cursor: pointer; }
.memo-wall button:hover:not(:disabled) { border-color: #688373; }
.memo-wall button:disabled { opacity: .55; cursor: default; }
.memo-wall .memo-primary { background: #315949; border-color: #315949; color: white; }
.memo-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.memo-pending { display: flex; gap: 8px; padding: 0 22px 12px; overflow: auto; }
.memo-pending button { color: #8f3b32; background: #fbece3; white-space: nowrap; }
.memo-frame { position: relative; min-height: 440px; height: min(53vh, 760px); isolation: isolate; border-block: 1px solid var(--line); background: radial-gradient(circle at 1px 1px, #bbc7b8 1px, transparent 1.2px) 8px 8px / 20px 20px, #eef1e8; }
.memo-canvas { position: absolute; inset: 0; touch-action: none; }
.memo-empty { position: absolute; top: 50%; left: 50%; width: min(83%, 390px); transform: translate(-50%, -50%); text-align: center; background: #f8faf3; border: 1px dashed #9fad99; border-radius: 16px; padding: 36px 24px; }
.memo-empty strong { display: block; margin-bottom: 5px; font-size: 21px; }
.memo-zoom { position: absolute; bottom: 14px; right: 14px; display: flex; gap: 3px; padding: 4px; border-radius: 11px; background: #fcfbf6; box-shadow: 0 2px 8px #35473524; }
.memo-error { margin: 8px 22px; }
.memo-context { position: absolute; z-index: 2; width: 140px; padding: 4px; display: grid; gap: 2px; border: 1px solid var(--line); border-radius: 10px; background: #fffefa; box-shadow: 0 6px 18px #273d302d; }
.memo-context button { text-align: left; border-color: transparent; }
.memo-context .memo-context-delete { color: #953b31; }
.memo-dialog { width: min(440px, calc(100% - 28px)); max-height: calc(100% - 24px); padding: 23px; border: 1px solid var(--line); border-radius: 16px; background: var(--paper); color: var(--ink); box-shadow: 0 18px 55px #263d303a; }
.memo-dialog::backdrop { background: #27372d66; }
.memo-dialog form, .memo-dialog label { display: grid; gap: 9px; }
.memo-dialog form { gap: 15px; }
.memo-dialog h3 { margin: 0; font-size: 21px; }
.memo-dialog :is(textarea, input, select) { width: 100%; border: 1px solid #b9c3b6; border-radius: 8px; padding: 8px 10px; background: #fffefa; color: var(--ink); }
.memo-reminder { display: grid; gap: 9px; padding: 0; margin: 0; border: 0; min-width: 0; }
.memo-reminder legend { padding: 0; margin-bottom: 6px; }
.memo-reminder-modes, .memo-dialog .memo-reminder-enable, .memo-dialog .memo-reminder-modes label {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px;
}
.memo-reminder-modes { column-gap: 15px; }
.memo-reminder input:is([type="radio"], [type="checkbox"]) { width: auto; margin: 0; accent-color: #315949; }
.memo-reminder-relative { display: grid; grid-template-columns: minmax(56px, 1fr) minmax(68px, 1fr) auto; align-items: center; gap: 8px; }
.memo-reminder-relative :is(input, select) { min-width: 0; box-sizing: border-box; }
.memo-dialog .memo-actions { justify-content: flex-end; }
.memo-dialog .memo-delete { margin-right: auto; color: #953b31; }
@media (max-width: 640px) { .memo-header, .memo-footer { padding-inline: 12px; } .memo-frame { min-height: 340px; } }
</style>
