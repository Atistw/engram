import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { Agy, AgyBucket, AgyGroup, Gpt, Snap } from '../types'

const snap = atom({ plugin: 'usage-band', key: 'snap' } as const, null)
const gptSnap = atom({ plugin: 'usage-band', key: 'gpt' } as const, null)
const agySnap = atom({ plugin: 'usage-band', key: 'agy' } as const, null)

const GPT_POLL_MS = 60_000
let gptAt = 0
let gptNow: Gpt | null = null

// AGY（Antigravity）額度：每 60 秒最多查一次；回傳不是零回合結果就停止本 session 的輪詢、不自動重試
const AGY_POLL_MS = 60_000
let agyAt = 0
let agyBlocked: Agy | null = null
let agyNow: Agy | null = null

// 視窗長度（小時），用來把短視窗排前面，與 Claude／GPT 列一致（5h 在前、7d 在後）；認不得的排最後
export function windowHours(w: string): number {
  const m = /^(\d+)\s*([hd])$/i.exec(w)
  return m ? Number(m[1]) * (m[2].toLowerCase() === 'd' ? 24 : 1) : Number.POSITIVE_INFINITY
}

// 驗證並解析 agy -p /usage 的 JSON。群組名稱不硬編，原樣列出。
// 失敗一律回 error（顯示「未知」，不當成 0%）；不是零回合指令結果才加 blocked，由呼叫端停止輪詢。
export function parseAgy(j: any): Agy {
  if (j?.ok === false) return { error: String(j.error ?? '查詢失敗').slice(0, 40) }
  if (j?.status !== 'SUCCESS' || j?.command?.name !== 'usage' || j?.num_turns !== 0 || j?.usage?.total_tokens !== 0)
    return { error: '回傳不是零回合 /usage 結果，已停止本 session 的 AGY 輪詢', blocked: true }
  const raw = j.command.data?.groups
  if (!Array.isArray(raw) || raw.length === 0) return { error: '無額度群組' }
  const groups: AgyGroup[] = []
  for (const g of raw) {
    if (typeof g?.name !== 'string' || !Array.isArray(g.buckets) || g.buckets.length === 0) return { error: '額度群組格式異常' }
    const buckets = []
    for (const b of g.buckets) {
      const f = b?.remaining_fraction
      if (typeof b?.window !== 'string' || typeof f !== 'number' || !Number.isFinite(f) || f < 0 || f > 1) return { error: '額度比例格式異常' }
      buckets.push({
        window: b.window === 'weekly' ? '7d' : b.window,
        remaining: Math.round(f * 100),
        reset: typeof b.reset_time === 'string' ? b.reset_time : '',
      })
    }
    groups.push({ name: g.name, buckets: buckets.sort((x, y) => windowHours(x.window) - windowHours(y.window)) })
  }
  return { groups }
}

