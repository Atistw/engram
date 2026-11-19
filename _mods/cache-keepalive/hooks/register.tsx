import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, Timer } from 'claude-code'

import type { Ping } from '../types'

// cache-keepalive：主對話閒置將滿 1 小時前，先在輸入框上方詢問，3 分鐘沒按就用主對話快取發一次極短請求，
// 讓 prompt cache 不過期（過期後下一輪要整段重寫快取，貴又慢）。只在工作時段動作。
// 工作時段讀 ~/.claude/cache-keepalive.json（見同資料夾 README.md）；沒有設定檔就是本機時區、平日 09:00-18:00。
// 開關：/keepalive off｜on｜status，只影響目前這個對話。

const MOD = 'cache-keepalive'
const MIN = 60_000
// 以 prompt cache 存活 1 小時為前提：閒置 50 分鐘詢問，再 3 分鐘沒按就保活
const ASK_AFTER = 50 * MIN
const ASK_WINDOW = 3 * MIN
// 超過 58 分鐘視為快取可能已過期，不再保活（保活會變成整段重寫）
const TOO_LATE = 58 * MIN
const TICK = 30_000
// turn.start 之後超過這麼久還沒收到 turn.complete，視為沒收到（被中斷、worker 被換掉），不再當作忙碌
const BUSY_STALE = 20 * MIN
// 計時器超過這麼久沒跳動，視為已經消失，下一個 turn 事件重建
const TIMER_STALE = 3 * TICK

const lastActivityAt = atom({ plugin: 'cache-keepalive', key: 'lastActivityAt' } as const, null)
const askUntil = atom({ plugin: 'cache-keepalive', key: 'askUntil' } as const, null)
const isDeclined = atom({ plugin: 'cache-keepalive', key: 'isDeclined' } as const, false)
const lastPing = atom({ plugin: 'cache-keepalive', key: 'lastPing' } as const, null)
// 計時器最近一次跳動，與最近一次略過的原因：/keepalive status 看得到計時器還活著沒有
const tickAt = atom({ plugin: 'cache-keepalive', key: 'tickAt' } as const, null)
const tickNote = atom({ plugin: 'cache-keepalive', key: 'tickNote' } as const, null)

const PROMPT = '[cache-keepalive] 這是自動保活請求，用來延長 prompt cache，不是使用者的訊息。只回覆「ok」，不要做任何事。'

// 重載後歸零：重載只發生在 turn 結束後，此時本來就不忙
// 忙碌由 turn.start／turn.complete 判斷（用 prompt.submit 判斷的話，送出被 hook 擋下時 turn 不會開始，旗標會卡死）
let busySince: number | null = null
let isPinging = false
let timer: Timer | null = null
let lastTickWall = 0

const slash = (p: string) => p.replace(/\\/g, '/')

async function homeDir($: any): Promise<string> {
  return slash(((await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) || '') as string)
}

// 設定檔 ~/.claude/cache-keepalive.json，每項都可省略：
// { "enabled": true, "days": [1,2,3,4,5], "start": "09:00", "end": "18:00", "utcOffset": 8 }
// days：0＝週日…6＝週六。start／end：24 小時制 HH:MM，end 不含；end 早於 start 視為跨午夜。
// utcOffset：時區與 UTC 差幾小時（台北 8、紐約冬令 -5）；省略就用本機時區。
// 讀不到、格式錯誤、單項不合法：那一項用預設值。
type Conf = { enabled: boolean; days: number[]; start: number; end: number; utcOffset: number | null }
const DEFAULT_CONF: Conf = { enabled: true, days: [1, 2, 3, 4, 5], start: 9 * 60, end: 18 * 60, utcOffset: null }
let conf: Conf = DEFAULT_CONF
let confRaw = '\u0000'

function parseHHMM(v: unknown): number | null {
  if (typeof v !== 'string') return null
  const m = /^(\d{1,2}):(\d{2})$/.exec(v.trim())
  if (!m) return null
  const h = Number(m[1])
  const mi = Number(m[2])
  return h <= 24 && mi < 60 && h * 60 + mi <= 24 * 60 ? h * 60 + mi : null
}

