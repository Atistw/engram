import { test, expect } from 'claude-code/testing'

const HOME = 'D:/Users/Someone'
const CFG = `${HOME}/.claude/vault-guards.json`
const CL = 'D:/x/my-vault/CHANGELOG.md'
const TK = String.raw`D:\x\my-vault\TASKS.md`
const OLD = '- 2026-10-20 B\n- 2026-10-19 A\n'
const CONF = JSON.stringify({ vaults: ['my-vault'] })

// 底層代表引擎：記下實際送到工具的輸入。引擎會把路徑正規化成反斜線，所以比對前一律轉成正斜線。
const slash = (p: string) => p.split(String.fromCharCode(92)).join('/')
let reads = 0
function bottom(on: any, existing: Record<string, string>, cfg: string | null = CONF) {
  const seen: any[] = []
  reads = 0
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? String.raw`D:\Users\Someone` : undefined }) as any)
  on('fs.read', (_$: any, e: any) => {
    const p = slash(e.path)
    if (p === CFG) {
      if (cfg === null) throw new Error('ENOENT')
      return { value: cfg }
    }
    reads++
    const v = existing[p]
    if (v === undefined) throw new Error('ENOENT')
    return { value: v }
  })
  on('tool.call', (_$: any, e: any) => {
    seen.push(e)
    return { result: {}, text: 'ok' } as any
  })
  return seen
}