// 外派工具（mcp__usage-band__gpt_delegate）。工具表放在 ToolSearch 後面，平常不佔每輪 context
const GPT_TOOL_FULL = 'mcp__usage-band__gpt_delegate'
const GPT_TOOL = {
  name: 'gpt_delegate',
  description: '外派任務給 GPT。輸出須由主 session 核對；code 模式不是安全沙箱。',
  inputSchema: {
    type: 'object',
    properties: {
      report: { type: 'string', enum: ['full', 'short'], description: '預設 full（舊全文模式）；short 回結構化 receipt，完整輸出留檔；只限 summary 長度，警示／阻塞／未驗項目不截斷' },
      tier: { type: 'string', enum: ['luna', 'terra', 'sol', 'astra'] },
      task: { type: 'string', description: '給 GPT 的指令全文（brief）' },
      inputs: { type: 'array', items: { type: 'string' }, description: '要附給 GPT 的檔案絕對路徑' },
      tools: { type: 'string', enum: ['none', 'read', 'web', 'code'], description: '預設 none；read＝唯讀查證；web＝讀公開網頁；code＝工作區寫檔與跑測試（read、web、code 三擇一）' },
      copy: { type: 'array', items: { type: 'string' }, description: 'tools=code 時要複製進工作區的檔案或資料夾絕對路徑（GPT 只看得到工作區內的東西）' },
      work: { type: 'string', description: 'tools=code 時的工作區路徑；不給就建 ~/gpt-work/<時間戳>；給既有資料夾可接續上一輪' },
      allow: { type: 'array', items: { type: 'string' }, description: 'tools=read 時 GPT 可讀的檔案或資料夾絕對路徑（至少一個）' },
      web_allow: { type: 'array', items: { type: 'string' }, description: 'tools=web 時的網域白名單（含子網域，例如 example.com）；不給就不限網域' },
      out: { type: 'string', description: '答案存檔路徑；不給就存到系統暫存目錄' },
      task_ref: { type: 'string', description: '跨工具任務編號（1～128 字元，不含換行）；原樣寫進 receipt，換家時沿用同一個' },
    },
    required: ['tier', 'task'],
  },
  isDeferred: true,
} as const
// 不准放進 allow 的路徑：登入與設定資料（.pi、.claude 有登入憑證）。
const BLOCKED_ALLOW = /(^|\/)\.(?:pi|claude)(\/|$)/i
const MAX_BACK = 20000

