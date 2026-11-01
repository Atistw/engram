import { atom, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { ChoiceState } from '../types'

// choice-mode：每輪在你的提問後面附一段「選擇題規則」，讓 AI 要你做決定時照固定格式寫
// （推薦排第一、每個選項附機率、反對理由有根據才寫、你說「你決定」才代做、守門題不代做）。
// 規則靠每輪附加的 context 生效，不動系統提示、不破壞快取。說明見同資料夾 README.md 與 docs/分身做法.md。
// 開關：輸入框打「選擇題：關」「選擇題：開」，或 /choice 切換；開關狀態跨 session 記住。
// 機率顯示方式讀 ~/.claude/choice-mode.json 的 probs（show／hidden／off），沒有設定檔就是 show。

const MOD = 'choice-mode'
const REF = { plugin: 'choice-mode', key: 'state' } as const
const DEFAULT: ChoiceState = { on: true }
const STATE = atom(REF, DEFAULT)

const SWITCH = /^\/?(?:選擇題|choice)\s*[:：\s]\s*(開|關|on|off)$/i
const SKIP_ORIGIN = ['task-notification', 'scheduled-trigger', 'peer', 'sdk']

type Probs = 'show' | 'hidden' | 'off'

const PROBS_LINE: Record<Probs, string> = {
  show: '每個選項後附「約 N%」（猜我選它的機率），最後加一行「其他（不選這幾個）約 N%」，合計 100。',
  hidden: '機率不要寫在選項後面：回覆最後加一行 <!-- 猜你選 A=70 B=10 其他=20 -->，合計 100。',
  off: '',
}

function rule(probs: Probs): string {
  return [
    '[溝通模式：選擇題] 需要我決定時，一次只問一題，選項最多 4 個（A/B/C/D），每個一行，寫成「A：說明」（字母後面一定要有冒號，封存才抓得到）；你的推薦排第一並附一句理由，推薦那一行在選項後面加「（推薦）」。',
    PROBS_LINE[probs],
    '有出處（或標[臆測]）、成立時會改變選擇的反對理由才寫「最強反對理由」，沒有就不寫，不要湊。',
    '你猜我最可能選的跟推薦不同時，另寫一行「我猜你會選 X」。',
    '碰到我自己訂的重大決策規則或已知盲點：題目開頭標〔守門〕、引用條款，要我說「動用例外」，不可代做。',
    '我說「你決定」就照你猜我最可能選的那個直接做，並說做了哪個（守門題除外）。',
    '我回一個字母就算決定，不要再追問細節；低風險的細節自己定。選項只放回答原題的路。',
  ]
    .filter(Boolean)
    .join('')
}

const slash = (p: string) => p.replace(/\\/g, '/')

async function homeDir($: any): Promise<string> {
  return slash(((await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) || '') as string)
}

// 設定檔讀不到、格式錯誤、值不認得，一律當 show。hide 當 hidden 的別名（與 prediction_seal 的設定檔一致）。
async function probsMode($: any): Promise<Probs> {
  try {
    const home = await homeDir($)
    if (!home) return 'show'
    const raw = JSON.parse(String(await $.fs.read(`${home}/.claude/choice-mode.json`)))?.probs
    const m = raw === 'hide' ? 'hidden' : raw
    return m === 'hidden' || m === 'off' || m === 'show' ? m : 'show'
  } catch {
    return 'show'
  }
}

async function readState($: any): Promise<ChoiceState> {
  const got = await $.state.get(REF)
  return { ...DEFAULT, ...(got?.value ?? {}) }
}

async function setOn($: any, on: boolean): Promise<void> {
  await update($, STATE, (s: ChoiceState) => ({ ...DEFAULT, ...s, on }))
  $.ui.status(on ? '選擇題' : undefined)
  await $.store.set('on', on ? 'on' : 'off') // 存不進去就丟出去，由 hook 的 .catch 記錯；本 session 的開關已生效
}

const withContext = (e: any, s: string) => (s ? [...(e.context ?? []), s] : e.context)

// 出錯記錄：mod 出錯時引擎只寫 debug 日誌，對話裡看不到。每個 hook 的 .catch 先把錯誤寫進
// ~/.claude/mod-errors/choice-mode_<日期>.txt，再照原樣放行；不印字，不污染對話。
// 檔案第一行是當天累計次數，其後留最近 5 筆；記錄本身出錯一律忽略。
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

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    try {
      await $.command.register({ name: 'choice', description: '切換選擇題模式（開／關）' })
    } catch {}
    try {
      const saved = await $.store.get('on')
      await setOn($, saved !== 'off')
    } catch {}
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'session.start', next.error)
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    if (e.command || e.isMeta) return next(e)
    const sw = SWITCH.exec(e.text.trim())
    if (sw) {
      const want = /^(開|on)$/i.test(sw[1])
      await setOn($, want)
      return { drop: want ? '選擇題模式已開。' : '選擇題模式已關。' }
    }
    if (SKIP_ORIGIN.includes(e.origin?.kind ?? '')) return next(e)
    const st = await readState($)
    if (!st.on) return next(e)
    return next({ ...e, context: withContext(e, rule(await probsMode($))) })
  }).catch(async ($, e, next) => {
    await logModError($, 'prompt.submit', next.error)
    return next(e)
  })

  on('command.run', { command: 'choice' }, async $ => {
    const st = await readState($)
    await setOn($, !st.on)
    return { text: !st.on ? '選擇題模式已開。' : '選擇題模式已關。' }
  }).catch(async ($, e, next) => {
    await logModError($, 'command.run', next.error)
    return next(e)
  })
}