test('CHANGELOG：保留原文並置頂新行 → 放行', async ($, on) => {
  const seen = bottom(on, { [CL]: OLD })
  const r: any = await $.tool.call({ tool: 'Write', file_path: CL, content: '- 2026-10-21 C\n' + OLD })
  expect(r.deny).toBeUndefined()
  expect(seen.length).toBe(1)
  expect(reads).toBe(1) // 護欄真的讀過原檔，不是因為讀不到才放行
})
test('CHANGELOG：整檔覆寫成較少內容 → 擋', async ($, on) => {
  const seen = bottom(on, { [CL]: OLD })
  const r: any = await $.tool.call({ tool: 'Write', file_path: CL, content: '- 2026-10-21 C\n' })
  expect(typeof r.deny).toBe('string')
  expect(seen.length).toBe(0)
})
test('CHANGELOG：CRLF 原檔、LF 新內容 → 仍放行', async ($, on) => {
  const seen = bottom(on, { [CL]: OLD.replace(/\n/g, '\r\n') })
  const r: any = await $.tool.call({ tool: 'Write', file_path: CL, content: '- C\n' + OLD })
  expect(r.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('TASKS：縮水超過三成 → 擋；小幅修改 → 放行', async ($, on) => {
  const big = ('x'.repeat(99) + '\n').repeat(10)
  const seen = bottom(on, { [slash(TK)]: big })
  const bad: any = await $.tool.call({ tool: 'Write', file_path: TK, content: big.slice(0, 500) })
  expect(typeof bad.deny).toBe('string')
  const ok: any = await $.tool.call({ tool: 'Write', file_path: TK, content: ('y'.repeat(97) + '\n').repeat(10) })
  expect(ok.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('新檔或知識庫外的檔：放行', async ($, on) => {
  const seen = bottom(on, {})
  const a: any = await $.tool.call({ tool: 'Write', file_path: CL, content: 'new' })
  const b: any = await $.tool.call({ tool: 'Write', file_path: 'D:/x/other/CHANGELOG.md', content: 'z' })
  expect(a.deny).toBeUndefined()
  expect(b.deny).toBeUndefined()
  expect(seen.length).toBe(2)
})
test('資料夾名稱要整段相符：my-vault-old 不算 my-vault', async ($, on) => {
  const seen = bottom(on, { 'D:/x/my-vault-old/CHANGELOG.md': OLD })
  const r: any = await $.tool.call({ tool: 'Write', file_path: 'D:/x/my-vault-old/CHANGELOG.md', content: 'z' })
  expect(r.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('沒有設定檔：寫回護欄不動作', async ($, on) => {
  const seen = bottom(on, { [CL]: OLD }, null)
  const r: any = await $.tool.call({ tool: 'Write', file_path: CL, content: 'z' })
  expect(r.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('設定檔格式錯誤：寫回護欄不動作、不當機', async ($, on) => {
  const seen = bottom(on, { [CL]: OLD }, '{not json')
  const r: any = await $.tool.call({ tool: 'Write', file_path: CL, content: 'z' })
  expect(r.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})

const sh = async ($: any, cmd: string, tool: 'Bash' | 'PowerShell' = 'Bash') => $.tool.call({ tool, command: cmd })

test('Bash：重導向覆寫 CHANGELOG/TASKS → 擋；>> 與唯讀 → 放行', async ($, on) => {
  const seen = bottom(on, {})
  const V = 'D:/v/my-vault'
  expect(typeof ((await sh($, `echo hi > ${V}/CHANGELOG.md`)) as any).deny).toBe('string')
  expect(typeof ((await sh($, `cat x > "${V}/TASKS.md"`)) as any).deny).toBe('string')
  expect(typeof ((await sh($, `python -c "open('${V}/CHANGELOG.md','w').write('x')"`)) as any).deny).toBe('string')
  expect(((await sh($, `echo hi >> ${V}/CHANGELOG.md`)) as any).deny).toBeUndefined()
  expect(((await sh($, `cat ${V}/CHANGELOG.md | head -5`)) as any).deny).toBeUndefined()
  expect(((await sh($, `cat ${V}/CHANGELOG.md > /tmp/backup.md`)) as any).deny).toBeUndefined()
  expect(seen.length).toBe(3)
})
test('Bash：路徑沒加引號接空白、或相對路徑開頭，仍擋', async ($, on) => {
  const seen = bottom(on, {})
  expect(typeof ((await sh($, 'cd D:/v/my-vault && echo x > CHANGELOG.md')) as any).deny).toBe('string')
  expect(typeof ((await sh($, 'echo x > my-vault/CHANGELOG.md')) as any).deny).toBe('string')
  expect(((await sh($, 'cd D:/v/my-vault-old && echo x > CHANGELOG.md')) as any).deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('Bash：知識庫外的 CHANGELOG／TASKS 不管', async ($, on) => {
  const seen = bottom(on, {}) // 測試預設 cwd 是 mod 資料夾，不在知識庫
  const rel = ['echo hi', '>', 'CHANGELOG.md'].join(' ')
  expect(((await sh($, rel)) as any).deny).toBeUndefined()
  expect(((await sh($, 'echo hi > /d/otherproj/TASKS.md')) as any).deny).toBeUndefined()
  expect(seen.length).toBe(2)
})
test('Bash：session 起始目錄在知識庫時，相對路徑也擋；>> 仍放行', async ($, on) => {
  const seen = bottom(on, {})
  on('session.cwd', () => ({ value: '/path/to/my-vault' }) as any)
  const rel = ['echo hi', '>', 'CHANGELOG.md'].join(' ')
  expect(typeof ((await sh($, rel)) as any).deny).toBe('string')
  expect(((await sh($, 'echo hi >> CHANGELOG.md')) as any).deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('Bash：沒有設定檔時，重導向不擋', async ($, on) => {
  const seen = bottom(on, {}, null)
  expect(((await sh($, 'echo hi > D:/v/my-vault/CHANGELOG.md')) as any).deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('Bash：python 補 UTF-8；已有或非 python 不動', async ($, on) => {
  const seen = bottom(on, {})
  await sh($, 'python script.py')
  await sh($, 'cd /d && python3 -c "print(1)"')
  await sh($, 'PYTHONIOENCODING=utf-8 python a.py')
  await sh($, 'echo python is nice')
  await sh($, 'ls -la')
  expect(seen[0].command).toBe('export PYTHONIOENCODING=utf-8; python script.py')
  expect(seen[1].command).toBe('export PYTHONIOENCODING=utf-8; cd /d && python3 -c "print(1)"')
  expect(seen[2].command).toBe('PYTHONIOENCODING=utf-8 python a.py')
  expect(seen[3].command).toBe('echo python is nice')
  expect(seen[4].command).toBe('ls -la')
})
test('Bash：沒有設定檔時，python 仍補 UTF-8', async ($, on) => {
  const seen = bottom(on, {}, null)
  await sh($, 'python a.py')
  expect(seen[0].command).toBe('export PYTHONIOENCODING=utf-8; python a.py')
})
test('Bash：指令只是提到 PYTHONIOENCODING（沒有在指派）仍要補；已在指派才不動', async ($, on) => {
  const seen = bottom(on, {})
  const probe = `python -c "import os;print(os.environ.get('PYTHONIOENCODING'))"`
  await sh($, probe)
  await sh($, `export PYTHONIOENCODING=utf-8; ${probe}`)
  await sh($, 'echo PYTHONIOENCODING is a name')
  expect(seen[0].command).toBe(`export PYTHONIOENCODING=utf-8; ${probe}`)
  expect(seen[1].command).toBe(`export PYTHONIOENCODING=utf-8; ${probe}`)
  expect(seen[2].command).toBe('echo PYTHONIOENCODING is a name')
})
test('PowerShell：python 補 UTF-8；覆寫 TASKS 被擋', async ($, on) => {
  const seen = bottom(on, {})
  await sh($, 'python a.py', 'PowerShell')
  expect(seen[0].command).toBe("$env:PYTHONIOENCODING='utf-8'; python a.py")
  expect(typeof ((await sh($, String.raw`Set-Content -Path D:\v\my-vault\TASKS.md -Value x`, 'PowerShell')) as any).deny).toBe('string')
})

// TASKS 長行：frontmatter 與停讀邊界以下不算；既有長行不擋別處修改；上限讀設定檔
const FM = '---\nupdated: ' + '更'.repeat(600) + '\n---\n'
const STOP = '<!-- 停讀邊界 -->\n'
const LONG = '1. [ ] **題目**｜' + '字'.repeat(520)
const TKF = FM + '# 待辦\n1. [ ] **甲**｜下一步：短\n2. [ ] **乙**｜短\n' + STOP + '- 邊界以下' + '長'.repeat(900) + '\n'

test('TASKS Edit：把一行加長到超過 500 字 → 擋，訊息講上限與去處、不提不存在的資料夾', async ($, on) => {
  const seen = bottom(on, { [slash(TK)]: TKF })
  const r: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '1. [ ] **甲**｜下一步：短', new_string: '1. [ ] **甲**｜下一步：' + '字'.repeat(520) })
  expect(typeof r.deny).toBe('string')
  expect(r.deny).toContain('上限 500')
  expect(r.deny).toContain('明細檔')
  expect(r.deny.includes('02-日常運作/')).toBe(false) // 不指名特定資料夾，範本裡不一定有
  expect(seen.length).toBe(0)
})
test('TASKS Edit：正常長度、frontmatter 長、邊界以下長 → 放行', async ($, on) => {
  const seen = bottom(on, { [slash(TK)]: TKF })
  const a: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '2. [ ] **乙**｜短', new_string: '2. [ ] **乙**｜' + '字'.repeat(400) })
  const b: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: 'updated: ', new_string: 'updated: 再加' })
  const c: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '- 邊界以下', new_string: '- 邊界以下再長' })
  expect(a.deny).toBeUndefined()
  expect(b.deny).toBeUndefined()
  expect(c.deny).toBeUndefined()
  expect(seen.length).toBe(3)
})
test('TASKS Edit：既有長行不擋別處修改；改動那條長行本身 → 擋', async ($, on) => {
  const withLong = TKF.replace('2. [ ] **乙**｜短', LONG)
  const seen = bottom(on, { [slash(TK)]: withLong })
  const ok: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '下一步：短', new_string: '下一步：改' })
  expect(ok.deny).toBeUndefined()
  const bad: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '**題目**｜', new_string: '**題目**｜再加一句｜' })
  expect(typeof bad.deny).toBe('string')
  expect(seen.length).toBe(1)
})
test('TASKS 規則說明裡提到「停讀邊界」字樣不算邊界：標記以上的長行仍擋', async ($, on) => {
  const withNote = FM + '> ⚠️ 區塊標題與「停讀邊界」註解不要改名\n' + TKF.slice(FM.length)
  const seen = bottom(on, { [slash(TK)]: withNote })
  const r: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '2. [ ] **乙**｜短', new_string: '2. [ ] **乙**｜' + '字'.repeat(510) })
  expect(typeof r.deny).toBe('string')
  expect(seen.length).toBe(0)
})
test('TASKS Edit：replace_all 也套用後再算', async ($, on) => {
  const seen = bottom(on, { [slash(TK)]: TKF })
  const r: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '短', new_string: '字'.repeat(510), replace_all: true })
  expect(typeof r.deny).toBe('string')
  expect(seen.length).toBe(0)
})
test('TASKS Write：整檔寫入多出長行 → 擋；emoji 以一字計', async ($, on) => {
  const seen = bottom(on, { [slash(TK)]: TKF })
  const bad: any = await $.tool.call({ tool: 'Write', file_path: TK, content: TKF.replace('**乙**｜短', '**乙**｜' + '字'.repeat(501)) })
  expect(typeof bad.deny).toBe('string')
  expect(bad.deny).toContain('上限 500')
  const ok: any = await $.tool.call({ tool: 'Write', file_path: TK, content: TKF.replace('**乙**｜短', '**乙**｜' + '🎯'.repeat(480)) })
  expect(ok.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('TASKS Write：既有長行原樣保留、只改別行 → 放行', async ($, on) => {
  const withLong = TKF.replace('2. [ ] **乙**｜短', LONG)
  const seen = bottom(on, { [slash(TK)]: withLong })
  const r: any = await $.tool.call({ tool: 'Write', file_path: TK, content: withLong.replace('下一步：短', '下一步：改') })
  expect(r.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('設定 taskLineMax=100：Edit 與 Write 都照設定值擋', async ($, on) => {
  const seen = bottom(on, { [slash(TK)]: TKF }, JSON.stringify({ vaults: ['my-vault'], taskLineMax: 100 }))
  const a: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '2. [ ] **乙**｜短', new_string: '2. [ ] **乙**｜' + '字'.repeat(120) })
  expect(typeof a.deny).toBe('string')
  expect(a.deny).toContain('上限 100')
  const b: any = await $.tool.call({ tool: 'Write', file_path: TK, content: TKF.replace('**乙**｜短', '**乙**｜' + '字'.repeat(120)) })
  expect(typeof b.deny).toBe('string')
  const c: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '2. [ ] **乙**｜短', new_string: '2. [ ] **乙**｜' + '字'.repeat(80) })
  expect(c.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})
test('設定 taskLineMax=0：關掉長行檢查，縮水護欄照舊', async ($, on) => {
  const seen = bottom(on, { [slash(TK)]: TKF }, JSON.stringify({ vaults: ['my-vault'], taskLineMax: 0 }))
  const a: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '2. [ ] **乙**｜短', new_string: '2. [ ] **乙**｜' + '字'.repeat(900) })
  expect(a.deny).toBeUndefined()
  const b: any = await $.tool.call({ tool: 'Write', file_path: TK, content: 'x' })
  expect(typeof b.deny).toBe('string')
  expect(seen.length).toBe(1)
})
for (const bad of ['"200"', '-5', '12.5']) {
  test(`taskLineMax=${bad}（不是非負整數）：用預設 500`, async ($, on) => {
    const seen = bottom(on, { [slash(TK)]: TKF }, `{"vaults":["my-vault"],"taskLineMax":${bad}}`)
    const r: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '2. [ ] **乙**｜短', new_string: '2. [ ] **乙**｜' + '字'.repeat(300) })
    expect(r.deny).toBeUndefined()
    const s: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '2. [ ] **乙**｜短', new_string: '2. [ ] **乙**｜' + '字'.repeat(510) })
    expect(typeof s.deny).toBe('string')
    expect(s.deny).toContain('上限 500')
    expect(seen.length).toBe(1)
  })
}
test('知識庫外的 TASKS、沒有設定檔、CHANGELOG 的 Edit：不管長度', async ($, on) => {
  const other = 'D:/x/other/TASKS.md'
  const seen = bottom(on, { [other]: TKF, [CL]: OLD })
  const a: any = await $.tool.call({ tool: 'Edit', file_path: other, old_string: '短', new_string: '字'.repeat(900) })
  const b: any = await $.tool.call({ tool: 'Edit', file_path: CL, old_string: '- 2026-10-20 B', new_string: '- 2026-10-20 ' + '長'.repeat(900) })
  expect(a.deny).toBeUndefined()
  expect(b.deny).toBeUndefined()
  expect(seen.length).toBe(2)
})
test('沒有設定檔：TASKS Edit 加長不擋', async ($, on) => {
  const seen = bottom(on, { [slash(TK)]: TKF }, null)
  const r: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: '2. [ ] **乙**｜短', new_string: '2. [ ] **乙**｜' + '字'.repeat(900) })
  expect(r.deny).toBeUndefined()
  expect(seen.length).toBe(1)
})

// 出錯記錄：hook 出錯要寫 ~/.claude/mod-errors/vault-guards_<日期>.txt、照原樣放行、不印字到對話
function errorWorld(on: any, throwOn: (p: string) => boolean) {
  const files: Record<string, string> = {}
  const shown: string[] = []
  const seen: any[] = []
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? String.raw`D:\Users\Someone` : undefined }) as any)
  on('fs.read', (_$: any, e: any) => {
    const p = slash(e.path)
    if (p === CFG) return { value: CONF }
    if (throwOn(p)) throw new Error('EBUSY 讀不到')
    const v = files[p]
    if (v === undefined) throw new Error('ENOENT')
    return { value: v }
  })
  on('fs.write', (_$: any, e: any) => {
    files[slash(e.path)] = e.text
    return { value: undefined } as any
  })
  on('ui.toast', (_$: any, e: any) => {
    shown.push(String(e.text))
    return { value: undefined } as any
  })
  on('ui.status', (_$: any, e: any) => {
    shown.push(String(e.text))
    return { value: undefined } as any
  })
  on('tool.call', (_$: any, e: any) => {
    seen.push(e)
    return { result: {}, text: 'ok' } as any
  })
  const log = () => {
    const hit = Object.entries(files).find(([p]) => p.startsWith(`${HOME}/.claude/mod-errors/vault-guards_`))
    return hit ? hit[1].trim().split('\n') : []
  }
  return { seen, shown, log }
}