export async function delegateCall($: any, e: any, toolPath: string) {
  const home = String((await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) || '').replace(/\\/g, '/')
  const tmp = String((await $.env.get('TEMP')) || (await $.env.get('TMPDIR')) || `${home}/AppData/Local/Temp`).replace(/\\/g, '/')
  const report = e.report ?? 'full'
  if (!['full', 'short'].includes(report)) return { deny: 'gpt_delegate：report 需為 full 或 short' }
  const tier = e.tier
  const task = e.task
  const inputs: string[] = Array.isArray(e.inputs) ? e.inputs : []
  const allow: string[] = Array.isArray(e.allow) ? e.allow : []
  const webAllow: string[] = Array.isArray(e.web_allow) ? e.web_allow : []
  const tools = e.tools ?? 'none'
  if (!['luna', 'terra', 'sol', 'astra'].includes(tier)) return { deny: 'gpt_delegate：tier 需為 luna、terra、sol 或 astra' }
  if (typeof task !== 'string' || task.trim() === '') return { deny: 'gpt_delegate：task 不可為空' }
  if (!['none', 'read', 'web', 'code'].includes(tools)) return { deny: 'gpt_delegate：tools 需為 none、read、web 或 code（read、web、code 不能同開）' }
  if (tools === 'read' && allow.length === 0) return { deny: 'gpt_delegate：tools=read 必須用 allow 列出可讀路徑' }
  if (tools !== 'read' && allow.length > 0) return { deny: 'gpt_delegate：只有 tools=read 才用 allow' }
  if (tools !== 'web' && webAllow.length > 0) return { deny: 'gpt_delegate：只有 tools=web 才用 web_allow' }
  const copy: string[] = Array.isArray(e.copy) ? e.copy : []
  const work: string = typeof e.work === 'string' ? e.work : ''
  if (tools !== 'code' && (copy.length > 0 || work !== '')) return { deny: 'gpt_delegate：只有 tools=code 才用 copy、work' }
  if (e.task_ref !== undefined && typeof e.task_ref !== 'string') return { deny: 'gpt_delegate：task_ref 需為字串' }
  for (const p of [...allow, ...inputs, ...copy, work]) {
    if (BLOCKED_ALLOW.test(String(p).replace(/\\/g, '/'))) return { deny: `gpt_delegate：路徑不可包含 .pi、.claude（登入憑證）：${p}` }
  }
  const stamp = `${Date.now()}-${Math.random().toString(36).slice(2)}`
  const taskFile = `${tmp}/gpt-delegate-task-${stamp}.txt`
  const outFile = typeof e.out === 'string' && e.out !== '' ? e.out : `${tmp}/gpt-delegate-out-${stamp}.md`
  const argv = [
    'node', toolPath,
    '--tier', tier, '--task', taskFile, '--out', outFile,
    ...(report === 'short' ? ['--report', 'short', '--request-id', stamp] : []),
    ...(typeof e.task_ref === 'string' ? ['--task-ref', e.task_ref] : []),
    ...inputs.flatMap(p => ['--input', p]),
    ...(tools === 'read' ? ['--tools', 'read', ...allow.flatMap(p => ['--allow', p])] : []),
    ...(tools === 'web' ? ['--tools', 'web', ...webAllow.flatMap(d => ['--web-allow', d])] : []),
    ...(tools === 'code' ? ['--tools', 'code', ...copy.flatMap(p => ['--copy', p]), ...(work !== '' ? ['--work', work] : [])] : []),
  ]
  const t0 = Date.now()
  let r
  try {
    await $.fs.write(taskFile, task)
    r = await $.process.run(argv, { timeoutMs: 600000 })
  }
  catch (err: any) {
    if (report !== 'short') throw err
    return { deny: JSON.stringify({ status: 'runtime-interrupted', needs_review: true, output_path: outFile, receipt_path: `${outFile}.receipt.json`, warnings: [String(err?.message ?? err)], unverified: ['Runtime interruption: child termination is not confirmed by this API; inspect retained artifacts and process state before retry.'] }) }
  }
  if (report === 'short') {
    let receipt
    try {
      receipt = JSON.parse(r.stdout)
      if (receipt.request_id !== stamp || receipt.version !== 1 || receipt.needs_review !== true || receipt.exit_code !== r.exitCode || typeof receipt.status !== 'string' ||
        !['warnings', 'blockers', 'unverified'].every(k => Array.isArray(receipt[k]) && receipt[k].every((v: any) => typeof v === 'string'))) throw new Error('Invalid receipt')
      const expected = ({ 0: 'completed-unverified', 3: 'audit-failed', 5: 'blocked' } as Record<number, string>)[r.exitCode]
      if (expected && receipt.status !== expected) throw new Error('Receipt status/exit mismatch')
      if ([0, 3, 5].includes(r.exitCode)) {
        if (!String(await $.fs.read(outFile)).trim()) throw new Error('Missing output')
      }
    } catch {
      return { deny: JSON.stringify({ status: 'receipt-or-output-invalid', exit_code: r.exitCode, output_path: outFile, receipt_path: `${outFile}.receipt.json`, needs_review: true, warnings: [r.stderr || 'Missing/invalid receipt or output'], unverified: ['Safety fields unavailable; inspect full artifacts.'] }) }
    }
    const text = JSON.stringify(receipt)
    return r.exitCode === 0 || r.exitCode === 3 || r.exitCode === 5 ? { result: text, text } : { deny: text }
  }
  const secs = Math.round((Date.now() - t0) / 1000)
  const note = (r.stderr || '').split('\n').filter((l: string) => l.startsWith('gpt-delegate:')).join('\n')
  let body = ''
  try { body = String(await $.fs.read(outFile)) } catch {}
  if (r.exitCode === 0 || r.exitCode === 3) {
    const tail = body.length > MAX_BACK ? `\n…（已截斷，全文在 ${outFile}）` : ''
    const warn = r.exitCode === 3 ? '⚠️ 越界讀取，輸出視為不可信（細節見輸出檔首行與 .toolcalls.txt）\n' : ''
    const text = `${warn}[gpt_delegate ${tier} ${secs}s exit=${r.exitCode}] 輸出檔：${outFile}\n${note}\n\n${body.slice(0, MAX_BACK)}${tail}`
    return { result: text, text }
  }
  return { deny: `gpt_delegate 失敗（exit=${r.exitCode}）：${note || (r.stderr || '').slice(0, 300)}` }
}

