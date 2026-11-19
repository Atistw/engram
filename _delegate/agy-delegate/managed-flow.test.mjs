import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, readFileSync, rmSync, linkSync, symlinkSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
const temp = () => mkdtempSync(join(tmpdir(), 'agy-flow-'));
const fixture = fileURLToPath(new URL('./fake-agy.fixture.mjs', import.meta.url));
async function invoke(args) {
  const moduleUrl = new URL('./agy-delegate.mjs', import.meta.url).href;
  const source = `import { main } from ${JSON.stringify(moduleUrl)};try { process.exitCode = await main(${JSON.stringify(args)}, { agy: ${JSON.stringify(process.execPath)}, agyArgs: ${JSON.stringify([fixture])} }); } catch(e) { console.error(e.message); process.exitCode=2; }`;
  const r = spawnSync(process.execPath, ['--input-type=module', '-e', source], { encoding: 'utf8', timeout: 15000 });
  if (!r.stdout.trim()) throw new Error(r.stderr || String(r.error));
  return { code: r.status, receipt: JSON.parse(r.stdout) };
}
async function initial(extra = [], brief = 'local test only') {
  const root = temp(), task = join(root, 'brief.md'), input = join(root, 'input.txt');
  writeFileSync(task, brief); writeFileSync(input, 'original unchanged');
  const first = await invoke(['--task', task, '--input', input, '--tools', 'files', '--work-root', root, ...extra]);
  assert.equal(first.code, 0, JSON.stringify(first.receipt));
  return { root, task, input, first, full: JSON.parse(readFileSync(first.receipt.receipt_path, 'utf8')) };
}
test('web plugin manifests reference protected runtime, node executable and bounded env', async () => {
  for (const domains of [[], ['--web-allow', 'example.com', '--web-allow', 'github.com']]) {
    const { full } = await initial(['--tools', 'web', '--web-read-budget', '3', ...domains]);
    const pluginDir = join(full.workspace, '.agents', 'plugins', 'webfetch');
    assert.deepEqual(JSON.parse(readFileSync(join(pluginDir, 'plugin.json'), 'utf8')), { name: 'webfetch' });
    const server = JSON.parse(readFileSync(join(pluginDir, 'mcp_config.json'), 'utf8')).mcpServers.webfetch;
    assert.equal(server.command, process.execPath);
    assert.deepEqual(server.args, [join(full.task_root, 'runtime', 'server.mjs')]);
    assert.deepEqual(server.env, { GPT_WEB_MAX_CALLS: '3', ...(domains.length ? { GPT_WEB_ALLOW: 'example.com,github.com' } : {}) });
    for (const name of ['server.mjs', 'web-fetch-core.mjs']) assert.equal(readFileSync(join(full.task_root, 'runtime', name), 'utf8'), readFileSync(new URL(`./webfetch/${name}`, import.meta.url), 'utf8'));
    const yaml = readFileSync(join(full.workspace, '.agents', 'agents', 'agy-delegate.md'), 'utf8');
    assert.match(yaml, /  - finish\n  - search_web\n/);
    assert.doesNotMatch(yaml, /call_mcp_tool|list_resources/);
  }
});
test('budget denies warn without audit failure, non-budget denies still fail', async () => {
  const { full } = await initial(['--tools', 'web', '--web-search-budget', '1', '--web-read-budget', '1'], 'FIXTURE:budgets');
  assert.equal(full.status, 'completed-unverified');
  assert.equal(full.guard.denied.length, 2);
  assert.ok(full.warnings.includes('web budget reached: 2 denied calls'));
  assert.deepEqual(full.tool_audit.violations, []);
  const root = temp(), task = join(root, 'brief.md'); writeFileSync(task, 'FIXTURE:bad-target');
  const denied = await invoke(['--task', task, '--tools', 'web', '--work-root', root]);
  assert.equal(denied.code, 3);
  assert.equal(denied.receipt.status, 'audit-failed');
  assert.ok(denied.receipt.warnings.includes('Guard denied tool calls; review required'));
});
for (const name of ['server.mjs', 'web-fetch-core.mjs', 'plugin.json', 'mcp_config.json']) test(`tampered ${name} fails post-run hash audit`, async () => {
  const root = temp(), task = join(root, 'brief.md'); writeFileSync(task, `FIXTURE:tamper-${name}`);
  const r = await invoke(['--task', task, '--tools', 'web', '--work-root', root]);
  assert.equal(r.code, 3, JSON.stringify(r.receipt));
  assert.equal(r.receipt.status, 'audit-failed');
  assert.ok(r.receipt.warnings.some(w => w.includes('Runtime/plugin configuration changed:')));
});
for (const name of ['server.mjs', 'web-fetch-core.mjs', 'plugin.json', 'mcp_config.json']) test(`resume rejects linked webfetch ${name} before runner writes`, async () => {
  const { task, first, full } = await initial(['--tools', 'web']);
  const sentinel = join(temp(), 'sentinel.txt'); writeFileSync(sentinel, 'do not overwrite');
  const target = name.endsWith('.json') ? join(full.workspace, '.agents', 'plugins', 'webfetch', name) : join(full.task_root, 'runtime', name);
  rmSync(target); linkSync(sentinel, target);
  const before = readFileSync(join(full.task_root, 'task.json'), 'utf8');
  await assert.rejects(invoke(['--task', task, '--resume', first.receipt.receipt_path]), /Linked/);
  assert.equal(readFileSync(sentinel, 'utf8'), 'do not overwrite');
  assert.equal(readFileSync(join(full.task_root, 'task.json'), 'utf8'), before);
  assert.equal(existsSync(join(full.task_root, 'run.lock')), false);
});
test('non-web managed modes do not install webfetch plugin', async () => {
  for (const mode of ['none', 'files', 'code']) {
    const { full } = await initial(['--tools', mode, ...(mode === 'code' ? ['--allow-command', 'node --test'] : [])]);
    assert.equal(existsSync(join(full.workspace, '.agents', 'plugins', 'webfetch')), false);
    assert.equal(existsSync(join(full.task_root, 'runtime', 'server.mjs')), false);
    assert.equal(full.status, 'completed-unverified');
  }
});
test('web managed flow collects all string arguments and locks domains on resume', async () => {
  const { task, first, full } = await initial(['--tools', 'web', '--web-allow', 'example.com']);
  assert.deepEqual(full.urls, ['local research query', 'docs.example.com', 'https://docs.example.com/page']);
  assert.deepEqual(full.tool_audit.violations, []);
  const markerPath = join(full.task_root, 'task.json'), before = readFileSync(markerPath, 'utf8');
  await assert.rejects(invoke(['--task', task, '--resume', first.receipt.receipt_path, '--web-allow', 'other.test']), /Resume cannot change web domain permissions/);
  assert.equal(readFileSync(markerPath, 'utf8'), before);
  const same = await invoke(['--task', task, '--resume', first.receipt.receipt_path, '--web-allow', 'example.com']);
  assert.equal(same.code, 0);
  const next = await invoke(['--task', task, '--resume', same.receipt.receipt_path]);
  assert.equal(next.code, 0);
  const inherited = JSON.parse(readFileSync(next.receipt.receipt_path, 'utf8'));
  const prompt = readFileSync(join(inherited.receipt_path, '..', 'prompt.txt'), 'utf8');
  assert.ok(prompt.includes('original unchanged'));
  assert.deepEqual(JSON.parse(readFileSync(join(full.task_root, 'task.json'), 'utf8')).domains, ['example.com']);
});
test('web budgets persist in marker, guard config and prompt; resume inherits and rejects changes', async () => {
  for (const custom of [false, true]) {
    const flags = custom ? ['--web-search-budget', '3', '--web-read-budget', '2'] : [];
    const { task, first, full } = await initial(['--tools', 'web', ...flags]);
    const markerPath = join(full.task_root, 'task.json'), before = readFileSync(markerPath, 'utf8');
    const budgets = { webSearchBudget: custom ? 3 : 8, webReadBudget: custom ? 2 : 6 };
    const verify = receipt => {
      const marker = JSON.parse(readFileSync(markerPath, 'utf8'));
      const config = JSON.parse(readFileSync(join(receipt.receipt_path, '..', 'guard-config.json'), 'utf8'));
      const current = JSON.parse(readFileSync(join(full.task_root, 'guard-current.json'), 'utf8'));
      for (const [key, value] of Object.entries(budgets)) {
        assert.equal(marker[key], value); assert.equal(config[key], value); assert.equal(current[key], value);
      }
      const prompt = readFileSync(join(receipt.receipt_path, '..', 'prompt.txt'), 'utf8');
      assert.ok(prompt.includes(`Search at most ${budgets.webSearchBudget} times`));
      for (const text of ['每次開頁最多回傳 5,000 字元', '需要後文時用 Arguments {"url": "...", "start": N} 分段讀', '分段讀也計入開頁次數', '額度用完、頁面過大讀不完都寫在 unverified，不是 blockers', 'blockers 只放任務本身做不到的事']) assert.ok(prompt.includes(text), `Missing prompt instruction: ${text}`);
      assert.match(prompt, /finish/);
    };
    verify(full);
    for (const flag of ['--web-search-budget', '--web-read-budget']) {
      await assert.rejects(invoke(['--task', task, '--resume', first.receipt.receipt_path, flag, '4']), /Resume cannot change web .* budget/);
      assert.equal(readFileSync(markerPath, 'utf8'), before);
      assert.equal(existsSync(join(full.task_root, 'run.lock')), false);
    }
    const next = await invoke(['--task', task, '--resume', first.receipt.receipt_path, ...flags]);
    assert.equal(next.code, 0);
    verify(JSON.parse(readFileSync(next.receipt.receipt_path, 'utf8')));
    const inherited = await invoke(['--task', task, '--resume', next.receipt.receipt_path]);
    assert.equal(inherited.code, 0);
    verify(JSON.parse(readFileSync(inherited.receipt.receipt_path, 'utf8')));
  }
  const files = await initial();
  for (const flag of ['--web-search-budget', '--web-read-budget']) await assert.rejects(invoke(['--task', files.task, '--resume', files.first.receipt.receipt_path, flag, '8']), /web/);
});

