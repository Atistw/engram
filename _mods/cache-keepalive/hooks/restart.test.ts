import { test, expect, mock } from 'claude-code/testing'

test('重啟還原已過期的活動，不自動保活', async ($, on) => {
  const now = Date.UTC(2026, 9, 27, 4)
  const clock = mock.clock(on, { now })
  const forks: unknown[] = []
  on('env.get', (_: any, e: any) => ({ value: e.name === 'HOME' ? '/home/test' : undefined }) as any)
  on('fs.read', () => { throw new Error('ENOENT') })
  on('fs.write', () => ({ value: undefined }) as any)
  on('session.id', () => ({ value: 'one' }) as any)
  on('store.get', () => ({ value: now - 105 * 60_000 }) as any)
  on('command.register', () => ({ value: undefined }) as any)
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('model.fork', (_: any, e: any) => { forks.push(e); return { value: { isAnswered: true } } as any })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.advance(54 * 60_000)
  expect(forks.length).toBe(0)
})
