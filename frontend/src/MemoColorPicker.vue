<script setup lang="ts">
import { ref } from 'vue'
import { colorChannels, colorFromHex, colorFromRgb, lightPaper, memoSwatches, moreMemoColors } from './memoColors'

const model = defineModel<string>({ required: true })
const picker = ref<HTMLDialogElement>()
const preview = ref('')
const hex = ref('')
const rgb = ref<string[]>([])
const invalid = ref(false)

function choose(color: string) {
  preview.value = color
  hex.value = color.toUpperCase()
  rgb.value = colorChannels(color).map(String)
  invalid.value = false
}
function openPicker() {
  choose(model.value)
  picker.value?.showModal()
}
function editHex() {
  const color = colorFromHex(hex.value)
  invalid.value = color === null
  if (!color) return
  preview.value = color
  rgb.value = colorChannels(color).map(String)
}
function editRgb() {
  const color = colorFromRgb(rgb.value)
  invalid.value = color === null
  if (!color) return
  preview.value = color
  hex.value = color.toUpperCase()
}
function apply() {
  if (invalid.value) return
  model.value = preview.value
  picker.value?.close()
}
</script>

<template>
  <fieldset class="memo-colors">
    <legend>标签颜色</legend>
    <div class="memo-swatches">
      <button v-for="[color, label] in memoSwatches" :key="color" type="button" class="memo-swatch"
        :style="{ backgroundColor: color, color: lightPaper(color) ? '#26362a' : '#fff' }"
        :aria-label="label" :title="label" :aria-pressed="model === color"
        @click="model = color"><span v-if="model === color" aria-hidden="true">✓</span></button>
    </div>
    <div class="memo-current">
      <span class="memo-color-chip" :style="{ backgroundColor: model }"></span>
      <span>当前 {{ model.toUpperCase() }}</span>
      <button type="button" class="memo-more" @click="openPicker">更多颜色</button>
    </div>

    <dialog ref="picker" class="memo-picker" aria-label="更多颜色">
      <h3>更多颜色</h3>
      <div class="memo-swatches">
        <button v-for="color in moreMemoColors" :key="color" type="button" class="memo-swatch"
          :style="{ backgroundColor: color, color: lightPaper(color) ? '#26362a' : '#fff' }"
          :aria-label="color" :title="color" :aria-pressed="preview === color"
          @click="choose(color)"><span v-if="preview === color" aria-hidden="true">✓</span></button>
      </div>
      <div class="memo-custom">
        <label>取色
          <input type="color" :value="preview" @input="choose(($event.target as HTMLInputElement).value)" />
        </label>
        <label>十六进制
          <input v-model="hex" type="text" maxlength="7" autocomplete="off" spellcheck="false" @input="editHex" @keydown.enter.prevent="apply" />
        </label>
      </div>
      <div class="memo-rgb">
        <label v-for="(channel, index) in ['R', 'G', 'B']" :key="channel">{{ channel }}
          <input v-model="rgb[index]" type="text" inputmode="numeric" maxlength="3" @input="editRgb" @keydown.enter.prevent="apply" />
        </label>
      </div>
      <p v-if="invalid" class="memo-color-error" role="alert">请输入有效的十六进制颜色，或 0 到 255 的 RGB 数值。</p>
      <div class="memo-picker-actions">
        <button type="button" @click="picker?.close()">取消</button>
        <button type="button" class="memo-apply-color" :disabled="invalid" @click="apply">使用此颜色</button>
      </div>
    </dialog>
  </fieldset>
</template>

<style scoped>
.memo-colors { padding: 0; margin: 0; border: 0; min-width: 0; }
.memo-colors legend { padding: 0; margin-bottom: 8px; }
.memo-swatches { display: grid; grid-template-columns: repeat(8, minmax(0, 1fr)); gap: 7px; }
.memo-colors .memo-swatch { min-width: 0; height: 33px; min-height: 33px; padding: 0; border: 1px solid #2222; border-radius: 6px; }
.memo-colors .memo-swatch[aria-pressed="true"] { outline: 2px solid #315949; outline-offset: 1px; }
.memo-colors .memo-swatch:focus-visible { outline: 2px solid #154492; outline-offset: 2px; }
.memo-current { display: flex; align-items: center; gap: 7px; margin-top: 9px; font-size: 12px; }
.memo-color-chip { width: 15px; height: 15px; border: 1px solid #2222; border-radius: 4px; }
.memo-current .memo-more { margin-left: auto; min-height: 29px; font-size: 12px; }
.memo-picker { width: min(410px, calc(100% - 26px)); max-height: calc(100% - 24px); padding: 20px; border: 1px solid #b9c3b6; border-radius: 14px; background: #fcfbf6; color: #262e26; box-shadow: 0 12px 40px #25392b48; }
.memo-picker::backdrop { background: #293f3155; }
.memo-picker h3 { margin: 0 0 12px; }
.memo-custom, .memo-rgb { display: grid; align-items: end; gap: 8px; margin-top: 10px; }
.memo-custom { grid-template-columns: 68px 1fr; }
.memo-rgb { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.memo-picker label { display: grid; gap: 4px; font-size: 12px; }
.memo-picker input { box-sizing: border-box; min-width: 0; width: 100%; height: 35px; padding: 4px 7px; border: 1px solid #b9c3b6; border-radius: 6px; background: #fffefa; }
.memo-picker-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 12px; }
.memo-picker .memo-apply-color { background: #315949; color: white; border-color: #315949; }
.memo-color-error { color: #953b31; margin: 8px 0 0; font-size: 12px; }
</style>
