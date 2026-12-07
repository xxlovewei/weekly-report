import type { Page } from '@playwright/test'
import { mondayOf, todayShanghai } from '../src/dates'
import { expect, test } from './fixtures'

async function mockWorkspace(page: Page) {
  const user = { id: 1, username: 'admin', display_name: '管理员', role: 'admin', is_active: true }
  const members = Array.from({ length: 24 }, (_, i) => ({ id: i + 1, name: `成员 ${i + 1}`, is_active: true }))
  const currentWeek = mondayOf(todayShanghai())
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url())
    if (pathname.endsWith('/auth/me')) return route.fulfill({ json: { user, csrf_token: 'test' } })
    if (pathname.endsWith('/work-context')) return route.fulfill({ json: { current_week: currentWeek, members } })
    if (/\/reports\/[^/]+$/.test(pathname)) return route.fulfill({ json: members })
    if (pathname.includes('/reports/') || pathname.includes('/weeks/')) return route.fulfill({ json: { tasks: [], revision: 0 } })
    if (pathname.endsWith('/meetings')) return route.fulfill({ json: { items: [], total: 0, page: 1, page_size: 50 } })
    if (pathname.endsWith('/board-tasks')) return route.fulfill({ json: { current_week: currentWeek, tasks: [] } })
    if (pathname.endsWith('/deployments/overview')) return route.fulfill({ json: {
      projects: [], history_projects: [], sites: {}, networks: {}, targets: [],
    } })
    if (pathname.endsWith('/notifications/unread')) return route.fulfill({ json: { count: 0 } })
    return route.fulfill({ json: [] })
  })
}

for (const [path, memberLabel, actionLabel, weekRange] of [
  ['/work', '任务明细成员', '缩小字号', true],
  ['/reports', '成员', '缩小字号', true],
  ['/task-board', '任务看板成员', '消息中心', false],
  ['/deployments/memos', '发版备忘成员', '备忘状态', false],
] as const) {
  test(`${path} 的成员列表在操作左侧并单独滚动`, async ({ page }) => {
    await mockWorkspace(page)
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto(path)
    const header = page.locator('.page-top')
    const breadcrumb = header.getByRole('navigation', { name: '当前位置' })
    await expect(breadcrumb).toHaveCSS('font-size', '14px')
    const list = header.getByRole('tablist', { name: memberLabel, exact: true })
    const action = header.getByRole(path === '/deployments/memos' ? 'combobox' : 'button', { name: actionLabel })
    await expect(list.getByRole('tab')).toHaveCount(24)
    await header.getByRole('button', { name: '收起页头' }).click()
    await expect(action).toBeInViewport({ ratio: 1 })
    const membersBox = (await list.boundingBox())!
    const actionBox = (await action.boundingBox())!
    expect(membersBox.x + membersBox.width).toBeLessThan(actionBox.x)
    expect(membersBox.y).toBeLessThan(actionBox.y + actionBox.height)
    if (weekRange) {
      const date = header.locator('.date-range')
      await expect(date).toBeVisible()
      const pathBox = (await breadcrumb.boundingBox())!
      const dateBox = (await date.boundingBox())!
      expect(dateBox.y).toBeGreaterThanOrEqual(pathBox.y + pathBox.height)
      expect(dateBox.x).toBeCloseTo(pathBox.x, 0)
    }

    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 900 })
      await expect(action).toBeInViewport({ ratio: 1 })
      expect(await header.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
      expect(await list.evaluate(el => {
        el.scrollLeft = el.scrollWidth
        return el.scrollLeft
      })).toBeGreaterThan(0)
    }
  })
}

test('收起侧栏时只展开二级图标，选择入口后才跳转', async ({ page }) => {
  await mockWorkspace(page)
  await page.goto('/categories')
  await page.getByRole('button', { name: '收起侧栏' }).click()
  const menu = page.getByRole('button', { name: '发版管理', exact: true })
  await menu.click()
  await expect(menu).toHaveAttribute('aria-expanded', 'true')
  await expect(page).toHaveURL(/\/categories$/)
  await expect(page.getByRole('button', { name: '展开侧栏' })).toBeVisible()
  const submenu = page.locator('#deployment-submenu')
  await expect(submenu.locator('svg')).toHaveCount(3)
  expect((await submenu.boundingBox())!.y).toBeGreaterThanOrEqual((await menu.boundingBox())!.y + (await menu.boundingBox())!.height)
  await submenu.getByRole('button', { name: '发版备忘' }).click()
  await expect(page).toHaveURL(/\/deployments\/memos$/)
  await expect(page.getByRole('button', { name: '展开侧栏' })).toBeVisible()
  await expect(submenu.getByRole('button', { name: '发版备忘' })).toHaveAttribute('aria-current', 'page')
  await menu.click()
  await expect(submenu).toBeHidden()
})