test('web unrestricted continuation cannot add domains; non-web resume rejects web-allow', async () => {
  const web = await initial(['--tools', 'web']);
  await assert.rejects(invoke(['--task', web.task, '--resume', web.first.receipt.receipt_path, '--web-allow', 'example.com']), /Resume cannot change web domain permissions/);
  const files = await initial();
  await assert.rejects(invoke(['--task', files.task, '--resume', files.first.receipt.receipt_path, '--web-allow', 'example.com']), /web/);
});

test('full managed continuation: real fake CLI, guard, audit, receipt binding and usage delta', async () => {
  const { task, input, first, full } = await initial();
  assert.equal(full.status, 'completed-unverified'); assert.equal(full.guard.ready, true); assert.equal(full.tool_audit.calls.length, 1);
  const next = await invoke(['--task', task, '--resume', first.receipt.receipt_path]);
  assert.equal(next.code, 0, JSON.stringify(next.receipt));
  const second = JSON.parse(readFileSync(next.receipt.receipt_path, 'utf8'));
  assert.equal(second.task_id, full.task_id); assert.equal(second.workspace, full.workspace); assert.equal(second.conversation_id, full.conversation_id);
  assert.equal(second.usage_delta.total_tokens, 50); assert.equal(readFileSync(join(full.workspace, 'delivered.txt'), 'utf8'), 'continued');
  assert.equal(readFileSync(input, 'utf8'), 'original unchanged'); assert.equal(existsSync(join(full.task_root, 'run.lock')), false);
  const marker = JSON.parse(readFileSync(join(full.task_root, 'task.json'), 'utf8')); assert.equal(marker.last_receipt, second.receipt_path);
  await assert.rejects(invoke(['--task', task, '--resume', first.receipt.receipt_path]), /latest bound/);
});
test('task-ref continuation inherits, accepts identical value and rejects changes before agy', async () => {
  const value = ' 外派/任務-😀 ';
  const { task, first, full } = await initial(['--task-ref', value]);
  assert.equal(full.task_ref, value);
  const markerPath = join(full.task_root, 'task.json');
  const before = readFileSync(markerPath, 'utf8');
  await assert.rejects(invoke(['--task', task, '--resume', first.receipt.receipt_path, '--task-ref', 'different']), /Resume cannot change task reference/);
  assert.equal(readFileSync(markerPath, 'utf8'), before);
  assert.equal(existsSync(join(full.task_root, 'run.lock')), false);
  const next = await invoke(['--task', task, '--resume', first.receipt.receipt_path]);
  assert.equal(next.code, 0);
  const second = JSON.parse(readFileSync(next.receipt.receipt_path, 'utf8'));
  assert.equal(second.task_ref, value);
  const same = await invoke(['--task', task, '--resume', next.receipt.receipt_path, '--task-ref', value, '--dry-run']);
  assert.equal(same.code, 0);
  assert.equal(JSON.parse(readFileSync(same.receipt.receipt_path, 'utf8')).task_ref, value);
  assert.equal(JSON.parse(readFileSync(markerPath, 'utf8')).task_ref, value);
});
test('task-ref omitted remains null across managed continuation', async () => {
  const { task, first, full } = await initial();
  assert.equal(full.task_ref, null);
  await assert.rejects(invoke(['--task', task, '--resume', first.receipt.receipt_path, '--task-ref', 'new']), /Resume cannot change task reference/);
  const next = await invoke(['--task', task, '--resume', first.receipt.receipt_path]);
  assert.equal(next.code, 0);
  assert.equal(JSON.parse(readFileSync(next.receipt.receipt_path, 'utf8')).task_ref, null);
});
for (const name of ['core.mjs', 'guard.mjs']) for (const kind of ['hardlink', 'symlink', 'junction']) {
  test(`actual resume->copy rejects runtime/${name} ${kind}, sentinel and prior artifacts unchanged`, async t => {
    const { task, first, full } = await initial();
    const outside = temp(), sentinel = join(outside, 'sentinel.txt'), target = join(full.task_root, 'runtime', name);
    writeFileSync(sentinel, 'outside must not change'); rmSync(target);
    if (kind === 'hardlink') linkSync(sentinel, target);
    else if (kind === 'junction') symlinkSync(outside, target, process.platform === 'win32' ? 'junction' : 'dir');
    else {
      try { symlinkSync(sentinel, target, 'file'); }
      catch (e) { if (e.code !== 'EPERM') throw e; t.skip('OS denies file symlink creation; hardlink and junction cases run separately'); return; }
    }
    const markerBefore = readFileSync(join(full.task_root, 'task.json'), 'utf8');
    await assert.rejects(invoke(['--task', task, '--resume', first.receipt.receipt_path]), /Linked/);
    assert.equal(readFileSync(sentinel, 'utf8'), 'outside must not change');
    assert.equal(readFileSync(join(full.task_root, 'task.json'), 'utf8'), markerBefore);
    assert.equal(existsSync(join(full.task_root, 'run.lock')), false);
  });
}
