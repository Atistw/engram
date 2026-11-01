import { test, expect } from 'claude-code/testing'

const HOME = 'D:/Users/Someone'
const CFG = `${HOME}/.claude/choice-mode.json`
const slash = (p: string) => p.split(String.fromCharCode(92)).join('/')

// 底層代表引擎：prompt.submit 原樣放行（帶回 context）；store、status 記在記憶體；設定檔與錯誤檔用假檔案系統
function engine(on: any, opts: { cfg?: string | null; store?: Record<string, unknown>; storeThrows?: boolean } = {}) {
  const store = opts.store ?? {}
  const files: Record<string, string> = {}
  const status: (string | undefined)[] = []
  on('prompt.submit', (_$: any, e: any) => ({ text: e.text, context: e.context }))
  on('store.get', (_$: any, e: any) => ({ value: store[e.key] }) as any)
  on('store.set', (_$: any, e: any) => {
    if (opts.storeThrows) throw new Error('store 壞了')
    store[e.key] = e.value
    return { value: undefined } as any
  })
  on('ui.status', (_$: any, e: any) => {
    status.push(e.text)
    return { value: undefined } as any
  })
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? 'D:\\Users\\Someone' : undefined }) as any)
  on('fs.read', (_$: any, e: any) => {
    const p = slash(e.path)
    if (p === CFG && opts.cfg != null) return { value: opts.cfg }
    if (files[p] !== undefined) return { value: files[p] }
    throw new Error('ENOENT')
  })
  on('fs.write', (_$: any, e: any) => {
    files[slash(e.path)] = e.text
    return { value: undefined } as any
  })
  const errLog = () => {
    const hit = Object.entries(files).find(([p]) => p.startsWith(`${HOME}/.claude/mod-errors/choice-mode_`))
    return hit ? hit[1].trim().split('\n') : []
  }
  return { store, status, errLog }
}

const ctx = (r: any): string => (r.context ?? []).join('\n')
const start = ($: any) => $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })

test('裝上就開：每輪附選擇題規則，預設顯示機率', async ($, on) => {
  engine(on)
  await start($)
  const r: any = await $.prompt.submit({ text: '下一步怎麼走' })
  expect(r.text).toBe('下一步怎麼走')
  for (const part of ['溝通模式：選擇題', '推薦排第一', '約 N%', '其他（不選這幾個）', '不要湊', '我猜你會選 X', '〔守門〕', '不可代做', '你決定']) {
    expect(ctx(r)).toContain(part)
  }
})

test('規則只有選擇題：不含絕對路徑與其他模式的規則', async ($, on) => {
  engine(on)
  await start($)
  const c = ctx(await $.prompt.submit({ text: '好' }))
  for (const bad of [':/', '工作流', '回報原題', 'SKILL.md']) expect(c).not.toContain(bad)
})

test('「選擇題：關」該輪被攔下，之後不附規則；「選擇題：開」再打開', async ($, on) => {
  const { store } = engine(on)
  await start($)
  const off: any = await $.prompt.submit({ text: '選擇題：關' })
  expect(off.drop).toContain('已關')
  expect(ctx(await $.prompt.submit({ text: '下一步' }))).not.toContain('選擇題')
  expect(store.on).toBe('off')
  const onr: any = await $.prompt.submit({ text: 'choice on' })
  expect(onr.drop).toContain('已開')
  expect(ctx(await $.prompt.submit({ text: '下一步' }))).toContain('溝通模式：選擇題')
})

test('關閉狀態跨 session 記住', async ($, on) => {
  engine(on, { store: { on: 'off' } })
  await start($)
  expect(ctx(await $.prompt.submit({ text: '下一步' }))).toBe('')
})

test('不是開關指令的句子照常送出', async ($, on) => {
  engine(on)
  await start($)
  const r: any = await $.prompt.submit({ text: '選擇題 好難' })
  expect(r.drop).toBeUndefined()
  expect(r.text).toBe('選擇題 好難')
})

test('設定檔 hidden：改成寫 HTML 註解；hide 也認', async ($, on) => {
  engine(on, { cfg: '{"probs":"hide"}' })
  await start($)
  const c = ctx(await $.prompt.submit({ text: '下一步' }))
  expect(c).toContain('<!-- 猜你選')
  expect(c).not.toContain('約 N%')
})

test('設定檔 off：不提機率，其他規則照附', async ($, on) => {
  engine(on, { cfg: '{"probs":"off"}' })
  await start($)
  const c = ctx(await $.prompt.submit({ text: '下一步' }))
  expect(c).not.toContain('約 N%')
  expect(c).not.toContain('猜你選')
  expect(c).toContain('推薦排第一')
})

test('設定檔壞掉：退回 show', async ($, on) => {
  engine(on, { cfg: '{壞掉' })
  await start($)
  expect(ctx(await $.prompt.submit({ text: '下一步' }))).toContain('約 N%')
})

test('排程與 subagent 通知不附規則', async ($, on) => {
  engine(on)
  await start($)
  const r: any = await $.prompt.submit({ text: '排程跑完了', origin: { kind: 'task-notification' } } as any)
  expect(ctx(r)).toBe('')
})

test('hook 出錯（開關存不進去）：寫錯誤檔、不印字，prompt 照樣送出', async ($, on) => {
  const { errLog } = engine(on, { storeThrows: true })
  await start($)
  const r: any = await $.prompt.submit({ text: '選擇題：關' })
  expect(r.drop).toBeUndefined()
  expect(r.text).toBe('選擇題：關')
  const lines = errLog()
  expect(lines.length).toBeGreaterThan(1)
  expect(lines[lines.length - 1]).toContain('prompt.submit')
  expect(lines[lines.length - 1]).toContain('\tthrow\t')
})
