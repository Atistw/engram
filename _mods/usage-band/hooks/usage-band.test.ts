import { test, expect } from 'claude-code/testing'

import { agyDelegateCall as agyHandler, delegateCall as gptHandler, verdict, quotaLine, parseAgy, agyReset, fill, agyShort, agyShowReset } from './register'

// agy -p /usage 的實測回傳（2026-11-13，三群組；第三組只有 weekly）
const AGY_OK = {
  status: 'SUCCESS',
  num_turns: 0,
  usage: { total_tokens: 0 },
  command: {
    name: 'usage',
    data: {
      groups: [
        { name: 'Gemini Models', buckets: [
          { window: 'weekly', remaining_fraction: 0.8767328858375549, reset_time: '2026-11-15T15:23:30Z' },
          { window: '5h', remaining_fraction: 1, reset_time: '2026-11-13T08:50:47Z' },
        ] },
        { name: 'Claude and GPT models', buckets: [
          { window: 'weekly', remaining_fraction: 1, reset_time: '2026-11-20T03:50:47Z' },
          { window: '5h', remaining_fraction: 0, reset_time: '2026-11-13T08:50:47Z' },
        ] },
        { name: 'Gemini 4 Argon', buckets: [{ window: 'weekly', remaining_fraction: 0.9632524251937866, reset_time: '2026-11-19T04:51:24Z' }] },
      ],
    },
  },
}
const AGY_JSON = JSON.stringify(AGY_OK)

const lim = (five: number, week: number) => ({
  plan: 'plus',
  limits: [
    { name: '5h', pct: five, reset: '' },
    { name: '7d', pct: week, reset: '' },
  ],
})
const usageJson = (five: number, week: number) =>
  JSON.stringify({
    ok: true,
    plan: 'plus',
    primary: { pct: five, secs: 18000, resetAt: 1 },
    secondary: { pct: week, secs: 604800, resetAt: 1 },
  })

// 底層代表引擎：process.run 回傳指定的用量；prompt.submit／tool.call 原樣放行並帶回 context
function engine($: any, on: any, stdout: string) {
  on('process.run', (_$: any, e: any) =>
    ({ value: { exitCode: 0, stdout: e.argv[1]?.endsWith('agy-usage.mjs') ? AGY_JSON : stdout, stderr: '' } }) as any)
  on('prompt.submit', (_$: any, e: any) => ({ text: e.text, context: e.context }))
  on('tool.call', () => ({ result: {}, text: 'ok' }) as any)
  on('ui.status', () => ({ value: undefined }) as any)
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
}
const ctx = (r: any): string => (r.context ?? []).join('\n')
const start = ($: any) => $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })

test('parseAgy：三群組動態列出，7d／5h 剩餘百分比，0% 照實顯示', () => {
  const r: any = parseAgy(AGY_OK)
  expect(r.groups.map((g: any) => g.name)).toEqual(['Gemini Models', 'Claude and GPT models', 'Gemini 4 Argon'])
  // 原始資料 weekly 在前，輸出要 5h 在前（與 Claude／GPT 列一致）
  expect(r.groups[0].buckets.map((b: any) => [b.window, b.remaining])).toEqual([['5h', 100], ['7d', 88]])
  expect(r.groups[1].buckets.map((b: any) => [b.window, b.remaining])).toEqual([['5h', 0], ['7d', 100]])
  expect(r.groups[2].buckets.length).toBe(1)
})

test('parseAgy：不是零回合 usage 結果 → 標 blocked（停止輪詢）', () => {
  for (const bad of [
    { ...AGY_OK, status: 'ERROR' },
    { ...AGY_OK, num_turns: 1 },
    { ...AGY_OK, usage: { total_tokens: 5 } },
    { ...AGY_OK, command: { ...AGY_OK.command, name: 'other' } },
    {},
  ]) {
    const r: any = parseAgy(bad)
    expect(r.blocked).toBe(true)
    expect(r.groups).toBeUndefined()
  }
})

test('parseAgy：子程序失敗或格式異常 → 未知（不 blocked、不當 0%）', () => {
  expect((parseAgy({ ok: false, error: 'timeout' }) as any).blocked).toBeUndefined()
  expect((parseAgy({ ok: false, error: 'timeout' }) as any).error).toBe('timeout')
  const noGroups: any = parseAgy({ ...AGY_OK, command: { name: 'usage', data: { groups: [] } } })
  expect(noGroups.error).toBeDefined()
  expect(noGroups.blocked).toBeUndefined()
  const badFrac: any = parseAgy({ ...AGY_OK, command: { name: 'usage', data: { groups: [{ name: 'g', buckets: [{ window: '5h', remaining_fraction: 1.5 }] }] } } })
  expect(badFrac.error).toBeDefined()
  const missing: any = parseAgy({ ...AGY_OK, command: { name: 'usage', data: { groups: [{ name: 'g', buckets: [{ window: '5h' }] }] } } })
  expect(missing.groups).toBeUndefined()
})

