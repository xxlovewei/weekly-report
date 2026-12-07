import { describe, expect, it } from 'vitest'
import { arrangeMemoNotes, MEMO_HEIGHT, MEMO_WIDTH } from './memoLayout'

describe('便签整理', () => {
  it('保留大小，让较小的便签优先填充已有行且不重叠', () => {
    const notes = [{ id: 1, scale: .5 }, { id: 2, scale: 2 }, { id: 3, scale: 1.8 },
      { id: 4, scale: .25 }, { id: 5, scale: .5 }]
    const positions = arrangeMemoNotes(notes, 780, 650)
    const [largest, next, firstSmall] = positions
    expect(largest!.id).toBe(2)
    expect(firstSmall!.x).toBeGreaterThan(largest!.x + MEMO_WIDTH * largest!.scale)
    expect(firstSmall!.y).toBeLessThan(next!.y)
    for (const [index, a] of positions.entries()) {
      expect(a.scale).toBe(notes.find(note => note.id === a.id)!.scale)
      for (const b of positions.slice(index + 1)) {
        expect(
          a.x + MEMO_WIDTH * a.scale < b.x || b.x + MEMO_WIDTH * b.scale < a.x ||
          a.y + MEMO_HEIGHT * a.scale < b.y || b.y + MEMO_HEIGHT * b.scale < a.y,
        ).toBe(true)
      }
    }
  })

  it('窄屏能排布超宽标签，且大量标签的坐标保持在持久化范围内', () => {
    const notes = Array.from({ length: 500 }, (_, i) => ({ id: i + 1, scale: 4 }))
    const positions = arrangeMemoNotes(notes, 320, 600)
    expect(positions).toHaveLength(500)
    expect(positions.every(note => note.scale === 4 && note.x < 100000 && note.y < 100000)).toBe(true)
    expect(arrangeMemoNotes(notes, 320, 600)).toEqual(positions)
  })
})
