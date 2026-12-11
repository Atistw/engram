import { test, expect, mock } from 'claude-code/testing'

import { summarize } from './register'

const M = 60_000
const now = 1_000 * M

test('跨 session 合併：別窗跑中的看得到、預估取同類中位數、超久沒動靜標中斷', async () => {
  const a = {
    session: 'aaaaaaaa', where: 'vault', updatedAt: now,
    items: [
      { id: '1', kind: 'gpt:terra', label: '舊的', startedAt: now - 200 * M, endedAt: now - 190 * M, status: 'completed' as const }, // 10 分，已超過 2 小時不顯示
      { id: '2', kind: 'gpt:terra', label: '寫腳本', startedAt: now - 5 * M, status: 'running' as const },
    ],
  }
  const b = {
    session: 'bbbbbbbb', where: 'other', updatedAt: now - 500 * M,
    items: [
      { id: '3', kind: 'gpt:terra', label: '完成的', startedAt: now - 50 * M, endedAt: now - 30 * M, status: 'completed' as const }, // 20 分
      { id: '4', kind: 'gpt:terra', label: '再一個', startedAt: now - 40 * M, endedAt: now - 10 * M, status: 'completed' as const }, // 30 分
      { id: '5', kind: 'agent:Explore', label: '卡住的', startedAt: now - 400 * M, status: 'running' as const },
    ],
  }
  const rows = summarize([a, b], now, 'aaaaaaaa')
  expect(rows.map(r => r.label)).toEqual(['寫腳本', '卡住的', '再一個', '完成的'])
  expect(rows[0]!.isMine).toBe(true)
  expect(rows[0]!.etaMin).toBe(20) // 10、20、30 分的中位數
  expect(rows[1]!.status).toBe('stale')
  expect(rows[1]!.etaMin).toBe(null)
  expect(rows[1]!.session).toBe('bbbbbbbb')
})

// 2026-11-22 補：hook 層實跑。假檔案系統＋假時鐘，驗地點重抓、子代理起訖、熱重載補計時器。
const BS = String.fromCharCode(92) // Windows 反斜線
const win = (...p: string[]) => p.join(BS)
const HOME = 'D:/Users/Someone'
const DIR = `${HOME}/.claude/state/dispatch-board`

function world(on: any, opts: { cwd: () => string; sid?: string }) {
  const files: Record<string, string> = {}
  const sl = (p: string) => p.split(String.fromCharCode(92)).join('/')
  let lists = 0
  on('env.get', (_$: any, e: any) => ({ value: e.name === 'USERPROFILE' ? win('D:', 'Users', 'Someone') : undefined }) as any)
  on('session.id', () => ({ value: opts.sid ?? 'sess-me' }) as any)
  on('session.cwd', () => ({ value: opts.cwd() }) as any)
  on('fs.write', (_$: any, e: any) => {
    files[sl(e.path)] = e.text
    return { value: undefined } as any
  })
  on('fs.read', (_$: any, e: any) => {
    const t = files[sl(e.path)]
    if (t === undefined) throw new Error('ENOENT')
    return { value: t } as any
  })
  on('fs.list', (_$: any, e: any) => {
    lists++
    const pre = sl(e.path) + '/'
    return { value: Object.keys(files).filter(k => k.startsWith(pre)).map(k => ({ kind: 'file', name: k.slice(pre.length) })) } as any
  })
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('turn.start', () => ({ turnId: 't1' }))
  on('command.register', () => ({ value: undefined }) as any)
  on('ui.open', () => ({ value: { isPlaced: true } }) as any)
  on('agent.spawn', () => ({ model: 'haiku', agentId: 'ag1' }) as any)
  on('agent.report', (_$: any, e: any) => ({ text: e.text }) as any)
  const clock = mock.clock(on, { now: now })
  return { files, clock, lists: () => lists, mine: () => JSON.parse(files[`${DIR}/${opts.sid ?? 'sess-me'}.json`] ?? 'null') }
}

test('地點：開窗時是預熱的 spare-xxx，之後換成真資料夾，存檔時改寫成真名', async ($, on) => {
  let cwd = win('C:', 'Users', 'Someone', 'spare-S01RlY')
  const w = world(on, { cwd: () => cwd })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  cwd = win('C:', 'Users', 'Someone', 'OneDrive', 'engram')
  await $.agent.spawn({ subagentType: 'Explore', description: '找檔案', prompt: 'x' } as any)
  expect(w.mine().where).toBe('engram')
  expect(w.mine().items[0].status).toBe('running')
  expect(w.mine().items[0].kind).toBe('agent:Explore')
  expect(w.mine().items[0].label).toBe('找檔案')
})

test('子代理收工：report 寫入結束時間與狀態', async ($, on) => {
  const w = world(on, { cwd: () => 'C:/x/vault' })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.agent.spawn({ subagentType: 'Explore', description: '找檔案', prompt: 'x' } as any)
  await w.clock.advance(3 * M)
  await $.agent.report({ agentId: 'ag1', status: 'completed', text: 'ok' } as any)
  const it = w.mine().items[0]
  expect(it.status).toBe('completed')
  expect(it.endedAt - it.startedAt).toBe(3 * M)
})

test('熱重載：沒經過 session.start 直接 turn.start，會補建 15 秒自動更新', async ($, on) => {
  const w = world(on, { cwd: () => 'C:/x/vault' })
  await $.turn.start({} as any)
  const after = w.lists()
  await w.clock.advance(15_000)
  expect(w.lists()).toBeGreaterThan(after)
  const one = w.lists()
  await $.turn.start({} as any) // 已在跳就不重複建
  await w.clock.advance(15_000)
  expect(w.lists() - one).toBe(1)
})
