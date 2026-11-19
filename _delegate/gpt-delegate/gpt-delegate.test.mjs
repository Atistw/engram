import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync, readFileSync, existsSync, mkdirSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { join } from 'node:path'
import { spawnSync, spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { tmpdir } from 'node:os'
const script = fileURLToPath(new URL('./gpt-delegate.mjs', import.meta.url))
// 暫存放系統暫存目錄：放在測試檔旁邊時，安裝位置 ~/.claude 底下的路徑會被 code 模式的 .claude 防護擋下（2026-11-15）
const report = () => ({ summary: 's'.repeat(1000), answer: 'BODY'.repeat(20000), warnings: ['late warning'.repeat(1000)], blockers: ['late blocker'.repeat(1000)], unverified: ['late unknown'.repeat(1000)], checks: ['local fake only'] })
function run(text, options = {}) {
  const root = mkdtempSync(join(tmpdir(), 'gpt-report-test-'))
  const task = join(root, 'task.txt'), out = options.badParent ? join(root, 'missing', 'answer.md') : join(root, 'answer.md'), fake = join(root, 'fake.cjs')
  writeFileSync(task, 'test')
  if (options.badReceipt) mkdirSync(`${out}.receipt.json`)
  const called = join(root, 'pi-called')
  const inputs = (options.inputs ?? []).map((data, i) => {
    const path = join(root, `input-${i}.bin`)
    writeFileSync(path, data)
    return path
  })
  const stream = options.stream ?? ((options.read || options.code) ? JSON.stringify({ type: 'tool_execution_start', toolName: 'read', args: { path: join(root, '..', 'outside.txt') } }) + '\n' + JSON.stringify({ type: 'agent_end', messages: [{ role: 'assistant', content: [{ type: 'text', text }] }] }) : text)
  writeFileSync(fake, `require('node:fs').writeFileSync(${JSON.stringify(called)}, 'called');${options.badReceiptLate ? `require('node:fs').mkdirSync(${JSON.stringify(out + '.receipt.json')});` : ''}${options.code ? `require('node:fs').writeFileSync(process.env.GPT_CODE_LOG, JSON.stringify({tool:'bash',reason:'blocked fixture',input:'full unsafe input'}));` : ''}process.stdout.write(${JSON.stringify(stream)});process.exitCode=${options.exit ?? 0}`)
  const r = spawnSync(process.execPath, [script, '--tier', 'terra', '--task', task, '--out', out, '--cwd', root, '--force', ...inputs.flatMap(p => ['--input', p]), ...(options.full ? [] : ['--report', 'short']), ...(options.read ? ['--tools', 'read', '--allow', task] : []), ...(options.code ? ['--tools', 'code', '--work', join(root, 'workspace')] : []), ...(options.args ?? [])], { env: { ...process.env, TEMP: root, TMP: root, TMPDIR: root, GPT_PI_CLI: fake }, encoding: 'utf8', timeout: 10000 })
  return { ...r, out, called, inputs }
}
test('short: long complete output on disk, safety fields untruncated, blockers not success', () => {
  const data = report(), r = run(JSON.stringify(data)), j = JSON.parse(r.stdout)
  assert.equal(r.status, 5, r.stderr); assert.equal(j.status, 'blocked'); assert.equal(j.summary.length, 400)
  for (const k of ['blockers', 'unverified']) assert.deepEqual(j[k], data[k])
  assert.ok(j.warnings.includes(data.warnings[0]))
  assert.ok(!('answer' in j)); assert.ok(readFileSync(r.out, 'utf8').includes(data.answer)); assert.deepEqual(JSON.parse(readFileSync(j.receipt_path)), j)
})
test('short: audit exit3 preserves structured safety fields and violations', () => {
  const data = report(), r = run(JSON.stringify(data), { read: true }), j = JSON.parse(r.stdout)
  assert.equal(r.status, 3, r.stderr); assert.equal(j.status, 'audit-failed'); assert.deepEqual(j.blockers, data.blockers); assert.deepEqual(j.unverified, data.unverified); assert.ok(j.warnings.some(w => w.includes('outside.txt')))
})
test('short: nonzero, empty and invalid model output fail closed with receipt', () => {
  for (const [text, options] of [['partial', { exit: 7 }], ['', {}], ['not structured', {}]]) {
    const r = run(text, options), j = JSON.parse(r.stdout)
    assert.equal(r.status, 2, r.stderr); assert.notEqual(j.status, 'completed-unverified'); assert.ok(j.unverified.length); assert.ok(readFileSync(j.raw_path, 'utf8').includes(text))
  }
})
test('old default: plain full output unchanged; audit remains exit3', () => {
  const r = run('FULL'.repeat(20000), { full: true }); assert.equal(r.status, 0, r.stderr); assert.equal(readFileSync(r.out, 'utf8'), 'FULL'.repeat(20000) + '\n'); assert.equal(r.stdout, '')
  const audit = run('old answer', { full: true, read: true }); assert.equal(audit.status, 3); assert.ok(readFileSync(audit.out, 'utf8').includes('old answer'))
})
test('short: completed-unverified is execution delivery only, complete answer retained', () => {
  const data = { ...report(), blockers: [] }, r = run(JSON.stringify(data)), j = JSON.parse(r.stdout)
  assert.equal(r.status, 0, r.stderr); assert.equal(j.status, 'completed-unverified'); assert.equal(j.needs_review, true)
  assert.deepEqual(j.unverified, data.unverified); assert.ok(readFileSync(r.out, 'utf8').includes(data.answer))
})
test('short: machine code-guard warnings and log path survive missing model output/nonzero', () => {
  const r = run('', { code: true, exit: 7 }), j = JSON.parse(r.stdout)
  assert.equal(r.status, 2, r.stderr); assert.ok(j.warnings.some(w => w.includes('blocked fixture') && w.includes('full unsafe input')))
  assert.ok(readFileSync(j.guard_log_path, 'utf8').includes('full unsafe input'))
})

test('short: successful code output is pure complete executor JSON with machine guard warnings', () => {
  const data = { ...report(), blockers: [] }, r = run(JSON.stringify(data), { code: true }), j = JSON.parse(r.stdout)
  assert.equal(r.status, 0, r.stderr); assert.deepEqual(JSON.parse(readFileSync(r.out, 'utf8')), data)
  assert.ok(j.warnings.some(w => w.includes('blocked fixture'))); assert.ok(j.workspace); assert.ok(j.guard_log_path)
})
test('short: actual nonexistent output parent returns stdout failure even without writable receipt', () => {
  const r = run(JSON.stringify(report()), { badParent: true }), j = JSON.parse(r.stdout)
  assert.equal(r.status, 2); assert.equal(j.status, 'failed'); assert.ok(j.request_id)
  assert.ok(j.warnings.some(w => w.includes('ENOENT'))); assert.equal(existsSync(j.receipt_path), false)
})
test('short: real concurrent same-out calls reject second without overwriting first artifacts', async () => {
  const root = mkdtempSync(join(tmpdir(), 'gpt-concurrent-')), task = join(root, 'task.txt'), out = join(root, 'out.json'), fake = join(root, 'fake.cjs'), ready = join(root, 'ready')
  const data = { ...report(), blockers: [], warnings: ['original warning'] }
  writeFileSync(task, 'test')
  writeFileSync(fake, `require('node:fs').writeFileSync(${JSON.stringify(ready)}, 'ready'); setTimeout(() => process.stdout.write(${JSON.stringify(JSON.stringify(data))}), 1500)`)
  const argv = id => [script, '--tier', 'terra', '--task', task, '--out', out, '--cwd', root, '--force', '--report', 'short', '--request-id', id]
  const env = { ...process.env, TEMP: root, TMP: root, TMPDIR: root, GPT_PI_CLI: fake }
  const child = spawn(process.execPath, argv('first'), { env }); let stdout = '', stderr = ''
  child.stdout.on('data', d => stdout += d); child.stderr.on('data', d => stderr += d)
  const completed = new Promise(resolve => child.on('close', resolve))
  const deadline = Date.now() + 5000
  while (!existsSync(ready) && Date.now() < deadline) await new Promise(r => setTimeout(r, 20))
  assert.ok(existsSync(ready))
  const second = spawnSync(process.execPath, argv('second'), { env, encoding: 'utf8' })
  assert.equal(second.status, 2, second.stderr); assert.equal(JSON.parse(second.stdout).request_id, 'second')
  assert.equal(await completed, 0, stderr)
  const first = JSON.parse(stdout), saved = JSON.parse(readFileSync(`${out}.receipt.json`, 'utf8'))
  assert.equal(saved.request_id, 'first'); assert.deepEqual(saved, first); assert.ok(saved.warnings.includes('original warning'))
  assert.deepEqual(JSON.parse(readFileSync(out, 'utf8')), data); assert.equal(readFileSync(`${out}.raw.txt`, 'utf8'), JSON.stringify(data))
  assert.equal(existsSync(`${out}.short.lock`), false)
})

test('short: receipt invalidation and persistence filesystem errors do not recurse or throw', () => {
  const r = run(JSON.stringify(report()), { badReceipt: true }), j = JSON.parse(r.stdout)
  assert.equal(r.status, 2, r.stderr); assert.equal(j.status, 'failed')
  assert.ok(j.warnings.some(w => w.includes('Receipt persistence failed')))
  assert.equal(existsSync(`${r.out}.short.lock`), false)
})

test('short: provenance fields and last nonempty assistant model', () => {
  const data = { ...report(), blockers: [] }
  const stream = [
    { type: 'message_end', message: { role: 'assistant', model: 'first' } },
    { type: 'message_end', message: { role: 'assistant', model: 'actual-model' } },
    { type: 'message_end', message: { role: 'user', model: 'not-assistant' } },
    { type: 'agent_end', messages: [{ role: 'assistant', model: '  ', content: [{ type: 'text', text: JSON.stringify(data) }] }] },
  ].map(e => JSON.stringify(e)).join('\n')
  const r = run('', { stream, inputs: [Buffer.from([0, 255, 10]), Buffer.from('附件')], args: ['--task-ref', ' 原樣 任務 🧪 '] })
  const j = JSON.parse(r.stdout)
  assert.equal(r.status, 0, r.stderr)
  assert.equal(j.tier, 'terra'); assert.equal(j.model, 'actual-model'); assert.equal(j.task_ref, ' 原樣 任務 🧪 ')
  assert.deepEqual(j.inputs, r.inputs.map(path => {
    const bytes = readFileSync(path)
    return { path, bytes: bytes.length, sha256: createHash('sha256').update(bytes).digest('hex') }
  }))
  assert.deepEqual(JSON.parse(readFileSync(j.receipt_path)), j)
})
test('short: absent task-ref, inputs and model preserve legacy delivery', () => {
  const r = run(JSON.stringify({ ...report(), blockers: [] })), j = JSON.parse(r.stdout)
  assert.equal(r.status, 0, r.stderr); assert.equal(j.task_ref, null); assert.equal(j.model, null)
  assert.equal(j.tier, 'terra'); assert.deepEqual(j.inputs, [])
})
test('short: task-ref rejects invalid values before Pi', () => {
  for (const value of [undefined, '', 'x'.repeat(129), 'a\nb', 'a\rb', 'a\tb', 'a\u007fb', 'a\u0085b', 'a\u2028b', 'a\u2029b']) {
    const r = run('unused', { args: value === undefined ? ['--task-ref'] : ['--task-ref', value] })
    const j = JSON.parse(r.stdout)
    assert.equal(r.status, 2, r.stderr); assert.equal(j.status, 'failed')
    assert.ok(j.warnings.some(w => w.includes('--task-ref'))); assert.equal(existsSync(r.called), false)
  }
})
test('short: task-ref accepts 1 and 128 characters unchanged', () => {
  for (const value of ['x', '--literal', '🧪'.repeat(128)]) {
    const r = run(JSON.stringify({ ...report(), blockers: [] }), { args: ['--task-ref', value] })
    assert.equal(r.status, 0, r.stderr); assert.equal(JSON.parse(r.stdout).task_ref, value)
  }
})
test('full: task-ref adds no receipt or output header', () => {
  const r = run('legacy', { full: true, args: ['--task-ref', 'ref'] })
  assert.equal(r.status, 0, r.stderr); assert.equal(readFileSync(r.out, 'utf8'), 'legacy\n')
  assert.equal(existsSync(r.out + '.receipt.json'), false)
})

test('short: late receipt write failure returns stdout failure rather than completed delivery', () => {
  const data = { ...report(), blockers: [] }, r = run(JSON.stringify(data), { badReceiptLate: true }), j = JSON.parse(r.stdout)
  assert.equal(r.status, 2, r.stderr); assert.equal(j.exit_code, 2); assert.equal(j.status, 'failed')
  assert.ok(j.warnings.some(w => w.includes('Receipt persistence failed')))
  assert.deepEqual(JSON.parse(readFileSync(r.out, 'utf8')), data)
})
