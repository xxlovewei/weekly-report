import { test, expect } from './fixtures'

test('一键整理保存新位置并放大标签以利用可视画布', async ({ page }) => {
  const user = { id: 42, username: 'member', display_name: '测试成员', role: 'user', is_active: true }
  const notes = [1, 2].map(id => ({
    id, content: `便签 ${id}`, color: '#9bbfe9', remind_at: null, confirmed_at: null,
    x: id * 275, y: 60, scale: 1, rotation: 0,
  }))
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url())
    if (pathname.endsWith('/auth/me')) return route.fulfill({ json: { user, csrf_token: 'test' } })
    if (pathname.endsWith('/memos')) return route.fulfill({ json: notes })
    if (pathname.endsWith('/memos/layout')) return route.fulfill({ json: { ok: true } })
    return route.fulfill({ json: [] })
  })
  await page.goto('/memos')
  const tidy = page.getByRole('button', { name: '一键整理' })
  await expect(tidy).toBeEnabled()
  const pixels = () => page.locator('.memo-canvas canvas').evaluateAll(canvases => {
    let count = 0
    for (const surface of canvases as HTMLCanvasElement[]) {
      if (!surface.width || !surface.height) continue
      const colors = surface.getContext('2d')!.getImageData(0, 0, surface.width, surface.height).data
      for (let i = 0; i < colors.length; i += 4) {
        if (colors[i] === 155 && colors[i + 1] === 191 && colors[i + 2] === 233 && colors[i + 3] === 255) count++
      }
    }
    return count
  })
  await expect.poll(pixels).toBeGreaterThan(0)
  const initialPixels = await pixels()
  const layoutSaved = page.waitForResponse(response => response.url().endsWith('/api/memos/layout'))
  await tidy.click()
  const saved = await layoutSaved
  expect(saved.ok()).toBe(true)
  expect(saved.request().postDataJSON().positions).toEqual([
    expect.objectContaining({ id: 1, scale: 1, rotation: 0 }),
    expect.objectContaining({ id: 2, scale: 1, rotation: 0 }),
  ])
  await expect.poll(pixels).toBeGreaterThan(initialPixels * 1.5)
})
