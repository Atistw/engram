import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

const MIN = 60_000
const HOME = 'D:/Users/Someone'
const CFG = `${HOME}/.claude/cache-keepalive.json`
// 指定時區的牆上時間 → 毫秒（例如 utc(8, …) 是 UTC+8 的 12:00）
const at = (off: number, y: number, m: number, d: number, h: number, mi = 0) => Date.UTC(y, m - 1, d, h - off, mi)
// 本機時區的牆上時間 → 毫秒（測沒有 utcOffset 的預設值）
const local = (y: number, m: number, d: number, h: number, mi = 0) => new Date(y, m - 1, d, h, mi).getTime()
// 2026-10-27 是週二、2026-10-31 是週六
const TPE = JSON.stringify({ utcOffset: 8 })

const BAND = {
  plugin: 'cache-keepalive',
  component: 'AbovePrompt',
  props: { hasSurvey: false, isWorking: false, maxRows: 10, bodyColumns: 60 },
} as const

const slash = (p: string) => p.split(String.fromCharCode(92)).join('/')

// 底層代表引擎：時鐘、假家目錄、記憶體裡的檔案（設定檔、事件記錄、錯誤檔）、記下 toast 與 fork
function world(on: On, now: number, cfg: string | null = null) {
  const clock = mock.clock(on, { now })
  const forks: string[] = []
  const toasts: string[] = []
  const files: Record<string, string> = {}
  if (cfg !== null) files[CFG] = cfg
  on('env.get', (_: any, e: any) => ({ value: e.name === 'USERPROFILE' ? String.raw`D:\Users\Someone` : undefined }) as any)
  on('fs.read', (_: any, e: any) => {
    const v = files[slash(e.path)]
    if (v === undefined) throw new Error('ENOENT')
    return { value: v } as any
  })
  on('fs.write', (_: any, e: any) => {
    files[slash(e.path)] = e.text
    return { value: undefined } as any
  })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('turn.start', () => ({ turnId: 't1' }))
  on('turn.complete', () => ({ text: '' }))
  on('prompt.submit', (_, e) => ({ text: e.text }))
  on('command.register', () => ({ value: undefined }) as any)
  on('ui.toast', (_, e) => {
    toasts.push(String(e.text))
    return { value: undefined }
  })
  on('ui.status', () => ({ value: undefined }))
  on('model.fork', (_, e) => {
    forks.push(e.prompt)
    return {
      value: {
        isAnswered: true,
        text: 'ok',
        usage: { input_tokens: 20, output_tokens: 2, cache_read_input_tokens: 150_000, cache_creation_input_tokens: 0 },
      },
    }
  })
  return { clock, forks, toasts, files }
}

async function idleAfterTurn($: any, clock: { advance: (ms: number) => Promise<void> }) {
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.turn.complete({ answer: 'x', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })
  await clock.advance(0)
}

test('重啟後還原過期活動時間，不誤發保活', async ($, on) => {
  const now = at(8, 2026, 10, 27, 12, 0)
  const { clock, forks, toasts } = world(on, now, TPE)
  on('session.id', () => ({ value: 'sess-a' }) as any)
  on('store.get', () => ({ value: now - 105 * MIN }) as any)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(54 * MIN)
  expect(toasts.length + forks.length).toBe(0)
})

test('成功保活寫入時間檔', async ($, on) => {
  const { clock, files } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  on('session.id', () => ({ value: 'sess-b' }) as any)
  await idleAfterTurn($, clock)
  await clock.advance(54 * MIN)
  expect(JSON.parse(files[`${HOME}/.claude/keepalive-ping.json`])['sess-b']).toBeGreaterThan(0)
})

test('平日午休：50 分鐘詢問，3 分鐘沒按自動保活', async ($, on) => {
  const { clock, forks, toasts } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)

  await clock.advance(49 * MIN)
  expect(toasts.length).toBe(0)

  await clock.advance(1.5 * MIN)
  expect(toasts.length).toBe(1)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect((await ui.find({ type: 'Text', text: /要保留/ }))?.text).toContain('沒按就自動保留')
  await ui.unmount()

  await clock.advance(3.5 * MIN)
  expect(forks.length).toBe(1)
  expect(forks[0]).toContain('不是使用者的訊息')

  // 保活成功後重新計時：再過 50 分鐘才問下一次
  await clock.advance(45 * MIN)
  expect(toasts.length).toBe(1)
  await clock.advance(10 * MIN)
  expect(toasts.length).toBe(2)
})

test('按「這個對話不要」後不再發動', async ($, on) => {
  const { clock, forks } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)
  await clock.advance(51 * MIN)

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'decline' })
  await ui.unmount()

  await clock.advance(120 * MIN)
  expect(forks.length).toBe(0)
})