test('agyReset：5h 只顯示時間，7d 含日期，壞值不顯示', () => {
  expect(agyReset({ window: '5h', remaining: 1, reset: '2026-11-13T08:50:47Z' })).toMatch(/^\d{2}:\d{2}$/)
  expect(agyReset({ window: '7d', remaining: 1, reset: '2026-11-15T15:23:30Z' })).toMatch(/^\d{2}\/\d{2} \d{2}:\d{2}$/)
  expect(agyReset({ window: '7d', remaining: 1, reset: '' })).toBe('')
  expect(agyReset({ window: '7d', remaining: 1, reset: 'xx' })).toBe('')
})

test('fill：5 個圓點、每點 20%，實心＝已用', () => {
  const s = (p: number) => fill(p).on + fill(p).off
  expect(s(0)).toBe('○○○○○')
  expect(s(12)).toBe('●○○○○')
  expect(s(27)).toBe('●○○○○')
  expect(s(50)).toBe('●●●○○')
  expect(s(94)).toBe('●●●●●')
  expect(s(100)).toBe('●●●●●')
  for (const p of [0, 7, 33, 61, 100]) expect([...s(p)].length).toBe(5)
})

test('agyShort：只去掉結尾 models；agyShowReset：5h 有用量、其他視窗≥80% 才顯示重置', () => {
  expect(agyShort('Gemini Models')).toBe('Gemini')
  expect(agyShort('Claude and GPT models')).toBe('Claude and GPT')
  expect(agyShort('Gemini 4 Argon')).toBe('Gemini 4 Argon')
  expect(agyShort('models')).toBe('models')
  const b = (window: string, remaining: number) => ({ window, remaining, reset: '2026-11-13T08:50:47Z' })
  expect(agyShowReset(b('5h', 100))).toBe(false)
  expect(agyShowReset(b('5h', 90))).toBe(true)
  expect(agyShowReset(b('7d', 88))).toBe(false)
  expect(agyShowReset(b('7d', 20))).toBe(true)
})