test('Edit 讀 TASKS 出錯：寫錯誤檔、照樣放行、不印字', async ($, on) => {
  const w = errorWorld(on, p => p.endsWith('/TASKS.md'))
  const r: any = await $.tool.call({ tool: 'Edit', file_path: TK, old_string: 'a', new_string: 'b' })
  expect(r.deny).toBeUndefined()
  expect(w.seen.length).toBe(1)
  expect(w.shown.length).toBe(0)
  const [count, last] = w.log()
  expect(count).toBe('1')
  expect(last).toContain('tool.call')
  expect(last).toContain('\tthrow\t')
  // 同一天再錯一次：累計 2，留兩筆
  await $.tool.call({ tool: 'Edit', file_path: TK, old_string: 'a', new_string: 'b' })
  const again = w.log()
  expect(again[0]).toBe('2')
  expect(again.length).toBe(3)
})
test('Write 路徑出錯（寫入內容不是文字）：寫錯誤檔、照樣放行、不印字', async ($, on) => {
  const files: Record<string, string> = {}
  const shown: string[] = []
  const seen: any[] = []
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? String.raw`D:\Users\Someone` : undefined }) as any)
  on('fs.read', (_$: any, e: any) => {
    const p = slash(e.path)
    if (p === CFG) return { value: CONF }
    if (p === slash(TK)) return { value: TKF }
    const v = files[p]
    if (v === undefined) throw new Error('ENOENT')
    return { value: v }
  })
  on('fs.write', (_$: any, e: any) => {
    files[slash(e.path)] = e.text
    return { value: undefined } as any
  })
  on('ui.toast', (_$: any, e: any) => {
    shown.push(String(e.text))
    return { value: undefined } as any
  })
  on('ui.status', (_$: any, e: any) => {
    shown.push(String(e.text))
    return { value: undefined } as any
  })
  on('tool.call', (_$: any, e: any) => {
    seen.push(e)
    return { result: {}, text: 'ok' } as any
  })
  const r: any = await $.tool.call({ tool: 'Write', file_path: TK, content: 12345 as any }) // 處理新內容時丟錯
  expect(r.deny).toBeUndefined()
  expect(seen.length).toBe(1)
  expect(shown.length).toBe(0)
  const hit = Object.entries(files).find(([p]) => p.startsWith(`${HOME}/.claude/mod-errors/vault-guards_`))
  expect(hit).toBeDefined()
  const lines = String(hit?.[1]).trim().split('\n')
  expect(lines[0]).toBe('1')
  expect(lines[1]).toContain('tool.call')
})
