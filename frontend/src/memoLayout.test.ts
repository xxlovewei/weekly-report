import { describe, expect, it } from 'vitest'
import { arrangeMemoNotes, MEMO_HEIGHT, MEMO_TIDY_PADDING, MEMO_WIDTH } from './memoLayout'

describe('便签整理', () => {
  it('保留大小且不重叠，并缩小不同尺寸标签的实际外接矩形', () => {
    const notes = [.35, 2, .7, 1.4, 3, 1, .5, .5].map((scale, index) => ({ id: index + 1, scale }))
    const positions = arrangeMemoNotes(notes, 1134, 761)
    for (const [index, a] of positions.entries()) {
      expect(a.scale).toBe(notes.find(note => note.id === a.id)!.scale)
      for (const b of positions.slice(index + 1)) {
        expect(
          a.x + MEMO_WIDTH * a.scale < b.x || b.x + MEMO_WIDTH * b.scale < a.x ||
          a.y + MEMO_HEIGHT * a.scale < b.y || b.y + MEMO_HEIGHT * b.scale < a.y,
        ).toBe(true)
      }
    }
    const width = Math.max(...positions.map(p => p.x + MEMO_WIDTH * p.scale)) - Math.min(...positions.map(p => p.x))
    const height = Math.max(...positions.map(p => p.y + MEMO_HEIGHT * p.scale)) - Math.min(...positions.map(p => p.y))
    // 原固定行宽排版中，同一批标签的纸面边界接近 1,492,000 平方画布单位。
    expect(width * height).toBeLessThan(1_200_000)
  })

  it('空画布不会生成位置', () => {
    expect(arrangeMemoNotes([], 780, 650)).toEqual([])
  })

  it.each([
    { width: 1200, height: 800, columns: 4, rows: 3 },
    { width: 800, height: 1200, columns: 3, rows: 4 },
  ])('按 $width × $height 的可视比例换行并保留可用缩放空间', ({ width, height, columns, rows }) => {
    const notes = Array.from({ length: 12 }, (_, index) => ({ id: index + 1, scale: 1 }))
    const positions = arrangeMemoNotes(notes, width, height)
    const x = positions.map(note => note.x)
    const y = positions.map(note => note.y)
    expect(new Set(x).size).toBe(columns)
    expect(new Set(y).size).toBe(rows)

    const contentWidth = Math.max(...x) - Math.min(...x) + MEMO_WIDTH
    const contentHeight = Math.max(...y) - Math.min(...y) + MEMO_HEIGHT
    const availableWidth = width - 2 * MEMO_TIDY_PADDING
    const availableHeight = height - 2 * MEMO_TIDY_PADDING
    const zoom = Math.min(availableWidth / contentWidth, availableHeight / contentHeight)
    expect(contentWidth * zoom / availableWidth).toBeGreaterThan(.75)
    expect(contentHeight * zoom / availableHeight).toBeGreaterThan(.75)
  })

  it('窄屏能排布超宽标签，且大量标签的坐标保持在持久化范围内', () => {
    const notes = Array.from({ length: 500 }, (_, i) => ({ id: i + 1, scale: 4 }))
    const positions = arrangeMemoNotes(notes, 320, 600)
    expect(positions).toHaveLength(500)
    expect(positions.every(note => note.scale === 4 && note.x < 100000 && note.y < 100000)).toBe(true)
    expect(arrangeMemoNotes(notes, 320, 600)).toEqual(positions)
  })
})
