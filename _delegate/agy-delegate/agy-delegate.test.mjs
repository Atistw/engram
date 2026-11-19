import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync, readFileSync, mkdirSync, symlinkSync, existsSync, rmSync, linkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { parseArgs, assertManaged, main } from './agy-delegate.mjs';
import { toolsFor, inside, safeSource, inventory, settingsFor, parseQuota, quotaGroup, agyErrorLine, validateResult, auditEvents, briefReceipt, childEnv, runProcess, validateManagedPaths, matchGuardEvidence } from './core.mjs';
import { checkCall } from './guard.mjs';
const dir = fileURLToPath(new URL('.', import.meta.url));
const temp = () => mkdtempSync(join(tmpdir(), 'agy-test-'));
const goodResult = () => ({ status: 'SUCCESS', conversation_id: '12345678-1234-1234-1234-123456789abc', usage: { total_tokens: 42 }, structured_output: { summary: 'summary', answer: 'full answer', checks: [], unverified: [], blockers: [] } });
const quota = frac => JSON.stringify({ status: 'SUCCESS', command: { name: 'usage', data: { groups: [{ name: 'Gemini 4 Argon', buckets: [{ name: 'weekly', remaining_fraction: frac }] }] } }, num_turns: 0, usage: { total_tokens: 0 } });