async function loadConf($: any): Promise<Conf> {
  let raw = ''
  try {
    const home = await homeDir($)
    if (home) raw = String(await $.fs.read(`${home}/.claude/cache-keepalive.json`))
  } catch {
    raw = ''
  }
  if (raw === confRaw) return conf
  let c: Conf = { ...DEFAULT_CONF }
  try {
    const p = raw ? JSON.parse(raw) : {}
    if (typeof p?.enabled === 'boolean') c.enabled = p.enabled
    if (Array.isArray(p?.days)) {
      const d = p.days.filter((x: unknown) => Number.isInteger(x) && (x as number) >= 0 && (x as number) <= 6)
      if (d.length === p.days.length) c.days = d
    }
    const s = parseHHMM(p?.start)
    const e = parseHHMM(p?.end)
    if (s !== null) c.start = s
    if (e !== null) c.end = e
    if (typeof p?.utcOffset === 'number' && Number.isFinite(p.utcOffset) && Math.abs(p.utcOffset) <= 14) c.utcOffset = p.utcOffset
  } catch {
    c = { ...DEFAULT_CONF }
  }
  conf = c
  confRaw = raw
  return conf
}

// 把時間換成設定時區的「牆上時間」：回傳的 Date 用 getUTC* 讀
function wall(ms: number): Date {
  const offsetMin = conf.utcOffset !== null ? conf.utcOffset * 60 : -new Date(ms).getTimezoneOffset()
  return new Date(ms + offsetMin * MIN)
}

function isWorkHours(now: number) {
  const w = wall(now)
  if (!conf.days.includes(w.getUTCDay())) return false
  const m = w.getUTCHours() * 60 + w.getUTCMinutes()
  return conf.start <= conf.end ? m >= conf.start && m < conf.end : m >= conf.start || m < conf.end
}

function hhmm(ms: number) {
  const w = wall(ms)
  return `${String(w.getUTCHours()).padStart(2, '0')}:${String(w.getUTCMinutes()).padStart(2, '0')}`
}

// 出錯記錄：mod 出錯時引擎只寫 debug 日誌，對話裡看不到。每個 hook 的 .catch 先把錯誤寫進
// ~/.claude/mod-errors/cache-keepalive_<日期>.txt，再照原樣放行；不印字，不污染對話。
// 檔案第一行是當天累計次數，其後留最近 5 筆；scripts/hook_health.py 讀這個資料夾。記錄本身出錯一律忽略。
async function logModError($: any, event: string, err: any): Promise<void> {
  try {
    const home = await homeDir($)
    if (!home) return
    const d = new Date()
    const day = new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 10) // 本機日期
    const path = `${home}/.claude/mod-errors/${MOD}_${day}.txt`
    let count = 0
    let recent: string[] = []
    try {
      const old = String(await $.fs.read(path)).split('\n')
      count = Number(old[0]) || 0
      recent = old.slice(1).filter(Boolean)
    } catch {}
    const line = [d.toISOString(), event, err?.kind ?? '?', String(err?.message ?? '').replace(/\s+/g, ' ').slice(0, 200)].join('\t')
    await $.fs.write(path, [String(count + 1), ...[...recent, line].slice(-5)].join('\n') + '\n')
  } catch {}
}

// 事件記錄：~/.claude/keepalive.log，每行「時間 事件 對話 細節」，留最近 300 行。
// 只記有意義的事件（建立計時器、詢問、保活結果、忙碌過期、略過原因變化），不記每次跳動；
// 沒保活時看這個檔就知道計時器有沒有建、為什麼沒動。不含提問內容。記錄本身出錯一律忽略。
async function trace($: any, event: string, detail = ''): Promise<void> {
  try {
    const home = await homeDir($)
    if (!home) return
    const path = `${home}/.claude/keepalive.log`
    let lines: string[] = []
    try {
      lines = String(await $.fs.read(path)).split('\n').filter(Boolean)
    } catch {}
    const now = await $.clock.now()
    let sid = ''
    try {
      sid = String(await $.session.id()).slice(0, 8)
    } catch {}
    lines.push([wall(now).toISOString().slice(0, 19), event, sid, detail].join('\t'))
    await $.fs.write(path, lines.slice(-300).join('\n') + '\n')
  } catch {}
}

async function ping($: EngineInterface) {
  const startedAt = await $.clock.now()
  if (isPinging || isBusyAt(startedAt)) return
  isPinging = true
  try {
    await update($, askUntil, () => null)
    let result: Ping
    try {
      const r = await $.model.fork({ prompt: PROMPT })
      const now = await $.clock.now()
      const cacheRead = r.usage?.cache_read_input_tokens ?? 0
      result = r.isAnswered
        ? { at: now, cacheRead, isOk: cacheRead > 0, note: cacheRead > 0 ? '命中' : '未命中（快取已過期）' }
        : { at: now, cacheRead, isOk: false, note: `失敗：${r.reason}` }
    } catch (err: any) {
      // fork 本身丟錯：記錯、記成失敗，不拖垮計時器
      await logModError($, 'ping', err)
      result = { at: await $.clock.now(), cacheRead: 0, isOk: false, note: `失敗：${String(err?.message ?? err).slice(0, 60)}` }
    }
    await update($, lastPing, () => result)
    if (result.isOk) {
      await saveActivity($, result.at)
      await markPing($, result.at)
    }
    await trace($, 'ping', `${result.note}；讀 ${Math.round(result.cacheRead / 1000)}K`)
    $.ui.status(`快取保活 ${hhmm(result.at)} ${result.note}，讀 ${Math.round(result.cacheRead / 1000)}K tokens`)
  } finally {
    isPinging = false
  }
}