function configuredEngine(on: any, config: any) {
  const tools: string[] = []
  on('env.get', (_: any, e: any) => ({ value: e.name === 'HOME' ? '/home/test' : undefined }) as any)
  on('fs.read', (_: any, e: any) => { if (String(e.path).endsWith('usage-band.json') && config) return { value: JSON.stringify(config) } as any; throw new Error('missing') })
  on('tool.register', (_: any, e: any) => { tools.push(e.name ?? e.tool?.name); return { value: { tool: e.name } } as any })
  on('process.run', (_: any, e: any) => ({ value: { exitCode: 0, stdout: e.argv[1]?.endsWith('agy-usage.mjs') ? AGY_JSON : usageJson(0, 9), stderr: '' } }) as any)
  on('prompt.submit', (_: any, e: any) => ({ text: e.text, context: e.context }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  return tools
}
test('沒有設定檔：不註冊工具、不附外派提示', async ($, on) => {
  const tools = configuredEngine(on, null)
  await start($)
  expect(tools.length).toBe(0)
  expect(ctx(await $.prompt.submit({ text: '你好' }))).toBe('')
})
test('只開 gpt：只註冊 GPT，只有 GPT 提示', async ($, on) => {
  const tools = configuredEngine(on, { gpt: true, gptTool: '/tools/gpt-delegate.mjs' })
  await start($)
  expect(tools).toEqual(['gpt_delegate'])
  const text = ctx(await $.prompt.submit({ text: '你好' }))
  expect(text).toContain('GPT 額度')
  expect(text).not.toContain('AGY')
})

const delegateCall = ($: any, e: any) => gptHandler($, e, 'D:/Users/Test/.claude/gpt-delegate/gpt-delegate.mjs')
const agyDelegateCall = ($: any, e: any) => agyHandler($, e, 'D:/Users/Test/.claude/agy-delegate/agy-delegate.mjs')
// Direct wrapper checks use the same exported handlers without cloud calls.
function wrapperRuntime(response: any, files: Record<string, string> = {}) {
  const seen: any = { argv: [], options: null, reads: [] }
  const $ = {
    env: { get: async (key: string) => key === 'USERPROFILE' ? 'D:/Users/Test' : key === 'TEMP' ? 'D:/Temp' : undefined },
    fs: { write: async () => {}, read: async (path: string) => { seen.reads.push(path); if (!(path in files)) throw new Error('missing'); return files[path] } },
    process: { run: async (argv: any, options: any) => { seen.argv = argv; seen.options = options; if (response instanceof Error) throw response; return typeof response === 'function' ? response(argv) : response } },
  }
  return { $, seen }
}
const shortReceipt = (exit = 0) => ({ version: 1, status: exit === 3 ? 'audit-failed' : exit === 5 ? 'blocked' : 'completed-unverified', exit_code: exit, needs_review: true, warnings: ['warning'.repeat(6000)], blockers: ['blocker'.repeat(6000)], unverified: ['unverified'.repeat(6000)], output_path: 'D:/out.md', receipt_path: 'D:/out.md.receipt.json' })

test('GPT short: only receipt returned; safety fields survive long output and exit3/blocked', async () => {
  for (const exit of [0, 3, 5]) {
    const receipt = shortReceipt(exit)
    const { $, seen } = wrapperRuntime((argv: string[]) => { Object.assign(receipt, { request_id: argv[argv.indexOf('--request-id') + 1] }); return { exitCode: exit, stdout: JSON.stringify(receipt), stderr: '' } }, { 'D:/out.md': 'BODY'.repeat(30000) })
    const r: any = await delegateCall($, { tier: 'terra', task: 'test', out: 'D:/out.md', report: 'short' })
    expect(seen.argv).toContain('--report'); expect(seen.argv).toContain('short')
    expect(JSON.parse(r.text)).toEqual(receipt); expect(r.text).not.toContain('BODY')
  }
})
test('GPT short: missing output/receipt, nonzero and runtime interruption never become success', async () => {
  for (const files of [{}, { 'D:/out.md.receipt.json': JSON.stringify(shortReceipt()) }]) {
    const { $ } = wrapperRuntime({ exitCode: 0, stderr: '' }, files)
    const r: any = await delegateCall($, { tier: 'terra', task: 'test', out: 'D:/out.md', report: 'short' })
    expect(r.deny).toContain('receipt-or-output-invalid')
  }
  const { $ } = wrapperRuntime(new Error('cancelled'))
  const r: any = await delegateCall($, { tier: 'terra', task: 'test', out: 'D:/out.md', report: 'short' })
  expect(r.deny).toContain('not confirmed')
  const failed = { ...shortReceipt(2), status: 'failed' }
  const f: any = await delegateCall(wrapperRuntime((argv: string[]) => ({ exitCode: 2, stdout: JSON.stringify({ ...failed, request_id: argv[argv.indexOf('--request-id') + 1] }) })).$, { tier: 'terra', task: 'test', out: 'D:/out.md', report: 'short' })
  expect(JSON.parse(f.deny).status).toBe('failed')
})
test('agy wrapper: every explicit option forwards unchanged; stdout receipt only, no answer reads', async () => {
  const receipt = { status: 'completed-unverified', exit_code: 0, receipt_path: 'D:/receipt.json', warnings: ['keep'], needs_review: true }
  const { $, seen } = wrapperRuntime({ exitCode: 0, stdout: JSON.stringify(receipt), stderr: '' })
  const r: any = await agyDelegateCall($, { task: 'brief', inputs: ['D:/a', 'D:/b'], tools: 'code', model: 'explicit-slug', resume: 'D:/prior.json', allow_commands: ['node --test', 'python test.py'], timeout: 123, quota_group: 'explicit group', reserve_percent: 12, work_root: 'D:/work', dry_run: true })
  expect(seen.argv.slice(0, 2)).toEqual(['node', 'D:/Users/Test/.claude/agy-delegate/agy-delegate.mjs'])
  expect(seen.argv.slice(4)).toEqual(['--input', 'D:/a', '--input', 'D:/b', '--allow-command', 'node --test', '--allow-command', 'python test.py', '--tools', 'code', '--model', 'explicit-slug', '--resume', 'D:/prior.json', '--timeout', '123', '--quota-group', 'explicit group', '--reserve-percent', '12', '--work-root', 'D:/work', '--dry-run'])
  expect(seen.options.timeoutMs).toBe(183000); expect(seen.reads.length).toBe(0)
  expect(JSON.parse(r.text).status).toBe('completed-unverified')
})
test('agy wrapper: quota unknown, blocked, audit-failed, timeout, malformed/missing receipt and nonzero deny', async () => {
  for (const [exit, status] of [[2, 'failed'], [5, 'blocked'], [3, 'audit-failed'], [4, 'failed'], [2, 'completed-unverified'], [0, 'audit-failed']] as const) {
    const receipt = { status, exit_code: exit, receipt_path: 'D:/receipt.json', warnings: ['quota unknown / inspect'], needs_review: true }
    const r: any = await agyDelegateCall(wrapperRuntime({ exitCode: exit, stdout: JSON.stringify(receipt) }).$, { task: 'test' })
    expect(JSON.parse(r.deny).status).toBe(status)
  }
  for (const stdout of ['', 'not-json']) {
    const r: any = await agyDelegateCall(wrapperRuntime({ exitCode: 0, stdout }).$, { task: 'test' })
    expect(r.deny).toContain('receipt-invalid')
  }
  for (const message of ['timeout', 'cancelled']) {
    const r: any = await agyDelegateCall(wrapperRuntime(new Error(message)).$, { task: 'test' })
    expect(r.deny).toContain('does not confirm child-tree termination')
  }
})
test('task_ref 原樣轉交兩個 runner；非字串被拒；agy timeout 上限 540 秒（2026-11-15）', async () => {
  const receipt = { status: 'completed-unverified', exit_code: 0, receipt_path: 'D:/receipt.json', warnings: [], needs_review: true }
  const a = wrapperRuntime({ exitCode: 0, stdout: JSON.stringify(receipt), stderr: '' })
  await agyDelegateCall(a.$, { task: 'brief', task_ref: 'T-2026-11-15 件3', timeout: 540 })
  expect(a.seen.argv.slice(-4)).toEqual(['--timeout', '540', '--task-ref', 'T-2026-11-15 件3'])
  expect(a.seen.options.timeoutMs).toBe(600000)
  for (const timeout of [541, 900, 1800]) {
    const r: any = await agyDelegateCall(wrapperRuntime({ exitCode: 0 }).$, { task: 'x', timeout })
    expect(r.deny).toContain('1..540')
  }
  expect(((await agyDelegateCall(wrapperRuntime({ exitCode: 0 }).$, { task: 'x', task_ref: 7 })) as any).deny).toContain('task_ref')
  const g = wrapperRuntime((argv: string[]) => ({ exitCode: 0, stdout: JSON.stringify({ ...shortReceipt(), request_id: argv[argv.indexOf('--request-id') + 1] }), stderr: '' }), { 'D:/out.md': 'body' })
  await delegateCall(g.$, { tier: 'terra', task: 'test', out: 'D:/out.md', report: 'short', task_ref: 'T-1' })
  expect(g.seen.argv[g.seen.argv.indexOf('--task-ref') + 1]).toBe('T-1')
  const none = wrapperRuntime((argv: string[]) => ({ exitCode: 0, stdout: JSON.stringify({ ...shortReceipt(), request_id: argv[argv.indexOf('--request-id') + 1] }), stderr: '' }), { 'D:/out.md': 'body' })
  await delegateCall(none.$, { tier: 'terra', task: 'test', out: 'D:/out.md', report: 'short' })
  expect(none.seen.argv).not.toContain('--task-ref')
  expect(((await delegateCall(wrapperRuntime({ exitCode: 0 }).$, { tier: 'terra', task: 'x', task_ref: ['a'] })) as any).deny).toContain('task_ref')
})

test('agy web 模式：web_allow 與 web_search_budget 轉成 runner 旗標（2026-11-19）', async () => {
  const receipt = { status: 'completed-unverified', exit_code: 0, receipt_path: 'D:/receipt.json', warnings: [], needs_review: true }
  const a = wrapperRuntime({ exitCode: 0, stdout: JSON.stringify(receipt), stderr: '' })
  await agyDelegateCall(a.$, { task: 'brief', tools: 'web', web_allow: ['github.com', 'example.org'], web_search_budget: 5, web_read_budget: 4 })
  const v = a.seen.argv
  expect(v[v.indexOf('--web-read-budget') + 1]).toBe('4')
  expect(v[v.indexOf('--tools') + 1]).toBe('web')
  expect(v.filter((x: string, i: number) => v[i - 1] === '--web-allow')).toEqual(['github.com', 'example.org'])
  expect(v[v.indexOf('--web-search-budget') + 1]).toBe('5')
  expect(((await agyDelegateCall(wrapperRuntime({ exitCode: 0 }).$, { task: 'x', web_allow: 'github.com' })) as any).deny).toContain('web_allow')
})

test('GPT short: mismatched invocation receipt is rejected even with matching sidecar', async () => {
  const receipt = { ...shortReceipt(), request_id: 'another-call' }
  const { $, seen } = wrapperRuntime({ exitCode: 0, stdout: JSON.stringify(receipt) }, { 'D:/out.md': 'body', 'D:/out.md.receipt.json': JSON.stringify(receipt) })
  const r: any = await delegateCall($, { tier: 'terra', task: 'test', out: 'D:/out.md', report: 'short' })
  expect(r.deny).toContain('receipt-or-output-invalid'); expect(seen.reads.length).toBe(0)
})
test('GPT short: task filesystem errors return structured failure without launching', async () => {
  const { $, seen } = wrapperRuntime({ exitCode: 0 })
  $.fs.write = async () => { throw new Error('EACCES fixture') }
  const r: any = await delegateCall($, { tier: 'terra', task: 'test', report: 'short' })
  expect(JSON.parse(r.deny).warnings[0]).toContain('EACCES'); expect(seen.argv.length).toBe(0)
})
