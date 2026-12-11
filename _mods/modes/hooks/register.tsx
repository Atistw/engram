import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { Sel } from '../types'

// 兩個可切換的槽（溝通、工作流）。規則靠每輪附在 prompt 後面的 context 生效（不動系統提示，不破壞快取）；常駐規則在 style_nudge.sh。
// 切換方式：在輸入框打「溝通：選擇題」「工作：借鏡」「工作：關」，或打「模式」開窗格按按鈕。
// 打 /mode（或「模式」）開窗格：和 todo-pane 同做法，註冊指令並保留文字攔截當備援。

type Slot = 'talk' | 'work'
type Mode = { id: string; names: string[]; desc: string; rule: string }

const PANE = 'modes'
const REF = { plugin: 'modes', key: 'sel' } as const
const EMPTY: Sel = { talk: '', work: '' }
const SEL = atom(REF, EMPTY)


const ESCALATE =
  '[上一則使用者看不懂] 這輪：先用一個日常生活的例子或比喻講核心，再補術語；不出現新的專有名詞或自創詞；不要比上一則更長更密。'

const TALK: Mode[] = [
  {
    id: '選擇題',
    names: ['選擇題', 'choice'],
    desc: '一次一題、最多 4 選項、推薦排第一',
    rule: '[溝通模式：選擇題] 需要我決定時，一次只問一題，選項最多 4 個（A/B/C/D），每個一行；你的推薦排第一並附一句理由。每個選項寫效益（做了我得到什麼）與代價（時間、算力、風險）以及一行「反證：」（本輪讀到最不利的證據附出處，沒讀到寫「反證：本輪沒讀到」），讓我自己挑；不寫百分比。有出處（或標[臆測]）、成立時會改變選擇的反對理由才寫「最強反對理由」，沒有就不寫，不要湊。碰到個人重大決策原則或已知盲點：題目開頭標〔守門〕、引用條款，要我說「動用例外」，不可代做。我說「你決定」就照推薦的那個直接做，並說做了哪個（守門題除外）。我回一個字母就算決定，不要再追問細節；低風險的細節自己定。選項只放回答原題的路；已到停在時，A 固定是「回報原題」。',
  },
  {
    id: '先提案',
    names: ['先提案', '提案', 'propose'],
    desc: '任何改動先給草稿，等我核可才做',
    rule: '[溝通模式：先提案] 這個模式開著時，任何會改檔案、設定、規則的動作，先給草稿或 diff 與影響範圍，等我說「核可／可以／動手」才執行。唯讀查詢與讀檔不受限。',
  },
]

const WORK: Mode[] = [
  {
    id: '借鏡',
    names: ['借鏡', '借鑑', 'borrow'],
    desc: '外部框架或連結：調研、審視、過關才建置',
    rule: '[工作流：借鏡評估] 評估外部框架、工具、連結時，走 framework-adoption-gate：先讀 _skills/framework-adoption-gate/SKILL.md，依其步驟順序做，不跳步。調研由你自做，不外派；備忘錄完成後派獨立唯讀審視者檢查，過關後等我說好才建置，不要先建後審。結論用三句交代：它是什麼、對我哪個專案有用（舉例）、值不值得做（成本）。',
  },
  {
    id: '對上文件',
    names: ['對上文件', '對上', 'upward'],
    desc: '陪練、初稿、冷眼減肥、交出',
    rule: '[工作流：對上文件] 流程：先查庫陪練對焦骨幹（定案前禁寫正文）→ 產初稿 v0 → 派零前置脈絡子代理冷眼減肥至少 10% 產 v1 → 修正後交出（見 _skills/report-coauthor/SKILL.md）。結論先行，數字註明口徑，缺資料列成清單問我，不自己補。',
  },
  {
    id: '收尾交接',
    names: ['收尾交接', '交接', 'handoff'],
    desc: '交接檔 + 跨環境待同步清單',
    rule: '[工作流：收尾交接] 寫交接檔 02-日常運作/待辦追蹤/YYYYMMDD_交接_<主題>.md，含：一句話現況／已完成（含驗證範圍與沒驗的）／待<使用者>決定（編號）。再補四欄，沒有就寫「無」：①我的限制與偏好：這輪我說過的要求與糾正，盡量引原話；②試過失敗或放棄的做法與原因，接手者不要再試；③未收尾的東西：未 commit 的改動、背景程序、暫存檔；④下一步：先逐字引用我最近一則要求，再寫停在哪，做完了就寫「等<使用者>指示」。frontmatter 寫 status: active；接手做完或不再需要就改 archived。',
  },
  {
    id: '潤稿',
    names: ['潤稿', 'polish'],
    desc: '保留我的論點和語氣，只改必要處',
    rule: '[工作流：潤稿] 保留我的論點、立場與語氣，只改必要處。先用一句判斷我有沒有文不對題（對方問什麼、我答什麼）；再給潤稿版；最後列「改了什麼」最多 3 點。不整篇重寫，不加我沒說的論點。',
  },
]

