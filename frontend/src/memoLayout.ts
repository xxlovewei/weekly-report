interface MemoLayoutItem {
  id: number
  scale: number
}

interface Rectangle {
  x: number
  y: number
  width: number
  height: number
}

type LayoutItem = MemoLayoutItem & Pick<Rectangle, 'width' | 'height'>
interface Position extends MemoLayoutItem { x: number; y: number; rotation: number }

export const MEMO_WIDTH = 216
export const MEMO_HEIGHT = 180
export const MEMO_TIDY_PADDING = 24
const MARGIN = 24
const GAP = 12
// 胶带、阴影与晃动仍需要留白，面积评分则只计算便签本身。
const HORIZONTAL_PADDING = 24
const VERTICAL_PADDING = 22

function splitSpace(space: Rectangle, width: number, height: number) {
  const right = space.width - width
  const below = space.height - height
  // 将余下空间切成两个互不重叠的矩形，保留一条较宽的空位。
  const keepFullWidth = right < below
  return [
    { x: space.x + width, y: space.y, width: right, height: keepFullWidth ? height : space.height },
    { x: space.x, y: space.y + height, width: keepFullWidth ? space.width : width, height: below },
  ].filter(rect => rect.width > 0 && rect.height > 0)
}

function pack(items: readonly LayoutItem[], width: number, transposed: boolean): Position[] {
  const extent = items.reduce((sum, item) => sum + (transposed ? item.width : item.height), 0)
  const spaces: Rectangle[] = [{ x: 0, y: 0, width, height: extent }]
  return items.map(item => {
    const w = transposed ? item.height : item.width
    const h = transposed ? item.width : item.height
    let best = -1
    for (const [index, space] of spaces.entries()) {
      if (space.width < w || space.height < h) continue
      const current = spaces[best]
      if (!current || space.y < current.y || (space.y === current.y && space.x < current.x)) best = index
    }
    const space = spaces[best]!
    spaces.splice(best, 1, ...splitSpace(space, w, h))
    return {
      id: item.id, scale: item.scale, rotation: 0,
      x: MARGIN + (transposed ? space.y : space.x) + HORIZONTAL_PADDING * item.scale,
      y: MARGIN + (transposed ? space.x : space.y) + VERTICAL_PADDING * item.scale,
    }
  })
}

function packRows(items: readonly LayoutItem[], maxWidth: number): Position[] {
  const rows: { y: number; usedWidth: number }[] = []
  let nextY = 0
  return items.map(({ id, scale }) => {
    const width = (MEMO_WIDTH + 2 * HORIZONTAL_PADDING) * scale
    let row = rows.find(row => row.usedWidth + width <= maxWidth)
    if (!row) {
      row = { y: nextY, usedWidth: 0 }
      rows.push(row)
      nextY += (MEMO_HEIGHT + 2 * VERTICAL_PADDING) * scale + GAP
    }
    const x = MARGIN + row.usedWidth + HORIZONTAL_PADDING * scale
    row.usedWidth += width + GAP
    return { id, scale, rotation: 0, x, y: MARGIN + row.y + VERTICAL_PADDING * scale }
  })
}

function measure(positions: readonly Position[]) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const { x, y, scale } of positions) {
    minX = Math.min(minX, x)
    minY = Math.min(minY, y)
    maxX = Math.max(maxX, x + MEMO_WIDTH * scale)
    maxY = Math.max(maxY, y + MEMO_HEIGHT * scale)
  }
  return { width: maxX - minX, height: maxY - minY }
}

export function arrangeMemoNotes(notes: readonly MemoLayoutItem[], viewportWidth: number, viewportHeight: number) {
  if (!notes.length) return []
  const items = notes.map(note => ({
    ...note,
    width: Math.ceil((MEMO_WIDTH + 2 * HORIZONTAL_PADDING) * note.scale) + GAP,
    height: Math.ceil((MEMO_HEIGHT + 2 * VERTICAL_PADDING) * note.scale) + GAP,
  })).sort((a, b) => b.scale - a.scale || a.id - b.id)

  const area = items.reduce((sum, item) => sum + item.width * item.height, 0)
  const availableWidth = Math.max(1, viewportWidth - 2 * MEMO_TIDY_PADDING)
  const availableHeight = Math.max(1, viewportHeight - 2 * MEMO_TIDY_PADDING)
  const aspect = availableWidth / availableHeight
  const targetWidth = Math.sqrt(area * aspect)
  // 保留原来按行排版作为候选，避免新策略把原本紧凑的布局排得更松。
  const rowArea = items.reduce((sum, { scale }) => sum +
    ((MEMO_WIDTH + 2 * HORIZONTAL_PADDING) * scale + GAP) *
    ((MEMO_HEIGHT + 2 * VERTICAL_PADDING) * scale + GAP), 0)
  const rowWidth = Math.max(viewportWidth - 2 * MARGIN, (MEMO_WIDTH + 2 * HORIZONTAL_PADDING) * items[0]!.scale,
    Math.ceil(Math.sqrt(rowArea * Math.max(1, aspect))))
  let best = packRows(items, rowWidth)
  const initial = measure(best)
  let bestArea = initial.width * initial.height
  let bestZoom = Math.min(availableWidth / initial.width, availableHeight / initial.height)
  for (const transposed of [false, true]) {
    const dimension = transposed ? 'height' : 'width'
    const minimum = items[0]![dimension]
    const target = transposed ? area / targetWidth : targetWidth
    const widths = new Set([minimum, Math.max(minimum, (transposed ? viewportHeight : viewportWidth) - 2 * MARGIN)])
    let prefix = 0
    for (const item of items.slice(0, 12)) {
      prefix += item[dimension]
      widths.add(prefix)
    }
    for (const factor of [.55, .67, .8, .9, 1, 1.1, 1.25, 1.45, 1.7, 2, 2.5]) {
      widths.add(Math.max(minimum, Math.ceil(target * factor)))
    }
    // 大量同尺寸便签时，补齐目标行宽附近的列数，避免候选间隔跳过更合适的换行位置。
    const targetCount = Math.round(target / minimum)
    for (let count = Math.max(1, targetCount - 2); count <= Math.min(items.length, targetCount + 2); count++) {
      widths.add(count * minimum)
    }
    for (const width of widths) {
      const candidate = pack(items, width, transposed)
      // 坐标必须能通过现有持久化接口的范围校验。
      if (candidate.some(({ x, y }) => x > 100000 || y > 100000)) continue
      const bounds = measure(candidate)
      const candidateArea = bounds.width * bounds.height
      const zoom = Math.min(availableWidth / bounds.width, availableHeight / bounds.height)
      // 同一批便签的纸面面积固定，适应窗口后的缩放比例越大，显示面积越大。
      if (zoom > bestZoom + 1e-6 || (Math.abs(zoom - bestZoom) <= 1e-6 && candidateArea < bestArea)) {
        best = candidate
        bestArea = candidateArea
        bestZoom = zoom
      }
    }
  }
  return best
}