test('/keepalive off 後不發動，on 後恢復', async ($, on) => {
  const { clock, forks } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)

  const off = await $.command.run({ command: 'keepalive', args: 'off' })
  expect(off.text).toContain('已關閉')
  await clock.advance(120 * MIN)
  expect(forks.length).toBe(0)

  const status = await $.command.run({ command: 'keepalive', args: 'status' })
  expect(status.text).toContain('關閉')

  const onRes = await $.command.run({ command: 'keepalive', args: 'on' })
  expect(onRes.text).toContain('已開啟')
})

test('按「保留」立刻保活', async ($, on) => {
  const { clock, forks } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)
  await clock.advance(51 * MIN)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  await ui.press({ key: 'keep' })
  await ui.unmount()
  expect(forks.length).toBe(1)
})

test('預設時段（本機時區）：週六不發動', async ($, on) => {
  const { clock, forks, toasts } = world(on, local(2026, 10, 31, 12, 0))
  await idleAfterTurn($, clock)
  await clock.advance(70 * MIN)
  expect(toasts.length + forks.length).toBe(0)
})

test('預設時段（本機時區）：平日午休會保活', async ($, on) => {
  const { clock, forks } = world(on, local(2026, 10, 27, 12, 0))
  await idleAfterTurn($, clock)
  await clock.advance(54 * MIN)
  expect(forks.length).toBe(1)
})

test('預設時段（本機時區）：平日 17:30 閒置，18:00 後不再保活', async ($, on) => {
  const { clock, forks, toasts } = world(on, local(2026, 10, 27, 17, 30))
  await idleAfterTurn($, clock)
  await clock.advance(70 * MIN)
  expect(toasts.length + forks.length).toBe(0)
})

test('設定檔改時段：08:00-20:00（UTC+8），19:00 閒置仍保活', async ($, on) => {
  const { clock, forks } = world(on, at(8, 2026, 10, 27, 18, 50), JSON.stringify({ utcOffset: 8, start: '08:00', end: '20:00' }))
  await idleAfterTurn($, clock)
  await clock.advance(54 * MIN)
  expect(forks.length).toBe(1)
})

test('設定檔改工作日：只開週六，週六會保活', async ($, on) => {
  const cfg = JSON.stringify({ utcOffset: 8, days: [6] })
  const sat = world(on, at(8, 2026, 10, 31, 12, 0), cfg)
  await idleAfterTurn($, sat.clock)
  await sat.clock.advance(54 * MIN)
  expect(sat.forks.length).toBe(1)
})
test('設定檔改工作日：只開週六，週二不會', async ($, on) => {
  const { clock, forks, toasts } = world(on, at(8, 2026, 10, 27, 12, 0), JSON.stringify({ utcOffset: 8, days: [6] }))
  await idleAfterTurn($, clock)
  await clock.advance(70 * MIN)
  expect(toasts.length + forks.length).toBe(0)
})

test('設定檔 utcOffset 換時區：UTC-5 的 12:00 會保活', async ($, on) => {
  const { clock, forks } = world(on, at(-5, 2026, 10, 27, 12, 0), JSON.stringify({ utcOffset: -5 }))
  await idleAfterTurn($, clock)
  await clock.advance(54 * MIN)
  expect(forks.length).toBe(1)
})
test('同一刻用 UTC+8 看是凌晨 01:00：不發動', async ($, on) => {
  const { clock, forks, toasts } = world(on, at(-5, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)
  await clock.advance(70 * MIN)
  expect(toasts.length + forks.length).toBe(0)
})

test('設定檔 enabled: false：不詢問、不保活，status 寫出已停用', async ($, on) => {
  const { clock, forks, toasts } = world(on, at(8, 2026, 10, 27, 12, 0), JSON.stringify({ enabled: false, utcOffset: 8 }))
  await idleAfterTurn($, clock)
  await clock.advance(70 * MIN)
  expect(toasts.length + forks.length).toBe(0)
  const r = await $.command.run({ command: 'keepalive', args: 'status' })
  expect(r.text).toContain('設定檔已停用')
})

test('設定檔壞掉或欄位不合法：用預設值（平日 09:00-18:00），不當機', async ($, on) => {
  const { clock, forks } = world(on, local(2026, 10, 27, 12, 0), JSON.stringify({ start: '9點', end: 25, days: [1, 9], utcOffset: 'x' }))
  await idleAfterTurn($, clock)
  await clock.advance(54 * MIN)
  expect(forks.length).toBe(1)
  const r = await $.command.run({ command: 'keepalive', args: 'status' })
  expect(r.text).toContain('週一二三四五 09:00-18:00（本機時區）')
})
test('設定檔不是 JSON：用預設值', async ($, on) => {
  const { clock, forks } = world(on, local(2026, 10, 27, 12, 0), '{not json')
  await idleAfterTurn($, clock)
  await clock.advance(54 * MIN)
  expect(forks.length).toBe(1)
})

// 出錯記錄：hook 出錯要寫 ~/.claude/mod-errors/cache-keepalive_<日期>.txt，照原樣放行，不印字
test('hook 出錯（指令註冊失敗）：寫錯誤檔，session.start 照樣往下交，不跳 toast', async ($, on) => {
  mock.clock(on, { now: at(8, 2026, 10, 27, 12, 0) })
  const files: Record<string, string> = {}
  const toasts: string[] = []
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? String.raw`D:\Users\Someone` : undefined }) as any)
  on('fs.read', (_$: any, e: any) => {
    const v = files[slash(e.path)]
    if (v === undefined) throw new Error('ENOENT')
    return { value: v } as any
  })
  on('fs.write', (_$: any, e: any) => {
    files[slash(e.path)] = e.text
    return { value: undefined } as any
  })
  on('ui.toast', (_: any, e: any) => {
    toasts.push(String(e.text))
    return { value: undefined } as any
  })
  on('command.register', () => {
    throw new Error('register 壞了')
  })
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  const r: any = await $.session.start({ cwd: '/x', surface: 'desktop', isInteractive: true })
  expect(r.cwd).toBe('/x')
  const hit = Object.entries(files).find(([p]) => p.startsWith(`${HOME}/.claude/mod-errors/cache-keepalive_`))
  const [count, last] = String(hit?.[1] ?? '').trim().split('\n')
  expect(count).toBe('1')
  expect(last).toContain('session.start')
  expect(last).toContain('\tthrow\t')
  expect(toasts.length).toBe(0)
})