function isBusyAt(now: number) {
  return busySince !== null && now - busySince < BUSY_STALE
}

async function skip($: EngineInterface, note: string) {
  if ((await read($, tickNote)) !== note) {
    await update($, tickNote, () => note)
    await trace($, 'skip', note)
  }
}

async function tick($: EngineInterface) {
  const now = await $.clock.now()
  lastTickWall = now
  await update($, tickAt, () => now)
  await loadConf($)
  if (isPinging) return skip($, '保活進行中')
  if (isBusyAt(now)) return skip($, '忙碌中（turn 還沒結束）')
  if (busySince !== null) {
    busySince = null
    await trace($, 'busy-expired', `turn.start 後 ${BUSY_STALE / MIN} 分鐘沒收到 turn.complete，不再視為忙碌`)
  }
  if (!conf.enabled) {
    if ((await read($, askUntil)) !== null) await update($, askUntil, () => null)
    return skip($, '設定檔停用（enabled: false）')
  }
  if (await read($, isDeclined)) return skip($, '這個對話已關閉')
  const since = now - ((await read($, lastActivityAt)) ?? now)
  const until = await read($, askUntil)

  if (!isWorkHours(now) || since >= TOO_LATE) {
    if (until !== null) await update($, askUntil, () => null)
    return skip($, !isWorkHours(now) ? '非工作時段' : '閒置超過 58 分鐘，快取可能已過期')
  }
  if (until !== null) {
    if (now >= until) await ping($)
    return
  }
  if (since >= ASK_AFTER) {
    await update($, askUntil, () => now + ASK_WINDOW)
    await trace($, 'ask', `閒置 ${Math.round(since / MIN)} 分鐘，${hhmm(now + ASK_WINDOW)} 自動保活`)
    $.ui.toast(`閒置 ${Math.round(since / MIN)} 分鐘，${hhmm(now + ASK_WINDOW)} 自動保活快取（輸入框上方可取消）`)
    return
  }
  return skip($, `等待中（上次活動 ${hhmm(now - since)}，滿 ${ASK_AFTER / MIN} 分鐘詢問）`)
}

const STORE_PREFIX = 'lastActivity:'
const STORE_KEEP = 40
async function saveActivity($: EngineInterface, at: number) {
  await update($, lastActivityAt, () => at)
  try {
    const key = STORE_PREFIX + String(await $.session.id())
    await $.store.delete(key)
    await $.store.set(key, at)
    const keys = (await $.store.keys()).filter(k => k.startsWith(STORE_PREFIX))
    for (const k of keys.slice(0, Math.max(0, keys.length - STORE_KEEP))) await $.store.delete(k)
  } catch (err) { await logModError($, 'saveActivity', err) }
}
async function restoreActivity($: EngineInterface): Promise<number | null> {
  try {
    const v = await $.store.get(STORE_PREFIX + String(await $.session.id()))
    return typeof v === 'number' ? v : null
  } catch { return null }
}
async function markPing($: EngineInterface, at: number) {
  try {
    const home = await homeDir($)
    if (!home) return
    const path = `${home}/.claude/keepalive-ping.json`
    let map: Record<string, number> = {}
    try { const old = JSON.parse(String(await $.fs.read(path))); if (old && typeof old === 'object' && !Array.isArray(old)) map = old } catch {}
    const sid = String(await $.session.id())
    delete map[sid]
    map[sid] = at
    await $.fs.write(path, JSON.stringify(Object.fromEntries(Object.entries(map).slice(-40))) + '\n')
  } catch (err) { await logModError($, 'markPing', err) }
}

// 計時器只在 session.start 建一次的話，worker 被換掉或模組重載後它會悄悄消失（指令還在、保活不動）。
// 所以每個主對話的 turn 事件都檢查一次：超過 TIMER_STALE 沒跳動就取消舊的、重建。
async function ensureTimer($: EngineInterface, why: string) {
  const now = await $.clock.now()
  if (timer && lastTickWall && now - lastTickWall < TIMER_STALE) return
  const hadTimer = timer !== null
  timer?.cancel()
  timer = $.clock.every(TICK, () => {
    tick($).catch(err => logModError($, 'tick', err))
  })
  lastTickWall = now
  await trace($, hadTimer ? 'rearm' : 'arm', why)
}

