import { test, expect } from './fixtures'

test('发版备忘可拖入和选择附件，备注超限时阻止保存', async ({ page }) => {
  const user = { id: 42, username: 'member', display_name: '测试成员', roles: ['user'], is_active: true }
  const overview = {
    projects: [{ id: 1, name: '业务系统', level: 'regional', network: 'internal', sites: ['beijing'] }],
    history_projects: [], sites: { beijing: '北京局' }, networks: { internal: '内服网' }, targets: [],
  }
  let saved: Record<string, unknown> | null = null
  await page.route('**/api/**', async route => {
    const request = route.request()
    const { pathname } = new URL(request.url())
    if (pathname.endsWith('/auth/me')) return route.fulfill({ json: { user, csrf_token: 'test' } })
    if (pathname.endsWith('/deployments/overview')) return route.fulfill({ json: overview })
    if (pathname.endsWith('/deployments/memos')) {
      if (request.method() === 'POST') {
        saved = request.postDataJSON()
        return route.fulfill({ status: 201, json: {} })
      }
      return route.fulfill({ json: saved ? [{
        id: 1, project_id: 1, title: saved.title, notes: saved.notes, network: 'internal', done: false, version: null,
        targets: [{ site: 'beijing', done: false }],
        attachments: [{ id: 1, name: '拖入.txt', size: 4 }, { id: 2, name: '选择.txt', size: 4 }],
      }] : [] })
    }
    return route.fulfill({ json: [] })
  })

  await page.goto('/deployments/memos')
  await page.getByRole('button', { name: '新增备忘' }).click()
  const dialog = page.getByRole('dialog', { name: '新增备忘' })
  await dialog.getByLabel('任务名称').fill('上线备忘')
  const fileDrop = await page.evaluateHandle(() => {
    const transfer = new DataTransfer()
    transfer.items.add(new File(['drop'], '拖入.txt'))
    return transfer
  })
  await dialog.locator('.release-dropzone').dispatchEvent('drop', { dataTransfer: fileDrop })
  const extraFiles = Array.from({ length: 4 }, (_, index) => ({
    name: `补充-${index}.txt`, mimeType: 'text/plain', buffer: Buffer.from('pick'),
  }))
  await dialog.getByLabel('选择备忘附件').setInputFiles([
    { name: '选择.txt', mimeType: 'text/plain', buffer: Buffer.from('pick') }, ...extraFiles,
  ])
  await expect(dialog.getByText('拖入.txt')).toBeVisible()
  await expect(dialog.getByText('选择.txt')).toBeVisible()
  const notes = dialog.getByLabel('备注')
  const save = dialog.getByRole('button', { name: '保存', exact: true })
  await notes.fill('🚀'.repeat(5001))
  await expect(dialog.getByText(/已超出 1 个字符/)).toBeVisible()
  await expect(save).toBeDisabled()
  await notes.fill('🚀'.repeat(5000))
  await expect(save).toBeEnabled()
  await save.click()
  await expect(page.getByRole('link', { name: '拖入.txt' })).toHaveAttribute('href', '/api/deployments/memos/1/attachments/1')
  expect(saved).toMatchObject({ attachments: [
    { name: '拖入.txt', content: 'ZHJvcA==' },
    { name: '选择.txt', content: 'cGljaw==' },
    ...extraFiles.map(file => ({ name: file.name, content: 'cGljaw==' })),
  ] })
})