// 送出被 UserPromptSubmit hook 擋下時 turn 根本沒開始；忙碌旗標若靠 prompt.submit 設定會卡死、之後不再保活
test('送出被擋（只有 prompt.submit、沒有 turn）：之後照樣詢問並保活', async ($, on) => {
  const { clock, forks, toasts } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)
  await $.prompt.submit({ text: '被擋下的訊息' })
  await clock.advance(51 * MIN)
  expect(toasts.length).toBe(1)
  await clock.advance(3.5 * MIN)
  expect(forks.length).toBe(1)
})

test('/keepalive status 顯示工作時段、計時器跳動、等待狀態與下次詢問時間', async ($, on) => {
  const { clock } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)
  await clock.advance(5 * MIN)
  const r = await $.command.run({ command: 'keepalive', args: 'status' })
  expect(r.text).toContain('週一二三四五 09:00-18:00（UTC+8）')
  expect(r.text).toContain('計時器：12:05 跳動')
  expect(r.text).toContain('12:50 起詢問')
  expect(r.text).toContain('等待中')
  expect(r.text).toContain('尚未保活過')
})

test('turn 開始後沒收到結束（被中斷）：20 分鐘後不再算忙碌，仍會保活', async ($, on) => {
  const { clock, forks } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)
  await $.turn.start({ text: '開始了就沒結束', turnId: 't2' })
  await clock.advance(19 * MIN)
  expect(forks.length).toBe(0)
  await clock.advance(36 * MIN)
  expect(forks.length).toBe(1)
})

test('子代理的 turn 事件不影響主對話的忙碌與活動時間', async ($, on) => {
  const { clock, toasts } = world(on, at(8, 2026, 10, 27, 12, 0), TPE)
  await idleAfterTurn($, clock)
  await clock.advance(40 * MIN)
  await $.turn.complete({ answer: 'x', durationMs: 1, isAborted: false, turnId: 'a1', reason: 'answer', agentId: 'sub' })
  await clock.advance(11 * MIN)
  expect(toasts.length).toBe(1)
})

test('保活的 fork 丟錯：寫錯誤檔與事件記錄，status 顯示失敗，不拖垮計時器', async ($, on) => {
  const files: Record<string, string> = { [CFG]: TPE }
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? 'D:/Users/Someone' : undefined }) as any)
  on('fs.write', (_$: any, e: any) => {
    files[slash(e.path)] = e.text
    return { value: undefined } as any
  })
  on('fs.read', (_$: any, e: any) => {
    const t = files[slash(e.path)]
    if (t === undefined) throw new Error('ENOENT')
    return { value: t } as any
  })
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('turn.start', () => ({ turnId: 't1' }))
  on('turn.complete', () => ({ text: '' }))
  on('prompt.submit', (_: any, e: any) => ({ text: e.text }))
  on('command.register', () => ({ value: undefined }) as any)
  on('ui.toast', () => ({ value: undefined }))
  on('ui.status', () => ({ value: undefined }))
  on('model.fork', () => {
    throw new Error('fork 壞了')
  })
  const clock = mock.clock(on, { now: at(8, 2026, 10, 27, 12, 0) })
  await idleAfterTurn($, clock)
  for (let i = 0; i < 58; i++) await clock.advance(MIN)

  const status = await $.command.run({ command: 'keepalive', args: 'status' })
  expect(status.text).toContain('失敗')
  const err = Object.entries(files).find(([k]) => k.startsWith(`${HOME}/.claude/mod-errors/cache-keepalive_`))?.[1]
  expect(String(err)).toContain('ping')
  const log = files[`${HOME}/.claude/keepalive.log`]
  expect(log).toContain('\task\t')
  expect(log).toContain('\tping\t')
})
