import { test, expect } from 'claude-code/testing'
import { delegateCall, verdict, quotaLine } from './register'
const rt = () => { const seen: any = { argv: [] }; return { seen, $: { env: { get: async (k: string) => k === 'TEMP' ? 'D:/Temp' : k === 'USERPROFILE' ? 'D:/U' : undefined }, fs: { write: async () => {}, read: async () => 'BODY' }, process: { run: async (a: any) => { seen.argv = a; return { exitCode: 0, stdout: '', stderr: '' } } } } } }
const g = (five: number, week: number) => ({ plan: 'plus', limits: [{ name: '5h', pct: five, reset: '' }, { name: '7d', pct: week, reset: '' }] }) as any
test('verdict thresholds', () => {
  expect(verdict(g(10, 10))).toBe('夠'); expect(verdict(g(70, 10))).toBe('不夠'); expect(verdict(g(10, 69))).toBe('夠')
  expect(verdict(null)).toBe('未知'); expect(verdict({ error: 'x' } as any)).toBe('未知'); expect(verdict(g(10, 10), 5)).toBe('不夠')
  expect(quotaLine(null)).toContain('未知')
})
test('gpt arg validation', async () => {
  const cases: any[] = [[{ tier: 'bogus', task: 'x' }, 'tier'], [{ tier: 'terra', task: ' ' }, 'task'], [{ tier: 'terra', task: 'x', tools: 'read' }, 'allow'], [{ tier: 'terra', task: 'x', tools: 'read', allow: ['C:/u/.claude/x'] }, '.claude'], [{ tier: 'terra', task: 'x', tools: 'read', allow: ['C:/u/.pi/auth.json'] }, '.pi'], [{ tier: 'terra', task: 'x', tools: 'code', allow: ['a'] }, 'allow'], [{ tier: 'terra', task: 'x', web_allow: ['a.com'] }, 'web_allow'], [{ tier: 'terra', task: 'x', copy: ['a'] }, 'copy'], [{ tier: 'terra', task: 'x', tools: 'code', work: 'D:/w/.claude' }, '.claude'], [{ tier: 'terra', task: 'x', inputs: ['~/.pi/agent/auth.json'] }, '.pi']]
  for (const c of cases) { const e = c[0]; const frag = c[1]
    const { $, seen } = rt(); const r: any = await delegateCall($, e, '/t.mjs')
    expect(r.deny ?? 'NO-DENY').toContain(frag); expect(seen.argv.length).toBe(0)
  }
})
test('gpt argv modes', async () => {
  const a = rt(); await delegateCall(a.$, { tier: 'sol', task: 'x', tools: 'read', allow: ['D:/a', 'D:/b'] }, '/t.mjs')
  expect(a.seen.argv.join(' ')).toContain('--tools read --allow D:/a --allow D:/b')
  const b = rt(); await delegateCall(b.$, { tier: 'sol', task: 'x', tools: 'code', copy: ['D:/c'], work: 'D:/w' }, '/t.mjs')
  expect(b.seen.argv.join(' ')).toContain('--tools code --copy D:/c --work D:/w')
})
