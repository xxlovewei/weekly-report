type NoteBlock = { source: string; language?: string }

function detectLanguage(source: string) {
  if (source.length > 30000) return
  const statement = source.replace(/^(?:(?:--[^\n]*\n|\/\*[\s\S]*?\*\/)\s*)+/, '')
  if (/^select\b/i.test(statement) && /\bfrom\s+\S|;\s*$/i.test(statement)) return 'sql'
  if (/^(?:insert\s+into|update\s+\S+\s+set|delete\s+from|(?:create|alter|drop)\s+(?:table|index|view|schema|database|function))\b|^with\s+\w+\s+as\s*\(/i.test(statement)) return 'sql'
  if (/^\[[^\]\n]+\][ \t]*\r?\n[ \t]*[\w.-]+[ \t]*=/.test(source)) return 'ini'
  if (source.startsWith('{') || source.startsWith('[')) {
    try {
      JSON.parse(source)
      return 'json'
    } catch {
      return
    }
  }
  if (/^[\w.-]+:(?:[ \t]+\S.*)?\r?\n(?:[ \t]+(?:[\w.-]+:|- )|[\w.-]+:[ \t]+\S)/.test(source)) return 'yaml'
  if (/^<\?php\b/.test(source)) return 'php'
  if (/^#![^\n]*\b(?:bash|sh)\b/.test(source)) return 'bash'
  if (/^#![^\n]*\bpython[\d.]*\b|^(?:async )?def \w+\([^\n]*\):/.test(source)) return 'python'
  if (/^(?:export\s+)?(?:interface\s+\w+\s*\{|type\s+\w+\s*=|(?:const|let)\s+\w+\s*:\s*[\w<[\]]+\s*=)/.test(source)) return 'typescript'
  if (/^(?:export\s+)?(?:(?:async\s+)?function\s+\w+\s*\(|(?:const|let|var)\s+\w+\s*=)/.test(source)) return 'javascript'
  if (/^(?:<!doctype\s+html\b|<\?xml\b|<[\w:-]+(?:\s+[^<>]*)?>[\s\S]*<\/[\w:-]+>)/i.test(source)) return 'xml'
}

export function deploymentMemoNotes(notes: string): NoteBlock[] {
  const source = notes.trim()
  if (!source) return [{ source: '无备注' }]
  const blocks: NoteBlock[] = []
  let offset = 0
  const fences = /^[ \t]*(`{3,}|~{3,})[ \t]*([\w.+#-]*)[ \t]*\r?\n([\s\S]*?)^[ \t]*\1[ \t]*(?=\r?$)/gm
  for (const fence of source.matchAll(fences)) {
    const prose = source.slice(offset, fence.index).trim()
    if (prose) blocks.push({ source: prose })
    const code = fence[3].replace(/\r?\n$/, '')
    blocks.push({ source: code, language: fence[2].toLowerCase() || detectLanguage(code.trim()) || 'plaintext' })
    offset = fence.index + fence[0].length
  }
  if (!blocks.length) return [{ source, language: detectLanguage(source) }]
  const tail = source.slice(offset).trim()
  if (tail) blocks.push({ source: tail })
  return blocks
}
