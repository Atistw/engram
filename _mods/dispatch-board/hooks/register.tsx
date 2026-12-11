import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { Board, Item, Row, SessionFile } from '../types'

// 跨 session 派工看板（2026-11-22 <使用者> 要「整體的進度，有可能跨session」）。
// 每個 session 只寫自己的 ~/.claude/state/dispatch-board/<session>.json，互不搶寫；
// 窗格每 15 秒讀整個資料夾合併顯示。
// ponytail: 預估＝同 kind 已完成工作的耗時中位數，沒有歷史就不估；要更準再按 prompt 長度分桶。
const PANE = 'dispatch-board'
const MOD = 'dispatch-board'
const REFRESH_MS = 15_000
const MIN = 60_000
const STALE_MS = 6 * 60 * MIN // 跑超過 6 小時、session 又沒動靜，視為中斷
const DONE_SHOW_MS = 2 * 60 * MIN // 窗格顯示最近 2 小時完成的
const KEEP_DONE = 40 // 每個 session 檔留最近 40 筆完成紀錄，給預估用

const board = atom({ plugin: 'dispatch-board', key: 'board' } as const, { rows: [], loadedAt: 0, error: '' }, { shape: 'board-1' })

const median = (xs: number[]): number | null => {
  if (xs.length === 0) return null
  const s = [...xs].sort((a, b) => a - b)
  return s[Math.floor(s.length / 2)] ?? null
}

// 純函式：把所有 session 檔合成窗格的列。測試直接打這裡。
export function summarize(files: SessionFile[], now: number, mine: string): Row[] {
  const durations: Record<string, number[]> = {}
  for (const f of files)
    for (const it of f.items)
      if (it.status === 'completed' && it.endedAt) (durations[it.kind] ??= []).push(it.endedAt - it.startedAt)
  const rows: (Row & { key: number })[] = []
  for (const f of files)
    for (const it of f.items) {
      const end = it.endedAt ?? now
      if (it.status !== 'running' && now - end > DONE_SHOW_MS) continue
      const eta = median(durations[it.kind] ?? [])
      const stale = it.status === 'running' && now - it.startedAt > STALE_MS && now - f.updatedAt > STALE_MS
      rows.push({
        session: f.session,
        where: f.where,
        label: it.label,
        kind: it.kind,
        status: stale ? 'stale' : it.status,
        elapsedMin: Math.round((end - it.startedAt) / MIN),
        etaMin: eta === null ? null : Math.max(1, Math.round(eta / MIN)),
        isMine: f.session === mine,
        key: it.status === 'running' ? it.startedAt : -end, // 跑中：先派的在前；完成：最近完成的在前
      })
    }
  const order = (r: Row) => (r.status === 'running' ? 0 : r.status === 'stale' ? 1 : 2)
  return rows.sort((a, b) => order(a) - order(b) || a.key - b.key).map(({ key, ...r }) => r)
}

// 本 session 的紀錄（模組變數，reload 後從自己的檔讀回）
let me: SessionFile | null = null
let dir = ''
let ticking = false // 本模組副本是否已建 15 秒計時器；重載後歸 false

async function home($: any): Promise<string> {
  return String((await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) || '').replace(/\\/g, '/')
}

async function ensureMe($: any): Promise<SessionFile> {
  if (me) return me
  const h = await home($)
  dir = `${h}/.claude/state/dispatch-board`
  const id = await $.session.id()
  const cwd = String(await $.session.cwd()).replace(/\\/g, '/')
  const where = cwd.split('/').filter(Boolean).pop() ?? ''
  try {
    me = JSON.parse(String(await $.fs.read(`${dir}/${id}.json`)))
  } catch {
    me = { session: id, where, updatedAt: 0, items: [] }
  }
  return me!
}

async function save($: any): Promise<void> {
  if (!me) return
  const running = me.items.filter(i => i.status === 'running')
  const done = me.items.filter(i => i.status !== 'running').slice(-KEEP_DONE)
  me.items = [...done, ...running]
  me.updatedAt = await $.clock.now()
  // session.start 時視窗可能還是預熱的 spare-xxx，資料夾之後才換成真的；每次存檔重抓，跟 usage-band 寫的一致
  const cwd = String(await $.session.cwd().catch(() => '')).replace(/\\/g, '/')
  me.where = cwd.split('/').filter(Boolean).pop() || me.where
  await $.fs.write(`${dir}/${me.session}.json`, JSON.stringify(me))
}

async function start($: any, it: Omit<Item, 'startedAt' | 'status'>): Promise<void> {
  const f = await ensureMe($)
  f.items.push({ ...it, startedAt: await $.clock.now(), status: 'running' })
  await save($)
  await load($)
}

async function finish($: any, id: string, status: Item['status']): Promise<void> {
  const f = await ensureMe($)
  const it = f.items.find(i => i.id === id && i.status === 'running')
  if (!it) return
  it.status = status
  it.endedAt = await $.clock.now()
  await save($)
  await load($)
}