// Thin wrapper only: the installed runner owns quota, staging, guard/audit and managed continuation.
const AGY_TOOL_FULL = 'mcp__usage-band__agy_delegate'
// 2026-11-15：舊上限 1800 會讓 (timeout+60)*1000 超過宿主 process.run 的 600000ms，呼叫在啟動前就被拒
const AGY_MAX_TIMEOUT = 540
const AGY_TOOL = {
  name: 'agy_delegate', isDeferred: true,
  description: '經已安裝的 agy-delegate 外派一件明確任務；只回 receipt，完整成果留檔。不重試、不換模型、不自動合併。quota 未知即停止；completed-unverified 不是驗收通過。files/code 不是 OS 沙箱。',
  inputSchema: { type: 'object', properties: {
    task: { type: 'string', description: '任務指令全文；wrapper 寫成暫存 task 檔' },
    inputs: { type: 'array', items: { type: 'string' } },
    tools: { type: 'string', enum: ['none', 'files', 'code', 'web'], description: 'web＝search_web 搜尋＋工作區外掛 web_fetch 開頁（每次最多 5,000 字元，可分段）；不能讀寫檔、跑指令' },
    web_allow: { type: 'array', items: { type: 'string' }, description: 'tools=web 時限制 search_web 的 domain 與開頁網址的主機（含子網域）' },
    web_search_budget: { type: 'number', minimum: 1, maximum: 50, description: 'tools=web 搜尋次數上限，預設 8；到上限 guard 逼它交答案' },
    web_read_budget: { type: 'number', minimum: 1, maximum: 50, description: 'tools=web 開頁次數上限（分段讀也算），預設 6' },
    model: { type: 'string', description: '明示 slug；未指定沿用 runner 預設；續談不可改' },
    resume: { type: 'string', description: '上輪 managed receipt 絕對路徑' },
    allow_commands: { type: 'array', items: { type: 'string' }, description: 'code 模式明列完整命令；續談不可擴權' },
    timeout: { type: 'number', minimum: 1, maximum: 540, description: '秒；上限 540（宿主每次執行最多 600 秒，wrapper 另留 60 秒給額度查詢與收尾）' },
    quota_group: { type: 'string' }, reserve_percent: { type: 'number', minimum: 0, exclusiveMaximum: 100 },
    work_root: { type: 'string' }, dry_run: { type: 'boolean' },
    task_ref: { type: 'string', description: '跨工具任務編號（1～128 字元，不含換行）；續談沿用、不可改' },
  }, required: ['task'] },
} as const

