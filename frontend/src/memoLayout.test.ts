import { describe, expect, it } from 'vitest'
import { arrangeMemoNotes, MEMO_HEIGHT, MEMO_WIDTH } from './memoLayout'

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

  it('窄屏能排布超宽标签，且大量标签的坐标保持在持久化范围内', () => {
    const notes = Array.from({ length: 500 }, (_, i) => ({ id: i + 1, scale: 4 }))
    const positions = arrangeMemoNotes(notes, 320, 600)
    expect(positions).toHaveLength(500)
    expect(positions.every(note => note.scale === 4 && note.x < 100000 && note.y < 100000)).toBe(true)
    expect(arrangeMemoNotes(notes, 320, 600)).toEqual(positions)
  })
})