async function load($: any): Promise<void> {
  try {
    const f = await ensureMe($)
    const files: SessionFile[] = []
    for (const ent of await $.fs.list(dir).catch(() => [])) {
      if (ent.kind !== 'file' || !ent.name.endsWith('.json')) continue
      try {
        files.push(JSON.parse(String(await $.fs.read(`${dir}/${ent.name}`))))
      } catch {} // 別的 session 正在寫，下一輪再讀
    }
    if (!files.some(x => x.session === f.session)) files.push(f)
    const now = await $.clock.now()
    await update($, board, () => ({ rows: summarize(files, now, f.session), loadedAt: now, error: '' }))
  } catch (err: any) {
    await update($, board, b => ({ ...b, error: String(err?.message ?? err) }))
  }
}

// 出錯記錄：照 todo-pane 的做法寫 ~/.claude/mod-errors/dispatch-board_<日期>.txt，scripts/hook_health.py 會掃
async function logModError($: any, event: string, err: any): Promise<void> {
  try {
    const h = await home($)
    if (!h) return
    const day = new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 10)
    const path = `${h}/.claude/mod-errors/${MOD}_${day}.txt`
    let count = 0
    let recent: string[] = []
    try {
      const old = String(await $.fs.read(path)).split('\n')
      count = Number(old[0]) || 0
      recent = old.slice(1).filter(Boolean)
    } catch {}
    const line = [new Date().toISOString(), event, err?.kind ?? '?', String(err?.message ?? '').replace(/\s+/g, ' ').slice(0, 200)].join('\t')
    await $.fs.write(path, [String(count + 1), ...[...recent, line].slice(-5)].join('\n') + '\n')
  } catch {}
}

const clip = (s: string, n = 40) => (s.length > n ? s.slice(0, n) + '…' : s)
const firstLine = (s: unknown) => clip(String(s ?? '').split('\n').find(l => l.trim()) ?? '')

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'board', description: '打開派工看板（所有 session 的子代理與外派進度）' })
    await load($)
    void $.ui.open({ id: PANE, title: '派工看板' })
    ticking = true
    $.clock.every(REFRESH_MS, () => void load($))
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'session.start', next.error)
    return next(e)
  })

  // 熱重載會停掉 every、模組變數歸零；每輪開始時發現沒在跳就補建（同 cache-keepalive 的做法）
  on('turn.start', async ($, e, next) => {
    if (!ticking) {
      ticking = true
      $.clock.every(REFRESH_MS, () => void load($))
      await load($)
    }
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'turn.start', next.error)
    return next(e)
  })

  on('command.run', { command: 'board' }, async $ => {
    await load($)
    await $.ui.open({ id: PANE, title: '派工看板' })
    return { text: '派工看板已打開。' }
  })

  // Claude 子代理：spawn 記開始，report 記結束（背景與前景都會觸發）
  on('agent.spawn', async ($, e, next) => {
    const r: any = await next(e)
    if (r?.agentId) await start($, { id: r.agentId, kind: `agent:${e.subagentType}`, label: e.description || firstLine(e.prompt) })
    return r
  }).catch(async ($, e, next) => {
    await logModError($, 'agent.spawn', next.error)
    return next(e) // 已呼叫過時 next 會重放原結果，不重跑
  })

  on('agent.report', async ($, e, next) => {
    await finish($, e.agentId, e.status)
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'agent.report', next.error)
    return next(e)
  })

  // GPT／Gemini 外派：usage-band 自己回答那兩支工具、不往下傳，這裡收不到；起訖由 usage-band 寫 <session>.usage-band.json

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text } = $.ui.resolve(e)
    const b = await read($, board)
    const live = b.rows.filter(r => r.status === 'running' || r.status === 'stale')
    const done = b.rows.filter(r => r.status !== 'running' && r.status !== 'stale')
    const who = (r: Row) => `${r.isMine ? '本窗' : r.session.slice(0, 6)}｜${r.where}`
    const time = (r: Row) =>
      r.status === 'running'
        ? `已跑 ${r.elapsedMin} 分${r.etaMin === null ? '（無歷史，不估）' : `／預估約 ${r.etaMin} 分${r.elapsedMin > r.etaMin * 2 ? ' ⚠超時' : ''}`}`
        : r.status === 'stale'
          ? `跑了 ${r.elapsedMin} 分，可能中斷`
          : `${r.status === 'completed' ? '完成' : r.status === 'failed' ? '失敗' : '停止'}，花 ${r.elapsedMin} 分`
    const line = (r: Row) => (
      <Box flexDirection="column" marginBottom={1}>
        <Text bold={r.status === 'running'} dimColor={r.status !== 'running'} color={r.status === 'stale' || r.status === 'failed' ? 'red' : undefined}>
          {r.status === 'running' ? '● ' : r.status === 'stale' ? '✕ ' : '✓ '}
          {r.label || r.kind}
        </Text>
        <Text dimColor>
          {'   '}
          {r.kind}｜{who(r)}｜{time(r)}
        </Text>
      </Box>
    )
    return (
      <Box flexDirection="column">
        {b.error && <Text color="red">讀取出錯：{b.error}</Text>}
        <Text bold>進行中 {live.length}</Text>
        {live.length === 0 && <Text dimColor>目前沒有派出去的工作。</Text>}
        {live.map(line)}
        <Text bold>最近 2 小時完成 {done.length}</Text>
        {done.slice(0, 15).map(line)}
      </Box>
    )
  })
}
