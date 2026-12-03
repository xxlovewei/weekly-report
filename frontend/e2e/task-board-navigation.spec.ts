import { test, expect } from './fixtures'
import { addDays, mondayOf, todayShanghai } from '../src/dates'

test('双击进行中和已完成卡片，定位到对应成员的最新周明细', async ({ page }) => {
  const current = mondayOf(todayShanghai())
  const previous = addDays(current, -7)
  const cards = [
    { id: 1, state: 'in_progress', status: '30%', name: '本周任务', task: 101, week: current },
    { id: 2, state: 'done', status: '已完成', name: '历史任务', task: 102, week: previous },
  ]
  const member = { id: 2, name: '小王', is_active: true }
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/auth/me') return route.fulfill({ json: {
      user: { id: 1, username: 'admin', display_name: '管理员', roles: ['admin'] }, csrf_token: 'test',
    } })
    if (url.pathname === '/api/work-context') return route.fulfill({ json: { current_week: current, members: [member] } })
    if (url.pathname === '/api/board-tasks') return route.fulfill({ json: {
      current_week: current,
      tasks: cards.map(card => ({ ...card, priority: '低', completed_week: card.week })),
    } })
    const card = cards.find(item => url.pathname === `/api/board-tasks/${item.id}/latest-detail`)
    if (card) {
      expect(url.searchParams.get('user_id')).toBe(String(member.id))
      return route.fulfill({ json: { task_id: card.task, week: card.week } })
    }
    const detail = cards.find(item => url.pathname === `/api/weeks/${item.week}`)
    if (detail) {
      expect(url.searchParams.get('user_id')).toBe(String(member.id))
      const tasks = Array.from({ length: 16 }, (_, index) => ({
        id: index === 15 ? detail.task : index + 200, position: index + 1, work_days: [],
        task_group: detail.name, description: '', notes: '',
      }))
      return route.fulfill({ json: { revision: 0, tasks } })
    }
    return route.fulfill({ json: [] })
  })

  for (const card of cards) {
    await page.goto('/task-board')
    await page.getByRole('tab', { name: member.name, exact: true }).click()
    await page.getByText(card.name, { exact: true }).dblclick()
    await expect(page).toHaveURL(`/work?week=${card.week}&task=${card.task}&user_id=${member.id}`)
    const row = page.locator(`#work-task-${card.task}.task-target`)
    await expect(row).toBeInViewport()
    await expect(page.getByRole('tab', { name: member.name, exact: true })).toHaveAttribute('aria-selected', 'true')
  }
})