const SLOT_NAME: Record<string, Slot> = { talk: 'talk', 溝通: 'talk', work: 'work', 工作: 'work' }
const SWITCH = /^\/?(talk|work|溝通|工作)\s*[:：\s]\s*(\S+)$/i
const OFF = /^(off|關|關閉|清除|無)$/i
const OPEN = /^\/?(模式|modes?)$/i
const openPane = ($: any) => $.ui.open({ id: PANE, title: '模式' })
const HELP = /看不懂|不懂|不理解|沒理解|白話|抽象|太玄|蛤[？?]?|頭(?:都)?暈|難懂|難讀|講人話|舉個例|舉例/
const HEAD = 120
const SKIP_ORIGIN = ['task-notification', 'scheduled-trigger', 'peer', 'sdk']

const tableOf = (slot: Slot): Mode[] => (slot === 'talk' ? TALK : WORK)
const slotLabel = (slot: Slot): string => (slot === 'talk' ? '溝通' : '工作')

function findMode(slot: Slot, name: string): Mode | undefined {
  const n = name.toLowerCase()
  return tableOf(slot).find(m => m.id === name || m.names.some(x => x.toLowerCase() === n))
}

// 回傳 null 表示不是切換指令（例如「工作 好累」不是模式名，照常送給模型）
function parseSwitch(text: string): { slot: Slot; id: string } | null {
  const m = SWITCH.exec(text.trim())
  if (!m) return null
  const slot = SLOT_NAME[m[1].toLowerCase()] ?? SLOT_NAME[m[1]]
  if (!slot) return null
  if (OFF.test(m[2])) return { slot, id: '' }
  const mode = findMode(slot, m[2])
  return mode ? { slot, id: mode.id } : null
}

async function buildContext($: any, sel: Sel, text: string): Promise<string> {
  // 排除貼上區塊，保留區塊前後的使用者文字。
  const head = text.replace(/<pasted_content\b[\s\S]*?<\/pasted_content[^>]*>/g, '\n').split('<pasted_content', 1)[0].slice(0, HEAD)
  const parts: string[] = []
  const t = TALK.find(m => m.id === sel.talk)
  const w = WORK.find(m => m.id === sel.work)
  if (t) parts.push(t.rule)
  if (w) parts.push(w.rule)
  if (HELP.test(head)) parts.push(ESCALATE)
  return parts.join('\n')
}

// 沒開任何模式時不附空白 context
const withContext = (e: any, s: string) => (s ? [...(e.context ?? []), s] : e.context)

function statusText(sel: Sel): string | undefined {
  const parts: string[] = []
  if (sel.talk) parts.push(`溝通:${sel.talk}`)
  if (sel.work) parts.push(`工作:${sel.work}`)
  return parts.length ? parts.join(' ') : undefined
}

async function readSel($: any): Promise<Sel> {
  const got = await $.state.get(REF)
  return { ...EMPTY, ...(got?.value ?? {}) }
}

async function setSlot($: any, slot: Slot, id: string): Promise<Sel> {
  await update($, SEL, (s: Sel) => ({ ...EMPTY, ...s, [slot]: id }))
  const sel = await readSel($)
  // 溝通槽跨 session 記住；工作流只管本 session，避免下次開窗還卡在上次的流程
  if (slot === 'talk') {
    try {
      await $.store.set('talk', id)
    } catch {}
  }
  $.ui.status(statusText(sel))
  return sel
}

async function toggle($: any, slot: Slot, id: string): Promise<void> {
  const sel = await readSel($)
  const next = sel[slot] === id ? '' : id
  await setSlot($, slot, next)
  $.ui.toast(next ? `${slotLabel(slot)}：${next}` : `${slotLabel(slot)}已關閉`)
}

