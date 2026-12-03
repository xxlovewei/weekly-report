import { describe, expect, it } from 'vitest'
import { deploymentMemoNotes } from './deploymentMemoNotes'

describe('deploymentMemoNotes', () => {
  it('保留备注说明并按语言区分多个代码块', () => {
    const notes = ['发布前执行：', '```SQL', 'SELECT 1;', '```', '然后修改配置：', '~~~yaml', '  debug: false', '~~~', '最后重启服务。'].join('\r\n')
    expect(deploymentMemoNotes(notes)).toEqual([
      { source: '发布前执行：' },
      { source: 'SELECT 1;', language: 'sql' },
      { source: '然后修改配置：' },
      { source: '  debug: false', language: 'yaml' },
      { source: '最后重启服务。' },
    ])
  })

  it.each([
    ['-- migration\nALTER TABLE tasks ADD COLUMN done BOOL;', 'sql'],
    ['{"enabled":true}', 'json'],
    ['service:\n  enabled: true', 'yaml'],
    ['[service]\nenabled=true', 'ini'],
    ['const enabled = true;', 'javascript'],
    ['def run():\n    pass', 'python'],
    ['请确认配置文件已更新。', undefined],
  ])('识别独立代码或保留普通文本 %s', (source, language) => {
    expect(deploymentMemoNotes(source)).toEqual([{ source, language }])
  })

  it('保留未闭合围栏并为无语言代码块提供纯文本回退', () => {
    expect(deploymentMemoNotes('```sql\nSELECT 1;')).toEqual([{ source: '```sql\nSELECT 1;' }])
    expect(deploymentMemoNotes('```\n检查项\n```')).toEqual([{ source: '检查项', language: 'plaintext' }])
  })
})