export async function agyDelegateCall($: any, e: any, toolPath: string) {
  if (typeof e.task !== 'string' || !e.task.trim()) return { deny: 'agy_delegate：task 不可為空' }
  if (e.timeout !== undefined && (typeof e.timeout !== 'number' || !Number.isFinite(e.timeout) || e.timeout < 1 || e.timeout > AGY_MAX_TIMEOUT)) return { deny: `agy_delegate：timeout 需為 1..${AGY_MAX_TIMEOUT}（宿主每次執行最多 600 秒，另留 60 秒收尾）` }
  if (e.task_ref !== undefined && typeof e.task_ref !== 'string') return { deny: 'agy_delegate：task_ref 需為字串' }
  const home = String((await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) || '').split(String.fromCharCode(92)).join('/')
  const tmp = String((await $.env.get('TEMP')) || (await $.env.get('TMPDIR')) || `${home}/AppData/Local/Temp`).split(String.fromCharCode(92)).join('/')
  const taskFile = `${tmp}/agy-delegate-task-${Date.now()}-${Math.random().toString(36).slice(2)}.txt`
  await $.fs.write(taskFile, e.task)
  const argv = ['node', toolPath, '--task', taskFile]
  for (const [key, flag] of [['inputs', '--input'], ['allow_commands', '--allow-command'], ['web_allow', '--web-allow']]) {
    if (e[key] !== undefined && (!Array.isArray(e[key]) || !e[key].every((v: any) => typeof v === 'string' && v.length > 0))) return { deny: `agy_delegate：${key} 需為字串陣列` }
    for (const v of e[key] ?? []) argv.push(flag, v)
  }
  for (const [key, flag] of [['tools', '--tools'], ['model', '--model'], ['resume', '--resume'], ['timeout', '--timeout'], ['quota_group', '--quota-group'], ['reserve_percent', '--reserve-percent'], ['work_root', '--work-root'], ['task_ref', '--task-ref'], ['web_search_budget', '--web-search-budget'], ['web_read_budget', '--web-read-budget']]) {
    if (e[key] !== undefined) argv.push(flag, String(e[key]))
  }
  if (e.dry_run === true) argv.push('--dry-run')
  let r
  try {
    // Runner owns tree cleanup; outer grace includes the 20s quota probe + 10s host grace.
    r = await $.process.run(argv, { timeoutMs: ((e.timeout ?? 300) + 60) * 1000 })
  } catch (err: any) {
    return { deny: JSON.stringify({ status: 'runtime-interrupted', needs_review: true, task_path: taskFile, warnings: [String(err?.message ?? err)], unverified: ['Timeout/cancellation or runtime error: this API does not confirm child-tree termination or receipt location. Inspect ~/agy-work and process state before retry.'] }) }
  }
  let receipt
  try {
    receipt = JSON.parse(r.stdout)
    if (typeof receipt.status !== 'string' || typeof receipt.receipt_path !== 'string' || !Array.isArray(receipt.warnings) || !receipt.warnings.every((v: any) => typeof v === 'string') || receipt.needs_review !== true || receipt.exit_code !== r.exitCode) throw new Error('Invalid receipt')
  } catch {
    return { deny: JSON.stringify({ status: 'receipt-invalid', exit_code: r.exitCode, needs_review: true, warnings: [r.stderr || 'Missing/invalid runner receipt'], unverified: ['Inspect ~/agy-work; runner completion and child state unconfirmed.'] }) }
  }
  const text = JSON.stringify({ ...receipt, process_exit_code: r.exitCode })
  return r.exitCode === 0 && ['completed-unverified', 'dry-run'].includes(receipt.status) ? { result: text, text } : { deny: text }
}

type Config = { gpt: boolean; agy: boolean; gptTool: string; agyTool: string; quotaOkBelow: number }
const defaults: Config = { gpt: false, agy: false, gptTool: '', agyTool: '', quotaOkBelow: 70 }
async function loadConfig($: any): Promise<Config> {
  try {
    const home = String((await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) || '').replace(/\\/g, '/')
    if (!home) return { ...defaults }
    const j = JSON.parse(String(await $.fs.read(`${home}/.claude/usage-band.json`)))
    if (!j || typeof j !== 'object' || Array.isArray(j)) return { ...defaults }
    return { gpt: j.gpt === true && typeof j.gptTool === 'string' && !!j.gptTool.trim(),
      agy: j.agy === true && typeof j.agyTool === 'string' && !!j.agyTool.trim(),
      gptTool: typeof j.gptTool === 'string' ? j.gptTool : '', agyTool: typeof j.agyTool === 'string' ? j.agyTool : '',
      quotaOkBelow: typeof j.quotaOkBelow === 'number' && Number.isFinite(j.quotaOkBelow) && j.quotaOkBelow >= 0 && j.quotaOkBelow <= 100 ? j.quotaOkBelow : 70 }
  } catch { return { ...defaults } }
}
const SKIP_ORIGIN = ['task-notification', 'scheduled-trigger', 'peer', 'sdk']

export type Verdict = '夠' | '不夠' | '未知'

export function verdict(g: Gpt | null, threshold = 70): Verdict {
  if (g === null || 'error' in g) return '未知'
  const five = g.limits.find(l => l.name === '5h')
  const week = g.limits.find(l => l.name === '7d')
  if (!g.limits.length || g.limits.some(l => typeof l.pct !== 'number' || !Number.isFinite(l.pct) || l.pct < 0 || l.pct > 100)) return '未知'
  if (!five && !week) return '未知'
  return g.limits.every(l => l.pct < threshold) ? '夠' : '不夠'
}

