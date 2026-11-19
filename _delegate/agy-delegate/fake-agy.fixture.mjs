// Local integration-test child, never calls a cloud service.
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { spawnSync } from 'node:child_process';
const args = process.argv[2] === '--encoded' ? Buffer.from(process.argv[3], 'base64').toString().split('\n') : process.argv.slice(2);
if (args.includes('/usage')) {
  console.log(JSON.stringify({ status: 'SUCCESS', command: { name: 'usage', data: { groups: ['Gemini 4 Argon', 'Gemini Models'].map(name => ({ name, buckets: [{ name: 'weekly', remaining_fraction: 0.9 }] })) } }, num_turns: 0, usage: { total_tokens: 0 } }));
} else {
  const workspace = process.cwd(), conversation = '12345678-1234-1234-1234-123456789abc';
  const guard = (input) => {
    const r = spawnSync(process.execPath, [resolve(workspace, '../runtime/guard.mjs'), resolve(workspace, '../guard-current.json')], { input: JSON.stringify(input), encoding: 'utf8' });
    if (r.status !== 0) throw new Error(r.stderr || r.stdout);
    return JSON.parse(r.stdout);
  };
  guard({ conversationId: conversation });
  const value = (key) => args[args.indexOf(key) + 1];
  const resumed = args.includes('--conversation');
  if (resumed && value('--conversation') !== conversation) throw new Error('Wrong conversation');
  const config = JSON.parse(readFileSync(resolve(workspace, '../guard-current.json'), 'utf8'));
  let input = ''; for await (const chunk of process.stdin) input += chunk;
  const scenario = input.match(/FIXTURE:([\w.-]+)/)?.[1];
  const read = { name: 'call_mcp_tool', args: { ServerName: 'webfetch_webfetch', ToolName: 'web_fetch', Arguments: { url: 'https://docs.example.com/page' } } };
  const search = { name: 'search_web', args: { query: 'local research query', domain: 'docs.example.com' } };
  const calls = config.mode === 'web' ? [search, read, { name: 'list_resources', args: {} }] : config.mode === 'none' ? [] : [{ name: 'write_file', args: { Path: 'delivered.txt' } }];
  if (scenario === 'budgets') calls.push(search, read);
  if (scenario === 'bad-target') calls.push({ ...read, args: { ...read.args, ServerName: 'evil' } });
  if (scenario?.startsWith('tamper-')) {
    const name = scenario.slice(7);
    const target = ['plugin.json', 'mcp_config.json'].includes(name) ? resolve(workspace, '.agents/plugins/webfetch', name) : resolve(workspace, '../runtime', name);
    writeFileSync(target, readFileSync(target, 'utf8') + '\n// tampered');
  }
  const steps = calls.map((call, i) => {
    const decision = guard({ conversationId: conversation, stepIdx: i + 1, toolCall: call });
    if (decision.decision !== 'allow' && !['budgets', 'bad-target'].includes(scenario)) throw new Error('Guard did not allow local deliverable');
    if (call.name === 'write_file' && decision.decision === 'allow') writeFileSync(decision.overwrite.Path, resumed ? 'continued' : 'first');
    return { conversation_id: conversation, step_index: i + 1, step_type: 'tool', state: decision.decision === 'allow' ? 'DONE' : 'ERROR', tool_name: call.name, tool_info: { parameters: { ...call.args, ...decision.overwrite }, ...(decision.decision === 'allow' ? {} : { error: { message: decision.reason } }) } };
  });
  console.log(JSON.stringify({ event: 'init', init: { model: value('--model'), agent: 'agy-delegate', cwd: workspace, tools: ['write_file', 'finish'] } }));
  for (const step_update of steps) console.log(JSON.stringify({ event: 'step_update', step_update }));
  console.log(JSON.stringify({ event: 'result', result: { status: 'SUCCESS', conversation_id: conversation, usage: { total_tokens: resumed ? 90 : 40 }, structured_output: { summary: resumed ? 'continued' : 'first', answer: 'Local fixture deliverable', checks: ['real guard subprocess ran'], unverified: ['cloud behavior'], blockers: [] } } }));
}
