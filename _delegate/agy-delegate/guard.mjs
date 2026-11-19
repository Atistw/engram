#!/usr/bin/env node
// Per-task agy PreToolUse hook. This is a tool guard, not an OS sandbox.
import { readFileSync, writeFileSync, appendFileSync, existsSync, realpathSync, lstatSync } from 'node:fs';
import { resolve, dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { inside, toolsFor, canonicalTool, validateDomains, isWebFetch } from './core.mjs';

const PATH_KEY = { view_file: 'AbsolutePath', list_dir: 'DirectoryPath', grep_search: 'SearchPath', find_by_name: 'SearchDirectory', write_to_file: 'TargetFile', replace_file_content: 'TargetFile', multi_replace_file_content: 'TargetFile', run_command: 'Cwd' };
export function checkCall(config, call) {
  const { workspace, mode, commands = [] } = config;
  const rawName = call?.name, name = canonicalTool(rawName), args = call?.args ?? {};
  if (!toolsFor(mode).includes(name)) return { decision: 'deny', reason: `Tool not allowed in ${mode} mode: ${name}` };
  if (name === 'call_mcp_tool') {
    if (mode !== 'web' || !isWebFetch(args)) return { decision: 'deny', reason: 'Only webfetch_webfetch/web_fetch is allowed in web mode' };
    try {
      if (typeof args.Arguments?.url !== 'string') throw new Error('Arguments.url must be an http/https URL');
      const url = new URL(args.Arguments.url);
      if (!['http:', 'https:'].includes(url.protocol)) throw new Error('Arguments.url must be an http/https URL');
      if (config.domains !== undefined) {
        const domains = validateDomains(config.domains).map(d => d.toLowerCase());
        const host = url.hostname.toLowerCase();
        if (!domains.some(d => host === d || host.endsWith(`.${d}`))) throw new Error('URL hostname must equal or be a subdomain of a web allow domain');
      }
    } catch (e) { return { decision: 'deny', reason: e.message }; }
  }
  if (mode === 'web' && ['search_web', 'call_mcp_tool'].includes(name)) {
    const budget = name === 'search_web' ? (config.webSearchBudget ?? 8) : (config.webReadBudget ?? 6);
    const label = name === 'search_web' ? 'search' : 'read';
    // Every hook is a fresh process: only persisted allow rows consume budget.
    const rows = config.logPath && existsSync(config.logPath)
      ? readFileSync(config.logPath, 'utf8').split('\n').filter(line => line.trim()).map(line => JSON.parse(line)) : [];
    const used = rows.filter(row => row.tool === name && row.decision === 'allow').length;
    if (used >= budget) return { decision: 'deny', reason: `web ${label} budget reached (${budget}); stop ${label === 'search' ? 'searching' : 'reading'} and call finish now with what you have, listing unverified items` };
  }
  if (name === 'search_web' && config.domains !== undefined) {
    try {
      const domains = validateDomains(config.domains).map(d => d.toLowerCase());
      if (typeof args.domain !== 'string' || !args.domain) throw new Error('search_web must include a domain parameter from the web allow domains');
      validateDomains([args.domain]);
      const host = args.domain.toLowerCase();
      if (!domains.some(d => host === d || host.endsWith(`.${d}`))) throw new Error('search_web domain must equal or be a subdomain of a web allow domain; supply an allowed domain parameter');
    } catch (e) { return { decision: 'deny', reason: e.message }; }
  }
  let overwrite;
  if (PATH_KEY[name]) {
    const key = ['read_file', 'write_file', 'edit_file'].includes(rawName) ? 'Path' : PATH_KEY[name];
    const raw = name === 'run_command' ? (args[key] ?? workspace) : args[key];
    if (typeof raw !== 'string' || !raw || /[$%~]/.test(raw)) return { decision: 'deny', reason: 'Missing/ambiguous path' };
    const p = resolve(workspace, raw);
    if (!inside(workspace, p)) return { decision: 'deny', reason: 'Path outside workspace' };
    // Resolve existing ancestors too: blocks symlink/junction escapes for new files.
    let ancestor = p;
    while (!existsSync(ancestor)) { const up = dirname(ancestor); if (up === ancestor) break; ancestor = up; }
    if (!inside(realpathSync(workspace), realpathSync(ancestor))) return { decision: 'deny', reason: 'Symlink/junction escapes workspace' };
    if (inside(join(workspace, '.agents'), p)) return { decision: 'deny', reason: 'Runtime configuration is private to the runner' };
    overwrite = { [key]: p };
  }
  if (name === 'run_command') {
    if (args.RunPersistent || args.RequestedTerminalID) return { decision: 'deny', reason: 'Persistent/shared terminals are not allowed' };
    if (typeof args.CommandLine !== 'string' || !commands.includes(args.CommandLine.trim())) return { decision: 'deny', reason: 'Command must match an explicitly allowed full command' };
  }
  return { decision: 'allow', ...(overwrite ? { overwrite } : {}) };
}
export function runGuard(configPath, input) {
  const config = JSON.parse(readFileSync(configPath, 'utf8'));
  let answer;
  if (input.toolCall) answer = checkCall(config, input.toolCall);
  else if (input.invocationNum !== undefined) {
    writeFileSync(config.readyPath, String(process.pid));
    const previous = existsSync(config.logPath) ? readFileSync(config.logPath, 'utf8').trim().split('\n').filter(Boolean).map(l => JSON.parse(l)) : [];
    if (previous.filter(p => p.invocation !== undefined).length >= 30) answer = { terminationBehavior: 'terminate', injectSteps: [{ errorMessage: { userMessage: 'agy-delegate invocation budget reached' } }] };
    else answer = {};
  } else {
    writeFileSync(config.readyPath, String(process.pid)); answer = {};
  }
  appendFileSync(config.logPath, JSON.stringify({ at: new Date().toISOString(), conversation_id: input.conversationId, tool: input.toolCall?.name ?? null, args: input.toolCall?.args ?? null, effective_args: input.toolCall ? { ...input.toolCall.args, ...answer.overwrite } : null, step: input.stepIdx, decision: answer.decision ?? null, reason: answer.reason ?? null, invocation: input.invocationNum }) + '\n');
  return answer;
}
if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  let input = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', s => { input += s; if (input.length > 2 * 1024 * 1024) process.exit(2); });
  process.stdin.on('end', () => {
    try { process.stdout.write(JSON.stringify(runGuard(process.argv[2], JSON.parse(input)))); }
    catch { process.stdout.write(JSON.stringify({ decision: 'deny', reason: 'agy-delegate guard failed closed', terminationBehavior: 'terminate' })); process.exitCode = 2; }
  });
}