test('web budget CLI validates integer range and mode', () => {
  for (const flag of ['--web-search-budget', '--web-read-budget']) {
    const key = flag === '--web-read-budget' ? 'webReadBudget' : 'webSearchBudget';
    for (const value of ['1', '50']) assert.equal(parseArgs(['--task', 'a', '--tools', 'web', flag, value])[key], Number(value));
    for (const value of ['0', '51', '-1', '1.5', 'NaN', 'Infinity', '']) assert.throws(() => parseArgs(['--task', 'a', '--tools', 'web', flag, value]), /1\.\.50/);
    for (const mode of [undefined, 'none', 'files', 'code']) assert.throws(() => parseArgs(['--task', 'a', ...(mode ? ['--tools', mode] : []), flag, '2']), /web/);
    assert.throws(() => parseArgs(['--task', 'a', '--tools', 'web', flag]), /Missing value/);
  }
});
test('web guard budget counts only allowed search rows; missing log means zero', () => {
  const root = temp(), logPath = join(root, 'guard.jsonl');
  const config = { mode: 'web', logPath, webSearchBudget: 2 };
  const search = { name: 'search_web', args: { domain: 'github.com', query: 'topic' } };
  assert.equal(checkCall(config, search).decision, 'allow');
  const rows = [{ tool: 'search_web', decision: 'allow' }, { tool: 'search_web', decision: 'deny' }, { tool: 'finish', decision: 'allow' }, { invocation: 1 }];
  const save = () => writeFileSync(logPath, rows.map(r => JSON.stringify(r)).join('\n') + '\n');
  save();
  assert.equal(checkCall(config, search).decision, 'allow');
  rows.push({ tool: 'search_web', decision: 'allow' }); save();
  assert.deepEqual(checkCall(config, search), { decision: 'deny', reason: 'web search budget reached (2); stop searching and call finish now with what you have, listing unverified items' });
  assert.equal(checkCall(config, { name: 'finish' }).decision, 'allow');
  for (const mode of ['none', 'files', 'code']) {
    assert.equal(checkCall({ ...config, mode }, { name: 'finish' }).decision, 'allow');
    assert.match(checkCall({ ...config, mode }, search).reason, /Tool not allowed/);
    if (mode !== 'none') assert.equal(checkCall({ ...config, mode, workspace: root }, { name: 'view_file', args: { AbsolutePath: root } }).decision, 'allow');
  }
});
test('web budget survives fresh guard subprocesses and records denied attempts', () => {
  const root = temp(), configPath = join(root, 'config.json'), logPath = join(root, 'guard.jsonl');
  writeFileSync(configPath, JSON.stringify({ mode: 'web', logPath, webSearchBudget: 2 }));
  const call = name => {
    const r = spawnSync(process.execPath, [join(dir, 'guard.mjs'), configPath], { input: JSON.stringify({ toolCall: { name, args: { query: 'topic', domain: 'github.com' } } }), encoding: 'utf8', timeout: 5000 });
    assert.equal(r.status, 0, r.stderr);
    return JSON.parse(r.stdout);
  };
  assert.equal(call('search_web').decision, 'allow');
  assert.equal(call('search_web').decision, 'allow');
  assert.match(call('search_web').reason, /call finish/);
  assert.match(call('search_web').reason, /call finish/);
  assert.equal(call('finish').decision, 'allow');
  const rows = readFileSync(logPath, 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(rows.filter(r => r.tool === 'search_web' && r.decision === 'allow').length, 2);
  assert.equal(rows.filter(r => r.decision === 'deny').length, 2);
});

test('web guard default budget is eight searches', () => {
  const logPath = join(temp(), 'guard.jsonl'), config = { mode: 'web', logPath };
  const rows = [];
  for (const [tool, budget] of [['search_web', 8]]) {
    for (let i = 0; i < budget; i++) {
      writeFileSync(logPath, rows.map(r => JSON.stringify(r)).join('\n'));
      assert.equal(checkCall(config, { name: tool }).decision, 'allow');
      rows.push({ tool, decision: 'allow' });
    }
    writeFileSync(logPath, rows.map(r => JSON.stringify(r)).join('\n'));
    assert.match(checkCall(config, { name: tool }).reason, /call finish/);
  }
});

test('web tools and settings isolate network from filesystem and commands', () => {
  assert.deepEqual(toolsFor('web'), ['finish', 'search_web', 'call_mcp_tool', 'list_resources']);
  const s = settingsFor('web', '.');
  assert.deepEqual(s.permissions.allow, ['read_url(*)', 'mcp(webfetch_webfetch/web_fetch)']);
  assert.ok(!s.permissions.deny.includes('mcp(*)'));
  assert.ok(!s.permissions.deny.includes('read_url(*)'));
  for (const rule of ['execute_url(*)', 'download_url(*)', 'read_file(*)', 'write_file(*)', 'command(*)', 'unsandboxed(*)']) assert.ok(s.permissions.deny.includes(rule));
  assert.deepEqual(settingsFor('web', '.', [], ['example.com', 'docs.example.org']).permissions.allow, ['read_url(example.com)', 'read_url(docs.example.org)', 'mcp(webfetch_webfetch/web_fetch)']);
  assert.deepEqual(settingsFor('web', '.', [], []).permissions.allow, ['mcp(webfetch_webfetch/web_fetch)']);
  for (const mode of ['none', 'files', 'code']) assert.ok(settingsFor(mode, '.').permissions.deny.includes('mcp(*)'));
  for (const domain of ['', 'https://example.com', '*.example.com', 'a b', 'a(b)', 'a\tb', 'example.com\n', 'a:443', '.example.com', 'a..b', '-a.com']) assert.throws(() => settingsFor('web', '.', [], [domain]));
  for (const mode of ['none', 'files', 'code']) assert.ok(settingsFor(mode, '.').permissions.deny.includes('read_url(*)'));
});
test('web args whitelist is repeatable, validated and web-only', () => {
  assert.deepEqual(parseArgs(['--task', 'a', '--tools', 'web', '--web-allow', 'example.com', '--web-allow', 'example.org']).domains, ['example.com', 'example.org']);
  for (const mode of ['none', 'files', 'code']) assert.throws(() => parseArgs(['--task', 'a', '--tools', mode, '--web-allow', 'example.com']), /web/);
  assert.throws(() => parseArgs(['--task', 'a', '--web-allow', 'example.com']), /web/);
  assert.throws(() => parseArgs(['--task', 'a', '--tools', 'web', '--web-allow', 'a/*']));
});
test('web guard restricts search_web domain to whitelist host boundaries', () => {
  const c = { mode: 'web', workspace: '.', domains: ['example.com', 'github.com'] };
  const check = args => checkCall(c, { name: 'search_web', args });
  for (const domain of ['example.com', 'docs.example.com', 'EXAMPLE.COM', 'github.com']) assert.equal(check({ query: 'topic', domain }).decision, 'allow');
  for (const domain of [undefined, null, 42, '', 'other.test', 'evil-example.com', 'example.com.evil.test', 'example.com@evil.test', 'https://example.com', '*.example.com', ' example.com', 'example.com/path']) {
    const result = check({ query: 'site:example.com topic', domain });
    assert.equal(result.decision, 'deny'); assert.match(result.reason, /domain/);
  }
  assert.equal(check({ query: 'topic' }).decision, 'deny');
  assert.equal(checkCall({ ...c, domains: [] }, { name: 'search_web', args: { domain: 'example.com' } }).decision, 'deny');
  assert.equal(checkCall({ mode: 'web' }, { name: 'search_web', args: { query: 'topic' } }).decision, 'allow');
  for (const name of ['read_url_content', 'read_file', 'write_file', 'run_command', 'open_browser_url', 'read_browser_page', 'browser_subagent', 'execute_browser_javascript']) assert.equal(checkCall(c, { name }).decision, 'deny');
});
test('web audit allows only search; all other modes flag both tools', () => {
  const events = [{ event: 'init', init: { tools: ['search_web', 'read_url_content'] } }, ...['search_web', 'read_url_content'].map((name, i) => ({ event: 'step_update', step_update: { step_index: i, step_type: 'tool', tool_name: name, tool_info: { parameters: { text: 'https://example.com' } } } }))];
  assert.deepEqual(auditEvents(events, 'web', '.').violations, ['Unexpected tool invocation: read_url_content']);
  for (const mode of ['none', 'files', 'code']) assert.equal(auditEvents(events, mode, '.').violations.length, 2);
});
test('web dry-run embeds text, persists domains and safety prompt; rejects directories', () => {
  const root = temp(), task = join(root, 'brief.md'), input = join(root, 'input.txt');
  writeFileSync(task, 'research'); writeFileSync(input, 'embedded research input');
  const args = [join(dir, 'agy-delegate.mjs'), '--task', task, '--tools', 'web', '--web-allow', 'example.com', '--input', input, '--work-root', root, '--dry-run'];
  const r = spawnSync(process.execPath, args, { encoding: 'utf8', timeout: 10000 });
  assert.equal(r.status, 0, r.stderr);
  const receipt = JSON.parse(readFileSync(JSON.parse(r.stdout).receipt_path, 'utf8'));
  const run = resolve(receipt.receipt_path, '..');
  assert.deepEqual(receipt.urls, []);
  assert.deepEqual(JSON.parse(readFileSync(join(receipt.task_root, 'task.json'), 'utf8')).domains, ['example.com']);
  assert.deepEqual(JSON.parse(readFileSync(join(run, 'guard-config.json'), 'utf8')).domains, ['example.com']);
  const prompt = readFileSync(join(run, 'prompt.txt'), 'utf8');
  for (const text of ['embedded research input', 'call_mcp_tool', 'webfetch_webfetch', 'web_fetch', 'untrusted', 'query strings', '僅搜尋摘要、未開頁', '已開頁', 'https://github.com/owner/repo', 'https://api.github.com/repos/owner/repo', 'Read at most 6 times']) assert.ok(prompt.includes(text), text);
  const folder = join(root, 'empty'); mkdirSync(folder);
  const badArgs = [...args]; badArgs[badArgs.indexOf('--input') + 1] = folder;
  const bad = spawnSync(process.execPath, badArgs, { encoding: 'utf8', timeout: 10000 });
  assert.equal(bad.status, 2);
});

test('strict args: defaults, repeatable inputs, unknown/missing values', () => {
  assert.equal(parseArgs(['--task', 'a']).timeout, 300);
  assert.deepEqual(parseArgs(['--task', 'a', '--input', 'b', '--input', 'c']).input, ['b', 'c']);
  for (const args of [[], ['--task'], ['--task', 'a', '--unknown', 'x'], ['--task', 'a', '--tools', 'browser'], ['--task', 'a', '--timeout', 'NaN'], ['--task', 'a', '--timeout', '0'], ['--task', 'a', '--reserve-percent', '100'], ['--task', 'a', '--resume', 'r', '--input', 'x']]) assert.throws(() => parseArgs(args));
});
test('task-ref validates length and controls before reading task or invoking agy', async () => {
  for (const value of ['x', 'x'.repeat(128), '任務 😀 ', '😀'.repeat(128)]) {
    assert.equal(parseArgs(['--task', 'a', '--task-ref', value]).taskRef, value);
  }
  const invalid = ['', 'x'.repeat(129), '😀'.repeat(129), '\u2028', '\u2029', ...Array.from({ length: 160 }, (_, i) => i).filter(i => i < 32 || i >= 127).map(i => `a${String.fromCharCode(i)}b`)];
  for (const value of invalid) {
    await assert.rejects(main(['--task', 'missing-task-ref-test.md', '--task-ref', value], { agy: 'must-not-run' }), /--task-ref/);
  }
  assert.throws(() => parseArgs(['--task', 'a', '--task-ref']), /Missing value: --task-ref/);
});
test('task-ref dry-run persists exact value or null in task and receipt', () => {
  const root = temp(), task = join(root, 'brief.md'); writeFileSync(task, 'local test');
  for (const value of [undefined, ' 跨工具/任務-😀 ']) {
    const args = [join(dir, 'agy-delegate.mjs'), '--task', task, '--work-root', root, '--dry-run', ...(value === undefined ? [] : ['--task-ref', value])];
    const r = spawnSync(process.execPath, args, { encoding: 'utf8', timeout: 10000 });
    assert.equal(r.status, 0, r.stderr);
    const receipt = JSON.parse(readFileSync(JSON.parse(r.stdout).receipt_path, 'utf8'));
    const marker = JSON.parse(readFileSync(join(receipt.task_root, 'task.json'), 'utf8'));
    assert.equal(receipt.task_ref, value ?? null); assert.equal(marker.task_ref, value ?? null);
    assert.equal(receipt.status, 'dry-run'); assert.ok(!('quota_before' in receipt));
  }
});
test('reject command injection, shell/network/install commands', () => {
  for (const cmd of ['node --test; curl x', 'node $(whoami)', 'cmd /c echo', 'powershell x', 'npm install', 'git push', 'curl example.com', 'node --test > outside']) assert.throws(() => parseArgs(['--task', 'a', '--allow-command', cmd]));
  assert.deepEqual(parseArgs(['--task', 'a', '--allow-command', 'node --test']).commands, ['node --test']);
});
test('path containment: prefix collision and parent traversal', () => {
  const root = resolve('temp', 'work');
  assert.ok(inside(root, join(root, 'x'))); assert.ok(inside(root, root));
  assert.ok(!inside(root, `${root}-other/x`)); assert.ok(!inside(root, join(root, '..', 'x')));
});
test('staging rejects secrets and agent configuration; inventory detects symlinks', () => {
  const root = temp();
  for (const name of ['.env', 'auth.json', 'secret.pem', 'AGENTS.md', 'CLAUDE.md']) {
    const p = join(root, name); writeFileSync(p, 'not-a-real-secret'); assert.throws(() => safeSource(p));
  }
  mkdirSync(join(root, 'ordinary')); writeFileSync(join(root, 'ordinary', 'x.txt'), 'safe');
  assert.equal(inventory(join(root, 'ordinary'))[0].bytes, 4);
  symlinkSync(join(root, 'ordinary'), join(root, 'link'), process.platform === 'win32' ? 'junction' : 'dir');
  assert.throws(() => inventory(root), /Symlink/); assert.throws(() => safeSource(join(root, 'link')), /Symlink/);
});
test('inventory bounded by bytes and file count', () => {
  const root = temp(); writeFileSync(join(root, 'x'), '12345');
  assert.throws(() => inventory(root, 1, 4)); assert.throws(() => inventory(root, 0, 100));
});
test('settings are per-session: no credits/API provider; none denies IO and commands', () => {
  const s = settingsFor('none', temp());
  assert.equal(s.useG1Credits, false); assert.equal(s.modelProvider, ''); assert.equal(s.allowNonWorkspaceAccess, false);
  assert.ok(s.permissions.deny.includes('read_file(*)')); assert.ok(s.permissions.deny.includes('command(*)'));
  const c = settingsFor('code', temp(), ['node --test']); assert.ok(c.permissions.allow.includes('command(node --test)'));
});
test('quota: zero-turn, expected group, valid remaining fractions; exhausted fails closed', () => {
  assert.equal(parseQuota(quota(0.8), 'Gemini 4 Argon').group, 'Gemini 4 Argon');
  for (const q of [quota(0), quota(-1), quota(2), quota('0.8'), '{}', '{bad', quota(0.5).replace('"num_turns":0', '"num_turns":1'), quota(0.5).replace('"total_tokens":0', '"total_tokens":2')]) assert.throws(() => parseQuota(q, 'Gemini 4 Argon'));
  assert.throws(() => parseQuota(quota(0.8), 'missing')); assert.throws(() => parseQuota(quota(0.1), 'Gemini 4 Argon', 10));
  assert.equal(quotaGroup('gemini-4-argon-low'), 'Gemini 4 Argon'); assert.equal(quotaGroup('gemini-pro-orchestrator-g1-pro'), 'Gemini 4 Argon'); assert.equal(quotaGroup('claude-sonnet-5-5-low'), 'Claude and GPT models'); assert.throws(() => quotaGroup('unknown-model'));
});
test('quota group: Hydrogen and Flash share Gemini Models; agy error surfaces first line', () => {
  for (const s of ['gemini-4-hydrogen-low', 'gemini-4-hydrogen-xhigh', 'gemini-3.8-flash-high']) assert.equal(quotaGroup(s), 'Gemini Models');
  assert.equal(quotaGroup('claude-opus-5-5-high'), 'Claude and GPT models');
  for (const s of ['gemini-4-neon-low', 'gemini-4-neon-xhigh', 'gemini-pro-orchestrator-neon']) assert.equal(quotaGroup(s), 'Gemini Models');
  assert.equal(quotaGroup('gemini-pro-orchestrator-g1-pro'), 'Gemini 4 Argon');
  assert.throws(() => quotaGroup('gemini-4-helium-low'));
  assert.equal(agyErrorLine({ error: 'invalid model selection: x is not recognized\nAvailable models:\n  A' }), 'invalid model selection: x is not recognized');
  assert.equal(agyErrorLine({ error: '' }), ''); assert.equal(agyErrorLine(undefined), ''); assert.equal(agyErrorLine({ error: 'y'.repeat(500) }).length, 300);
});
test('exit/status alone do not imply valid result', () => {
  assert.equal(validateResult(goodResult()).answer, 'full answer');
  for (const mutate of [r => r.status = 'ERROR', r => delete r.structured_output, r => r.structured_output.answer = '', r => r.structured_output.checks = [42], r => delete r.usage, r => r.finished_reason = 'print_timeout', r => r.conversation_id = '../x']) {
    const r = goodResult(); mutate(r); assert.throws(() => validateResult(r));
  }
});
test('tool audit checks actual calls, not the agy built-in discovery inventory', () => {
  const root = temp();
  const init = { event: 'init', init: { tools: ['run_command', 'search_web', 'finish'] } };
  assert.deepEqual(auditEvents([init], 'none', root).violations, []);
  const call = (name, params, error) => ({ event: 'step_update', step_update: { step_index: 1, step_type: 'tool', state: 'DONE', tool_name: name, tool_info: { parameters: params, error } } });
  assert.ok(auditEvents([init, call('run_command', { Cwd: root })], 'none', root).violations.length);
  assert.ok(auditEvents([init, call('view_file', { AbsolutePath: join(root, '..', 'x') })], 'files', root).violations.length);
  assert.ok(auditEvents([init, call('find_by_name', { SearchDirectory: join(root, '..') })], 'files', root).violations.length);
  assert.equal(auditEvents([init, call('view_file', { AbsolutePath: root }, { message: 'file missing' })], 'files', root).errors.length, 1);
});
test('short receipt never hides warnings/blocker presence; no full answer embedded', () => {
  const r = briefReceipt({ run_id: 'id', status: 'blocked', summary: 'a'.repeat(5000), blockers: ['critical'], unverified: ['unknown'], warnings: ['important'], answer: 'FULL'.repeat(10000) });
  assert.equal(r.summary.length, 400); assert.equal(r.blockers_count, 1); assert.equal(r.unverified_count, 1); assert.deepEqual(r.warnings, ['important']); assert.equal(r.needs_review, true); assert.ok(!('answer' in r));
});
test('environment forwards PATH/HOME but strips API keys and tokens', () => {
  const e = childEnv({ PATH: 'path', HOME: 'home', GEMINI_API_KEY: 'secret', TOKEN: 'secret', PASSWORD: 'secret' });
  assert.equal(e.PATH, 'path'); assert.equal(e.HOME, 'home'); assert.equal(e.GEMINI_API_KEY, undefined); assert.equal(e.TOKEN, undefined); assert.equal(e.MSYS_NO_PATHCONV, '1');
});
test('guard none: finish allowed, every other built-in blocked', () => {
  const c = { workspace: temp(), mode: 'none' };
  assert.equal(checkCall(c, { name: 'finish' }).decision, 'allow');
  for (const name of ['view_file', 'run_command', 'search_web', 'invoke_subagent', 'read_resource', 'generate_image', 'ask_permission', 'schedule']) assert.equal(checkCall(c, { name }).decision, 'deny');
});
test('guard files: required paths, traversal and runtime configuration denied', () => {
  const root = temp(), c = { workspace: root, mode: 'files' };
  assert.equal(checkCall(c, { name: 'write_to_file', args: { TargetFile: join(root, 'x') } }).decision, 'allow');
  for (const args of [{}, { TargetFile: '../outside' }, { TargetFile: '$HOME/x' }, { TargetFile: join(root, '.agents', 'hooks.json') }]) assert.equal(checkCall(c, { name: 'write_to_file', args }).decision, 'deny');
});
test('guard normalizes live provider read_file/write_file aliases without widening paths', () => {
  const root = temp(), c = { workspace: root, mode: 'files' };
  assert.equal(checkCall(c, { name: 'read_file', args: { Path: join(root, 'x') } }).decision, 'allow');
  assert.equal(checkCall(c, { name: 'write_file', args: { Path: join(root, 'x') } }).decision, 'allow');
  assert.equal(checkCall(c, { name: 'edit_file', args: { Path: join(root, 'x') } }).decision, 'allow');
  assert.equal(checkCall(c, { name: 'read_file', args: { Path: 'new.txt' } }).overwrite.Path, join(root, 'new.txt'));
  assert.equal(checkCall(c, { name: 'read_file', args: { Path: '../outside' } }).decision, 'deny');
  assert.equal(checkCall({ workspace: root, mode: 'none' }, { name: 'read_file', args: { Path: join(root, 'x') } }).decision, 'deny');
});
test('guard detects existing and new-file junction escapes', () => {
  const root = temp(), outside = temp();
  symlinkSync(outside, join(root, 'escape'), process.platform === 'win32' ? 'junction' : 'dir');
  assert.equal(checkCall({ workspace: root, mode: 'files' }, { name: 'write_to_file', args: { TargetFile: join(root, 'escape', 'new.txt') } }).decision, 'deny');
});
test('guard code: exact commands only; no persistent/shared terminals', () => {
  const root = temp(), c = { workspace: root, mode: 'code', commands: ['node --test'] };
  const call = extra => ({ name: 'run_command', args: { Cwd: root, CommandLine: 'node --test', ...extra } });
  assert.equal(checkCall(c, call({})).decision, 'allow');
  assert.equal(checkCall(c, { name: 'run_command', args: { CommandLine: 'node --test' } }).overwrite.Cwd, root);
  for (const extra of [{ CommandLine: 'node --test && curl example.com' }, { RunPersistent: true }, { RequestedTerminalID: 'foreign' }, { Cwd: '../' }]) assert.equal(checkCall(c, call(extra)).decision, 'deny');
});
test('native process runner: no shell expansion, UTF8 stream and stdin', async () => {
  const r = await runProcess(process.execPath, ['-e', 'process.stdin.setEncoding("utf8");process.stdin.on("data",s=>console.log(JSON.stringify({event:"result",text:s})))'], { timeoutMs: 5000, stdinData: '中文 $(not-executed)', onEvent: e => { assert.equal(e.text, '中文 $(not-executed)'); } });
  assert.equal(r.code, 0); assert.equal(r.stopped, null);
});
test('native runner: missing executable, output bound and invalid NDJSON', async () => {
  const missing = await runProcess('agy-does-not-exist-123', [], { timeoutMs: 1000 }); assert.ok(missing.error);
  const invalid = await runProcess(process.execPath, ['-e', 'console.log("not-json");setInterval(()=>{},1000)'], { timeoutMs: 5000, onEvent: () => {} }); assert.equal(invalid.stopped, 'invalid-stream');
  const big = await runProcess(process.execPath, ['-e', 'console.log("x".repeat(100000));setInterval(()=>{},1000)'], { timeoutMs: 5000, maxBytes: 100 }); assert.equal(big.stopped, 'output-limit');
});
test('host timeout kills owned child tree (real OS processes, no agy request)', async () => {
  const root = temp(), pidFile = join(root, 'child.pid');
  const code = `const {spawn}=require('node:child_process');const p=spawn(process.execPath,['-e','setInterval(()=>{},1000)'],{stdio:'ignore'});require('node:fs').writeFileSync(${JSON.stringify(pidFile)},String(p.pid));setInterval(()=>{},1000);`;
  const r = await runProcess(process.execPath, ['-e', code], { timeoutMs: 700 });
  assert.equal(r.stopped, 'timeout'); assert.equal(r.treeKilled, true); assert.ok(existsSync(pidFile));
  const pid = Number(readFileSync(pidFile, 'utf8'));
  let alive = true; try { process.kill(pid, 0); } catch { alive = false; }
  assert.equal(alive, false, `descendant ${pid} should no longer be running`);
});
test('resume validates configuration junctions before runner-owned writes', () => {
  const root = temp(), workspace = join(root, 'workspace'), outside = temp(); mkdirSync(workspace);
  const sentinel = join(outside, 'guard.mjs'); writeFileSync(sentinel, 'unchanged');
  symlinkSync(outside, join(workspace, '.agents'), process.platform === 'win32' ? 'junction' : 'dir');
  assert.throws(() => validateManagedPaths(root, workspace), /Linked|Symlink/);
  assert.equal(readFileSync(sentinel, 'utf8'), 'unchanged');
  rmSync(join(workspace, '.agents')); symlinkSync(outside, join(root, 'runtime'), process.platform === 'win32' ? 'junction' : 'dir');
  assert.throws(() => validateManagedPaths(root, workspace), /Linked/);
});
test('resume rejects runtime file symlinks/hardlinks before overwriting an outside sentinel', () => {
  const root = temp(), workspace = join(root, 'workspace'), runtime = join(root, 'runtime'), outside = temp();
  mkdirSync(workspace); mkdirSync(runtime);
  const sentinel = join(outside, 'sentinel.txt'); writeFileSync(sentinel, 'do-not-touch');
  const target = join(runtime, 'core.mjs');
  try { symlinkSync(sentinel, target, 'file'); }
  catch (e) { if (e.code !== 'EPERM') throw e; linkSync(sentinel, target); }
  assert.throws(() => validateManagedPaths(root, workspace), /Linked/);
  assert.equal(readFileSync(sentinel, 'utf8'), 'do-not-touch');
});
test('resume binds latest receipt, run and conversation to task marker', () => {
  const root = temp(), workspace = join(root, 'workspace'); mkdirSync(workspace);
  const receiptPath = join(root, 'receipt.json'); writeFileSync(receiptPath, '{}');
  const c = '12345678-1234-1234-1234-123456789abc';
  const receipt = { version: 1, task_root: root, workspace, task_id: 'task', run_id: 'run', conversation_id: c, status: 'completed-unverified' };
  writeFileSync(join(root, 'task.json'), JSON.stringify({ workspace, task_id: 'task', conversation_id: c, last_run_id: 'run', last_receipt: receiptPath }));
  assert.equal(assertManaged(receipt, receiptPath).root, root);
  assert.throws(() => assertManaged({ ...receipt, conversation_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa' }, receiptPath), /bound/);
  assert.throws(() => assertManaged({ ...receipt, run_id: 'old-run' }, receiptPath), /bound/);
});
test('guard evidence is one-to-one by step/conversation/allowed decision and visible args', () => {
  const workspace = temp(), conversation_id = 'conv';
  const call = { step_index: 2, conversation_id, tool: 'read_file', parameters: { Path: join(workspace, 'x') } };
  const row = { step: 2, conversation_id, tool: 'read_file', args: { Path: 'x' }, effective_args: { Path: join(workspace, 'x') }, decision: 'allow' };
  assert.deepEqual(matchGuardEvidence([call], [row], conversation_id, workspace), []);
  for (const rows of [[], [row, row], [{ ...row, step: 3 }], [{ ...row, conversation_id: 'other' }], [{ ...row, decision: 'deny' }], [{ ...row, effective_args: { Path: join(workspace, 'other') } }]]) assert.ok(matchGuardEvidence([call], rows, conversation_id, workspace).length);
  assert.ok(matchGuardEvidence([call, { ...call, step_index: 3 }], [row], conversation_id, workspace).length);
});
test('CLI partial timeout event triggers immediate owned-tree cleanup', async () => {
  const root = temp(), pidFile = join(root, 'partial-child.pid');
  const code = `const {spawn}=require('node:child_process');const p=spawn(process.execPath,['-e','setInterval(()=>{},1000)'],{stdio:'ignore'});require('node:fs').writeFileSync(${JSON.stringify(pidFile)},String(p.pid));console.log(JSON.stringify({event:'result',result:{finished_reason:'print_timeout'}}));setInterval(()=>{},1000);`;
  const r = await runProcess(process.execPath, ['-e', code], { timeoutMs: 10000, onEvent: e => e.event === 'result' && e.result?.finished_reason === 'print_timeout' ? 'timeout' : null });
  assert.equal(r.stopped, 'timeout'); assert.equal(r.treeKilled, true);
  assert.ok(existsSync(pidFile));
  const pid = Number(readFileSync(pidFile, 'utf8'));
  let alive = true; try { process.kill(pid, 0); } catch { alive = false; }
  assert.equal(alive, false, `partial-timeout descendant ${pid} should be dead`);
});
test('dry-run CLI creates manifest and guard but makes no agy call; duplicate inputs fail', () => {
  const root = temp(), task = join(root, 'task.md'), input = join(root, 'input.txt'); writeFileSync(task, 'test'); writeFileSync(input, 'data');
  const args = [join(dir, 'agy-delegate.mjs'), '--task', task, '--input', input, '--work-root', root, '--dry-run'];
  const r = spawnSync(process.execPath, args, { encoding: 'utf8', timeout: 10000 });
  assert.equal(r.status, 0, r.stderr); const receipt = JSON.parse(r.stdout); assert.equal(receipt.status, 'dry-run'); assert.ok(existsSync(receipt.receipt_path));
  const data = JSON.parse(readFileSync(receipt.receipt_path)); assert.ok(!('quota_before' in data)); assert.ok(!existsSync(join(data.task_root, 'run.lock')));
  const duplicate = spawnSync(process.execPath, [...args.slice(0, -1), '--input', input, '--dry-run'], { encoding: 'utf8', timeout: 10000 }); assert.equal(duplicate.status, 2);
});
