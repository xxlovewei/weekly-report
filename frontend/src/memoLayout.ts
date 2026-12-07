interface MemoLayoutItem {
  id: number
  scale: number
}

interface LayoutRow {
  y: number
  height: number
  width: number
}

export const MEMO_WIDTH = 216
export const MEMO_HEIGHT = 180
const MARGIN = 24
const GAP = 12
// 给胶带、阴影和到期晃动预留空隙，预留范围随便签一起缩放。
const HORIZONTAL_PADDING = 24
const VERTICAL_PADDING = 22

export function arrangeMemoNotes(notes: readonly MemoLayoutItem[], viewportWidth: number, viewportHeight: number) {
  const items = notes.map(note => ({
    ...note,
    width: (MEMO_WIDTH + 2 * HORIZONTAL_PADDING) * note.scale,
    height: (MEMO_HEIGHT + 2 * VERTICAL_PADDING) * note.scale,
  })).sort((a, b) => b.scale - a.scale || a.id - b.id)

  const area = items.reduce((sum, item) => sum + (item.width + GAP) * (item.height + GAP), 0)
  const aspect = Math.min(3, Math.max(1, viewportWidth / Math.max(viewportHeight, 1)))
  // 标签很多时适当拓宽虚拟画布，避免窄屏把大标签排成一条很长的纵列。
  const maxWidth = Math.max(viewportWidth - 2 * MARGIN, items[0]?.width ?? 0, Math.ceil(Math.sqrt(area * aspect)))
  const rows: LayoutRow[] = []
  let nextY = MARGIN
  return items.map(({ id, scale, width, height }) => {
    // 先放大标签，小标签优先使用已有行的剩余空间。
    let row = rows.find(candidate => candidate.width + width <= maxWidth)
    if (!row) {
      row = { y: nextY, height, width: 0 }
      rows.push(row)
      nextY += row.height + GAP
    }
    const position = {
      id, scale, rotation: 0,
      x: MARGIN + row.width + HORIZONTAL_PADDING * scale,
      y: row.y + VERTICAL_PADDING * scale,
    }
    row.width += width + GAP
    return position
  })
}