export function quotaLine(g: Gpt | null, threshold = 70): string {
  const v = verdict(g, threshold)
  if (g === null || 'error' in g || v === '未知') return `📊 GPT 額度：未知（不外派 GPT）`
  const part = g.limits.map(l => `${l.name} ${l.pct}%`).join('／')
  return `📊 GPT 額度 ${part}：${v}${v === '夠' ? '（可外派的機械活交給 gpt_delegate）' : '（不外派 GPT）'}`
}

const totals = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }

function fmt(n: number) {
  return n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : `${n}`
}

const CELLS = 5

export function fill(pct: number) {
  const n = Math.max(0, Math.min(CELLS, Math.round((pct / 100) * CELLS)))
  return { on: '●'.repeat(n), off: '○'.repeat(CELLS - n) }
}

// AGY 群組名稱去掉結尾的「models」字樣以省寬度（不硬編任何模型名稱）
export function agyShort(name: string): string {
  const s = name.replace(/\s+models?$/i, '').trim()
  return s === '' ? name : s
}

// AGY 重置時間只在有意義時才顯示：5h 視窗有用量就顯示；其他視窗用量到 80% 以上才顯示（日期＋時間）
export function agyShowReset(b: AgyBucket): boolean {
  const used = 100 - b.remaining
  return b.window === '5h' ? used > 0 : used >= 80
}

// 視窗重置時間（本機時間 HH:MM）；沒有或解析不了就不顯示
function clock(iso?: string) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const two = (n: number) => String(n).padStart(2, '0')
  return `${two(d.getHours())}:${two(d.getMinutes())}`
}

// AGY 重置時間（本機時間）：5h 視窗只顯示 HH:MM，其他視窗加 MM/DD；解析不了就不顯示
export function agyReset(b: AgyBucket): string {
  const d = new Date(b.reset)
  if (b.reset === '' || Number.isNaN(d.getTime())) return ''
  const two = (n: number) => String(n).padStart(2, '0')
  const hm = `${two(d.getHours())}:${two(d.getMinutes())}`
  return b.window === '5h' ? hm : `${two(d.getMonth() + 1)}/${two(d.getDate())} ${hm}`
}

function tone(pct: number) {
  return pct >= 85 ? 'red' : pct >= 60 ? 'yellow' : 'green'
}

async function refresh($: any) {
  const u = await $.session.usage()
  const next: Snap = {
    usd: u.cost ? u.cost.usd : null,
    input: totals.input + totals.cacheRead + totals.cacheWrite,
    cache: totals.cacheRead,
    output: totals.output,
    ctx: u.context.percent ?? null,
    limits: u.rateLimits.map((r: any) => ({
      name: r.kind === 'five_hour' ? '5h' : r.kind === 'seven_day' ? '7d' : r.kind,
      pct: r.percentUsed,
      reset: r.kind === 'five_hour' ? clock(r.resetsAt) : '',
    })),
  }
  await update($, snap, () => next)
}

// ChatGPT 用量：每 60 秒最多查一次，失敗只顯示原因，不影響 Claude 那一列
async function refreshGpt($: any) {
  if (Date.now() - gptAt < GPT_POLL_MS) return
  gptAt = Date.now()
  let next: Gpt
  try {
    const r = await $.process.run(['node', `${$.plugin.root}/bin/gpt-usage.mjs`], { timeoutMs: 20000 })
    const j = JSON.parse(r.stdout)
    if (!j.ok) next = { error: j.refreshing ? `${j.error}，登入更新中` : j.error }
    else {
      const name = (w: any) => (w.secs <= 21600 ? '5h' : w.secs >= 518400 ? '7d' : `${Math.round(w.secs / 3600)}h`)
      const limits = [j.primary, j.secondary]
        .filter(Boolean)
        .map((w: any) => ({
          name: name(w),
          pct: w.pct,
          reset: w.secs <= 21600 && w.resetAt ? clock(new Date(w.resetAt * 1000).toISOString()) : '',
        }))
      next = { plan: j.plan ?? '', limits }
    }
  } catch (err: any) {
    next = { error: String(err?.message ?? err).slice(0, 40) }
  }
  gptNow = next
  await update($, gptSnap, () => next)
}

