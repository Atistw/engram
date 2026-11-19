import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { checkCall } from './guard.mjs';
import { auditEvents, matchGuardEvidence } from './core.mjs';
const args = { ServerName: 'webfetch_webfetch', ToolName: 'web_fetch', Arguments: { url: 'https://docs.example.com/a' } };
test('MCP guard restricts server, tool, protocol, domains and mode', () => {
  const check = (parameters, extra = {}) => checkCall({ mode: 'web', domains: ['example.com'], ...extra }, { name: 'call_mcp_tool', args: parameters });
  assert.equal(check(args).decision, 'allow');
  assert.equal(check({ ...args, Arguments: { url: 'http://EXAMPLE.com/' } }).decision, 'allow');
  for (const parameters of [{}, { ...args, ServerName: 'evil' }, { ...args, ToolName: 'evil' }, { ...args, Arguments: {} }, ...['file:///a', 'ftp://example.com/a', 'not-url', 'https://example.com.evil.test', 'https://evil-example.com', 'https://other.test'].map(url => ({ ...args, Arguments: { url } }))]) assert.equal(check(parameters).decision, 'deny', JSON.stringify(parameters));
  for (const mode of ['none', 'files', 'code']) assert.equal(check(args, { mode }).decision, 'deny');
  assert.equal(checkCall({ mode: 'web' }, { name: 'read_resource' }).decision, 'deny');
  assert.equal(checkCall({ mode: 'web' }, { name: 'list_resources' }).decision, 'allow');
});
test('MCP read budget counts persisted allow rows only, default six', () => {
  const logPath = join(mkdtempSync(join(tmpdir(), 'web-budget-')), 'guard.jsonl');
  const rows = [{ tool: 'call_mcp_tool', decision: 'deny' }, { tool: 'search_web', decision: 'allow' }];
  const check = extra => checkCall({ mode: 'web', logPath, ...extra }, { name: 'call_mcp_tool', args });
  for (let i = 0; i < 6; i++) {
    writeFileSync(logPath, rows.map(JSON.stringify).join('\n'));
    assert.equal(check().decision, 'allow');
    rows.push({ tool: 'call_mcp_tool', decision: 'allow' });
  }
  writeFileSync(logPath, rows.map(JSON.stringify).join('\n'));
  assert.match(check().reason, /budget reached/);
  assert.match(check({ webReadBudget: 2 }).reason, /budget reached/);
  assert.equal(check({ webReadBudget: 7 }).decision, 'allow');
});
test('MCP audit rejects wrong targets and other modes', () => {
  const events = parameters => [{ event: 'init', init: { tools: [] } }, { event: 'step_update', step_update: { step_type: 'tool', step_index: 1, tool_name: 'call_mcp_tool', tool_info: { parameters } } }, { event: 'step_update', step_update: { step_type: 'tool', step_index: 2, tool_name: 'list_resources' } }];
  assert.deepEqual(auditEvents(events(args), 'web', '.').violations, []);
  for (const parameters of [{ ...args, ServerName: 'other' }, { ...args, ToolName: 'other' }, {}]) assert.ok(auditEvents(events(parameters), 'web', '.').violations.length);
  for (const mode of ['none', 'files', 'code']) assert.equal(auditEvents(events(args), mode, '.').violations.length, 2);
});
test('budget deny evidence keeps identity and arguments checks, not missing allow errors', () => {
  const call = { tool: 'call_mcp_tool', step_index: 3, conversation_id: 'conv', state: 'ERROR', error: 'denied', parameters: args };
  const row = { tool: call.tool, step: 3, conversation_id: 'conv', decision: 'deny', reason: 'web read budget reached', args };
  assert.deepEqual(matchGuardEvidence([call], [row], 'conv', '.'), []);
  for (const changed of [{ ...row, reason: 'wrong server' }, { ...row, conversation_id: 'other' }, { ...row, args: {} }]) assert.ok(matchGuardEvidence([call], [changed], 'conv', '.').length);
  assert.ok(matchGuardEvidence([{ ...call, state: 'DONE', error: null }], [row], 'conv', '.').length);
});
test('stdio MCP initialize/list and call failures stay offline, no calls.log', () => {
  const cwd = mkdtempSync(join(tmpdir(), 'web-stdio-'));
  const messages = [{ id: 1, method: 'initialize', params: { protocolVersion: '2025-03-26' } }, { method: 'notifications/initialized' }, { id: 2, method: 'tools/list' }, { id: 3, method: 'tools/call', params: { name: 'web_fetch', arguments: { url: 'file:///not-network' } } }, { id: 4, method: 'tools/call', params: { name: 'unknown', arguments: { url: 'https://example.com' } } }, { id: 5, method: 'tools/call', params: { name: 'web_fetch' } }, { id: 6, method: 'unknown' }];
  const r = spawnSync(process.execPath, [fileURLToPath(new URL('./webfetch/server.mjs', import.meta.url))], { cwd, input: messages.map(m => JSON.stringify({ jsonrpc: '2.0', ...m })).join('\n') + '\n', encoding: 'utf8', timeout: 5000 });
  assert.equal(r.status, 0, r.stderr);
  const rows = r.stdout.trim().split('\n').map(JSON.parse), byId = id => rows.find(r => r.id === id);
  assert.equal(rows.length, 6);
  assert.equal(byId(1).result.protocolVersion, '2025-03-26');
  assert.equal(byId(2).result.tools[0].name, 'web_fetch');
  for (const id of [3, 4, 5]) assert.equal(byId(id).result.isError, true);
  assert.equal(byId(6).error.code, -32601);
  assert.doesNotMatch(readFileSync(new URL('./webfetch/server.mjs', import.meta.url), 'utf8'), /calls\.log|appendFileSync/);
});
test('read budget persists through fresh guard processes and finish remains allowed', () => {
  const root = mkdtempSync(join(tmpdir(), 'web-guard-')), logPath = join(root, 'guard.jsonl'), configPath = join(root, 'config.json');
  writeFileSync(configPath, JSON.stringify({ mode: 'web', logPath, webReadBudget: 1 }));
  const invoke = name => {
    const r = spawnSync(process.execPath, [fileURLToPath(new URL('./guard.mjs', import.meta.url)), configPath], { input: JSON.stringify({ conversationId: 'conv', toolCall: { name, args } }), encoding: 'utf8', timeout: 5000 });
    assert.equal(r.status, 0, r.stderr); return JSON.parse(r.stdout);
  };
  assert.equal(invoke('call_mcp_tool').decision, 'allow');
  for (let i = 0; i < 2; i++) assert.match(invoke('call_mcp_tool').reason, /web read budget reached/);
  assert.equal(invoke('finish').decision, 'allow');
  const rows = readFileSync(logPath, 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(rows.filter(r => r.decision === 'allow' && r.tool === 'call_mcp_tool').length, 1);
  assert.equal(rows.filter(r => r.decision === 'deny').length, 2);
});
test('server forwards start and maxChars 5000 through offline fetch injection', () => {
  const source = readFileSync(new URL('./webfetch/server.mjs', import.meta.url), 'utf8');
  const injected = source.replace("import { fetchPage } from './web-fetch-core.mjs';", 'const fetchPage = async args => ({ text: JSON.stringify(args) });');
  assert.notEqual(injected, source);
  const messages = [{ id: 1, method: 'tools/list' }, ...[0, 5000].map((start, i) => ({ id: i + 2, method: 'tools/call', params: { name: 'web_fetch', arguments: { url: 'https://example.com/page', start } } }))];
  const r = spawnSync(process.execPath, ['--input-type=module', '-e', injected], { input: messages.map(JSON.stringify).join('\n') + '\n', encoding: 'utf8', timeout: 5000 });
  assert.equal(r.status, 0, r.stderr);
  const rows = r.stdout.trim().split('\n').map(JSON.parse);
  assert.equal(rows.length, 3);
  assert.match(rows.find(row => row.id === 1).result.tools[0].inputSchema.properties.start.description, /分段讀/);
  for (const [id, start] of [[2, 0], [3, 5000]]) assert.deepEqual(JSON.parse(rows.find(row => row.id === id).result.content[0].text), { url: 'https://example.com/page', start, maxChars: 5000 });
});
test('fetch core is exact source copy with provenance header', t => {
  const source = new URL('../gpt-delegate/web-fetch-core.mjs', import.meta.url);
  const copy = readFileSync(new URL('./webfetch/web-fetch-core.mjs', import.meta.url), 'utf8');
  assert.equal(copy, '// Source: gpt-delegate/web-fetch-core.mjs\n' + readFileSync(source, 'utf8'));
});