function summary(sel: Sel): string {
  return `溝通：${sel.talk || '無'}　工作：${sel.work || '無'}`
}

// 錯誤記錄失敗時照樣放行。
const MOD = 'modes'
async function logModError($: any, event: string, err: any): Promise<void> {
  try {
    const home = String((await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) || '').replace(/\\/g, '/')
    if (!home) return
    const day = new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 10) // 台灣日期
    const path = `${home}/.claude/mod-errors/${MOD}_${day}.txt`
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

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    try {
      await $.command.register({ name: 'mode', description: '打開模式窗格（切換溝通模式與工作流）' })
    } catch {}
    try {
      const saved = await $.store.get('talk')
      if (typeof saved === 'string' && findMode('talk', saved)) await setSlot($, 'talk', saved)
    } catch {}
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'session.start', next.error)
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    if (e.command || e.isMeta) return next(e)
    const text = e.text.trim()

    if (OPEN.test(text)) {
      await openPane($)
      return { drop: `模式窗格已打開。目前 ${summary(await readSel($))}` }
    }

    // 模式行後面接著請求：「工作:借鏡」換行再寫需求。逐行吃掉開頭的切換行，剩下的照常送出
    let rest = e.text
    let switched = false
    for (;;) {
      const nl = rest.search(/\r?\n/)
      if (nl <= 0) break
      const lead = parseSwitch(rest.slice(0, nl))
      if (!lead || rest.slice(nl).trim() === '') break
      await setSlot($, lead.slot, lead.id)
      rest = rest.slice(nl).replace(/^\s+/, '')
      switched = true
    }
    if (switched) {
      const sel = await readSel($)
      $.ui.toast(summary(sel))
      if (SKIP_ORIGIN.includes(e.origin?.kind ?? '')) return next({ ...e, text: rest })
      return next({ ...e, text: rest, context: withContext(e, await buildContext($, sel, rest)) })
    }

    const sw = parseSwitch(text)
    if (sw) {
      const sel = await setSlot($, sw.slot, sw.id)
      const what = sw.id ? `${slotLabel(sw.slot)}已切到「${sw.id}」` : `${slotLabel(sw.slot)}已關閉`
      return { drop: `${what}。目前 ${summary(sel)}` }
    }

    if (SKIP_ORIGIN.includes(e.origin?.kind ?? '')) return next(e)
    const sel = await readSel($)
    return next({ ...e, context: withContext(e, await buildContext($, sel, e.text)) })
  }).catch(async ($, e, next) => {
    await logModError($, 'prompt.submit', next.error)
    return next(e)
  })

  on('command.run', { command: 'mode' }, async $ => {
    await openPane($)
    return { text: `模式窗格已打開。目前 ${summary(await readSel($))}` }
  }).catch(async ($, e, next) => {
    await logModError($, 'command.run', next.error)
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const sel = await read($, SEL)
    const row = (slot: Slot) => (
      <Box flexDirection="column">
        <Text bold>{slot === 'talk' ? '溝通（跨 session 記住）' : '工作流（只管本 session）'}</Text>
        {tableOf(slot).map(m => {
          const isOn = sel[slot] === m.id
          return (
            <Box key={`${slot}-${m.id}`} flexDirection="column" marginTop={1}>
              <Button
                key={`b-${slot}-${m.id}`}
                variant={isOn ? 'primary' : 'secondary'}
                onPress={() => void toggle($, slot, m.id)}
              >
                {isOn ? '● ' : '○ '}
                {m.id}
                {isOn ? '（開）' : ''}
              </Button>
              <Text dimColor>{m.desc}</Text>
            </Box>
          )
        })}
      </Box>
    )

    return (
      <Box flexDirection="column">
        <Text dimColor>點按鈕開關，再點一次關閉</Text>
        {row('talk')}
        <Box marginTop={1} flexDirection="column">
          {row('work')}
        </Box>
        <Box marginTop={1}>
          <Text dimColor>打「溝通：關」「工作：關」可關閉模式。</Text>
        </Box>
      </Box>
    )
  }).catch(async ($, e, next) => {
    await logModError($, 'ui.render', next.error)
    return next(e)
  })
}