// AGY 額度：失敗只顯示「未知」，不影響 Claude／GPT 那兩列；回傳不是零回合結果就停止輪詢（不重試）
async function refreshAgy($: any) {
  if (agyBlocked !== null) return
  if (Date.now() - agyAt < AGY_POLL_MS) return
  agyAt = Date.now()
  let next: Agy
  try {
    const r = await $.process.run(['node', `${$.plugin.root}/bin/agy-usage.mjs`], { timeoutMs: 20000 })
    next = parseAgy(JSON.parse(r.stdout))
  } catch (err: any) {
    next = { error: String(err?.message ?? err).slice(0, 40) }
  }
  agyNow = next
  if ('blocked' in next && next.blocked) agyBlocked = next
  await update($, agySnap, () => next)
}

export const register: Register = on => {
  let config: Config = { ...defaults }
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    config = await loadConfig($)
    gptAt = 0; gptNow = null; agyAt = 0; agyNow = null; agyBlocked = null
    await update($, gptSnap, () => null)
    await update($, agySnap, () => null)
    if (config.gpt) await $.tool.register(GPT_TOOL).catch(() => undefined)
    if (config.agy) await $.tool.register(AGY_TOOL).catch(() => undefined)
    await Promise.all([config.gpt ? refreshGpt($) : Promise.resolve(), config.agy ? refreshAgy($) : Promise.resolve()])
    return r
  }).catch(async ($, e, next) => next(e))
  on('tool.call', { tool: GPT_TOOL_FULL }, async ($, e) => config.gpt ? delegateCall($, e, config.gptTool) : { deny: 'gpt_delegate 未啟用' })
  on('tool.call', { tool: AGY_TOOL_FULL }, async ($, e) => config.agy ? agyDelegateCall($, e, config.agyTool) : { deny: 'agy_delegate 未啟用' })
  on('prompt.submit', async ($, e, next) => {
    if (e.command || e.isMeta || SKIP_ORIGIN.includes(e.origin?.kind ?? '') || (!config.gpt && !config.agy)) return next(e)
    const ctx: string[] = []
    if (config.gpt) ctx.push(quotaLine(gptNow, config.quotaOkBelow))
    if (config.agy) {
      const v = !agyNow || 'error' in agyNow ? '未知' : agyNow.groups.every(g => g.buckets.every(b => 100 - b.remaining < config.quotaOkBelow)) ? '夠' : '不夠'
      ctx.push(`📊 AGY 額度：${v}${v === '夠' ? '（可外派的機械活交給 agy_delegate）' : '（不外派 AGY）'}`)
    }
    return next({ ...e, context: [...(e.context ?? []), ...ctx] })
  }).catch(async ($, e, next) => next(e))

  on('turn.step', async function* ($, e, next) {
    const r: any = yield* next(e)
    const usage = r?.usage
    if (usage) {
      totals.input += usage.input_tokens ?? 0
      totals.output += usage.output_tokens ?? 0
      totals.cacheRead += usage.cache_read_input_tokens ?? 0
      totals.cacheWrite += usage.cache_creation_input_tokens ?? 0
    }
    await refresh($)
    return r
  }).catch(async function* ($, e, next) {
    return yield* next(e)
  })

  on('turn.complete', async ($, e, next) => {
    const r = await next(e)
    await refresh($)
    await Promise.all([config.gpt ? refreshGpt($) : Promise.resolve(), config.agy ? refreshAgy($) : Promise.resolve()])
    return r
  }).catch(async ($, e, next) => {
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const s = await read($, snap)
    const g = await read($, gptSnap)
    const a = await read($, agySnap)
    if (e.props.hasSurvey || s === null) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    return (
      <Box flexDirection="column">
        <Text wrap="truncate-end">
          {s.usd !== null ? (
            <Text color="yellow" bold>{`$${s.usd.toFixed(2)}`}</Text>
          ) : (
            <Text dimColor>$--</Text>
          )}
          <Text dimColor>{' │ '}</Text>
          <Text color="cyan">{`⬇${fmt(s.input)}`}</Text>
          <Text dimColor>{`(快${fmt(s.cache)}) `}</Text>
          <Text color="magenta">{`⬆${fmt(s.output)}`}</Text>
          {s.ctx !== null ? (
            <Text>
              <Text dimColor>{' │ '}</Text>
              <Text>{'ctx '}</Text>
              <Text color={tone(s.ctx)}>{fill(s.ctx).on}</Text>
              <Text dimColor>{fill(s.ctx).off}</Text>
              <Text color={tone(s.ctx)}>{` ${s.ctx}%`}</Text>
            </Text>
          ) : null}
          {s.limits.map(l => (
            <Text key={l.name}>
              <Text dimColor>{' │ '}</Text>
              <Text>{`${l.name} `}</Text>
              <Text color={tone(l.pct)}>{fill(l.pct).on}</Text>
              <Text dimColor>{fill(l.pct).off}</Text>
              <Text color={tone(l.pct)}>{` ${l.pct}%`}</Text>
              {l.reset !== '' ? <Text dimColor>{` CD${l.reset}`}</Text> : null}
            </Text>
          ))}
        </Text>
        {g !== null ? (
          <Text wrap="truncate-end">
            <Text color="green" bold>{'GPT'}</Text>
            {'error' in g ? (
              <Text dimColor>{` -- (${g.error})`}</Text>
            ) : (
              <Text>
                {g.plan !== '' ? <Text dimColor>{` ${g.plan}`}</Text> : null}
                {g.limits.map(l => (
                  <Text key={l.name}>
                    <Text dimColor>{' │ '}</Text>
                    <Text>{`${l.name} `}</Text>
                    <Text color={tone(l.pct)}>{fill(l.pct).on}</Text>
                    <Text dimColor>{fill(l.pct).off}</Text>
                    <Text color={tone(l.pct)}>{` ${l.pct}%`}</Text>
                    {l.reset !== '' ? <Text dimColor>{` CD${l.reset}`}</Text> : null}
                  </Text>
                ))}
              </Text>
            )}
          </Text>
        ) : null}
        {a === null ? null : 'error' in a ? (
          <Text wrap="truncate-end">
            <Text color="blue" bold>{'AGY'}</Text>
            <Text dimColor>{` 未知 (${a.error})`}</Text>
          </Text>
        ) : (
          // 各群組併成一列，窗口不夠寬時整組換行（不截斷）；樣式與其他列一致，顯示已用比例
          <Box flexWrap="wrap">
            <Box flexShrink={0} marginRight={2}>
              <Text color="blue" bold>{'AGY'}</Text>
            </Box>
            {a.groups.map(g => (
              <Box key={g.name} flexShrink={0} marginRight={2}>
                <Text>
                  <Text>{agyShort(g.name)}</Text>
                  {g.buckets.map(b => {
                    const used = 100 - b.remaining
                    return (
                      <Text key={b.window}>
                        <Text>{` ${b.window} `}</Text>
                        <Text color={tone(used)}>{fill(used).on}</Text>
                        <Text dimColor>{fill(used).off}</Text>
                        <Text color={tone(used)}>{` ${used}%`}</Text>
                        {agyShowReset(b) && agyReset(b) !== '' ? <Text dimColor>{` CD${agyReset(b)}`}</Text> : null}
                      </Text>
                    )
                  })}
                </Text>
              </Box>
            ))}
          </Box>
        )}
      </Box>
    )
  }).catch(async ($, e, next) => {
    return next(e)
  })
}