async function decline($: EngineInterface) {
  await update($, isDeclined, () => true)
  await update($, askUntil, () => null)
  await trace($, 'decline')
  $.ui.status('快取保活：這個對話已關閉')
}

function fmtConf(c: Conf) {
  const names = ['日', '一', '二', '三', '四', '五', '六']
  const t = (m: number) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`
  const tz = c.utcOffset === null ? '本機時區' : `UTC${c.utcOffset >= 0 ? '+' : ''}${c.utcOffset}`
  return `工作時段：週${c.days.map(d => names[d]).join('')} ${t(c.start)}-${t(c.end)}（${tz}）${c.enabled ? '' : '，設定檔已停用'}`
}

async function statusText($: EngineInterface) {
  const now = await $.clock.now()
  await loadConf($)
  const declined = await read($, isDeclined)
  const last = await read($, lastPing)
  const lastTick = await read($, tickAt)
  const note = await read($, tickNote)
  const act = await read($, lastActivityAt)
  const parts = [`快取保活：${declined ? '關閉' : '開啟'}`, fmtConf(conf)]
  parts.push(
    lastTick === null
      ? '計時器：還沒跳動過'
      : `計時器：${hhmm(lastTick)} 跳動（${Math.round((now - lastTick) / MIN)} 分鐘前${now - lastTick > TIMER_STALE ? '，疑似已停' : ''}）`,
  )
  if (isBusyAt(now)) parts.push('忙碌中')
  if (act !== null) parts.push(`上次活動 ${hhmm(act)}，${hhmm(act + ASK_AFTER)} 起詢問`)
  if (note) parts.push(`目前狀態：${note}`)
  parts.push(last ? `上次保活 ${hhmm(last.at)} ${last.note}` : '尚未保活過')
  return parts.join('；')
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const now = await $.clock.now()
    if ((await read($, lastActivityAt)) === null) {
      const saved = await restoreActivity($)
      await update($, lastActivityAt, () => saved ?? now)
      if (saved !== null) await trace($, 'restore', `上次活動 ${hhmm(saved)}（重啟前）`)
    }
    await loadConf($)
    await ensureTimer($, 'session.start')
    await $.command.register({
      name: 'keepalive',
      description: '開關這個對話的快取保活：/keepalive off｜on｜status',
    })

    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'session.start', next.error)
    return next(e)
  })

  on('command.run', { command: 'keepalive' }, async ($, e) => {
    const arg = e.args.trim().toLowerCase()
    if (arg === 'off') {
      await decline($)
      return { text: '快取保活：這個對話已關閉（/keepalive on 可重新開啟）' }
    }
    if (arg === 'on') {
      await update($, isDeclined, () => false)
      await trace($, 'enable')
      return { text: '快取保活：這個對話已開啟' }
    }
    if (arg === '' || arg === 'status') {
      return { text: await statusText($) }
    }

    return { text: '用法：/keepalive off｜on｜status' }
  }).catch(async ($, e, next) => {
    await logModError($, 'command.run', next.error)
    return next(e)
  })

  // 只清詢問，不標記忙碌：送出可能被 UserPromptSubmit hook 擋下，這時 turn 不會開始
  on('prompt.submit', async ($, e, next) => {
    // 不擋使用者送出：清詢問失敗也照送
    await update($, askUntil, () => null).catch(() => undefined)

    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'prompt.submit', next.error)
    return next(e)
  })

  // 子代理的 turn 也會經過這兩個事件，只看主對話
  on('turn.start', async ($, e, next) => {
    if (e.agentId === undefined) {
      busySince = await $.clock.now()
      await ensureTimer($, 'turn.start')
    }

    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'turn.start', next.error)
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId === undefined) {
      busySince = null
      const now = await $.clock.now()
      await saveActivity($, now)
      await ensureTimer($, 'turn.complete')
    }

    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'turn.complete', next.error)
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const until = await read($, askUntil)
    if (e.props.hasSurvey || e.props.isWorking || until === null) return next(e)

    const { Box, Button, Text } = $.ui.resolve(e)

    return (
      <Box flexDirection="column">
        <Text>要保留這個對話的快取嗎？{hhmm(until)} 沒按就自動保留。</Text>
        <Box>
          <Button key="keep" label="保留" variant="primary" onPress={() => ping($)} />
          <Text> </Text>
          <Button key="decline" label="這個對話不要" onPress={() => decline($)} />
        </Box>
      </Box>
    )
  }).catch(async ($, e, next) => {
    await logModError($, 'ui.render', next.error)
    return next(e)
  })
}
