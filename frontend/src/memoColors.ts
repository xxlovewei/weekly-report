export const memoSwatches = [
  ['#f8eaa6', '蜜黄'], ['#f7dcca', '杏桃'], ['#f7d0d1', '樱花粉'], ['#e8dff6', '淡紫'],
  ['#d8e8f8', '晴空蓝'], ['#cef0ed', '浅青'], ['#d5ebd3', '薄荷绿'], ['#fcf4e6', '奶油白'],
  ['#f3cf6a', '金黄'], ['#f3ad7a', '暖橙'], ['#ec9eab', '珊瑚粉'], ['#c2a9e8', '丁香紫'],
  ['#9bbfe9', '矢车菊蓝'], ['#8acfc9', '海盐青'], ['#a8ca8c', '青苹果'], ['#c8bab0', '浅咖'],
] as const

export const moreMemoColors = [
  '#fff9de', '#f8dc92', '#e5b74e', '#9a7025', '#fff0e7', '#f7bd9c', '#e58a62', '#963f30',
  '#fde9f0', '#f4b8d1', '#d886ab', '#823d68', '#f5eafd', '#d8c7f4', '#a687cc', '#513775',
  '#e9f5ff', '#b7d8f0', '#77a6d6', '#2e5c87', '#eaf7f3', '#b6e5d9', '#75bba8', '#2e7268',
  '#f1f8e3', '#cae6a6', '#92b56d', '#50703c', '#ffffff', '#e7e3dc', '#a49e98', '#35322f',
]

const legacyColors: Record<string, string> = {
  honey: '#f8eaa6', peach: '#f7dcca', lavender: '#e8dff6', sky: '#d8e8f8', mint: '#d5ebd3',
}

export function memoColor(color: string) {
  return legacyColors[color] ?? color.toLowerCase()
}

export function colorChannels(color: string) {
  return [1, 3, 5].map(index => Number.parseInt(color.slice(index, index + 2), 16))
}

export function colorFromHex(input: string) {
  const hex = input.trim().replace(/^#/, '').toLowerCase()
  if (/^[0-9a-f]{6}$/.test(hex)) return '#' + hex
  if (/^[0-9a-f]{3}$/.test(hex)) return '#' + [...hex].map(char => char + char).join('')
  return null
}

export function colorFromRgb(inputs: string[]) {
  if (inputs.some(input => !/^\d{1,3}$/.test(input) || Number(input) > 255)) return null
  return '#' + inputs.map(input => Number(input).toString(16).padStart(2, '0')).join('')
}

export function lightPaper(color: string) {
  const [r = 0, g = 0, b = 0] = colorChannels(color).map(channel => {
    const s = channel / 255
    return s <= .04045 ? s / 12.92 : ((s + .055) / 1.055) ** 2.4
  })
  return .2126 * r + .7152 * g + .0722 * b > .30
}
