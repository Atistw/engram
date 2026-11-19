// Official agy subprocess adapter. No credential access or third-party model endpoint.
import { spawn, execFile } from 'node:child_process';
import { appendFileSync, mkdirSync, readdirSync, lstatSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { resolve, relative, isAbsolute, join, basename } from 'node:path';

export const SCHEMA = {
  type: 'object', additionalProperties: false,
  properties: {
    summary: { type: 'string' }, answer: { type: 'string' },
    checks: { type: 'array', items: { type: 'string' } },
    unverified: { type: 'array', items: { type: 'string' } },
    blockers: { type: 'array', items: { type: 'string' } },
  }, required: ['summary', 'answer', 'checks', 'unverified', 'blockers'],
};
export const FILE_TOOLS = ['view_file', 'list_dir', 'grep_search', 'find_by_name', 'write_to_file', 'replace_file_content', 'multi_replace_file_content'];
// Provider-facing tool names observed in native agy streams differ from agent YAML.
export const canonicalTool = name => ({ read_file: 'view_file', write_file: 'write_to_file', edit_file: 'replace_file_content' }[name] ?? name);
export const toolsFor = mode => mode === 'web' ? ['finish', 'search_web', 'call_mcp_tool', 'list_resources'] : ['finish', ...(mode === 'none' ? [] : FILE_TOOLS), ...(mode === 'code' ? ['run_command', 'command_status'] : [])];
export function validateDomains(domains) {
  if (!Array.isArray(domains) || domains.some(d => typeof d !== 'string' || /[/*\s()]/.test(d) || d.length > 253 || !d.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label)))) throw new Error('Invalid web allow domain');
  return domains;
}
export const sha256 = data => createHash('sha256').update(data).digest('hex');
export const normalized = p => resolve(p).replaceAll('\\', '/');
export function inside(root, path) {
  const r = relative(resolve(root), resolve(path));
  return r === '' || (!isAbsolute(r) && r !== '..' && !r.startsWith(`..${process.platform === 'win32' ? '\\' : '/'}`));
}
export function safeSource(path) {
  const p = realpathSync(path);
  if (/(^|[\\/])\.(?:claude|pi|gemini|ssh|aws|agents)([\\/]|$)/i.test(p) ||
      /^(?:\.env(?:\..*)?|auth\.json|credentials(?:\..*)?|.*\.(?:pem|key)|AGENTS\.md|CLAUDE\.md|GEMINI\.md)$/i.test(basename(p))) {
    throw new Error(`Sensitive/configuration input refused: ${p}`);
  }
  if (lstatSync(path).isSymbolicLink()) throw new Error(`Symlink input refused: ${path}`);
  return p;
}
export function validateManagedPaths(root, workspace) {
  // Validate BEFORE runner-owned writes, including paths outside workspace.
  for (const target of [root, workspace, join(workspace, '.agents'), join(workspace, '.agents', 'agents'), join(root, 'runtime'), join(root, 'runtime', 'core.mjs'), join(root, 'runtime', 'guard.mjs'), join(root, 'runtime', 'server.mjs'), join(root, 'runtime', 'web-fetch-core.mjs'), join(workspace, '.agents', 'plugins'), join(workspace, '.agents', 'plugins', 'webfetch'), join(workspace, '.agents', 'plugins', 'webfetch', 'plugin.json'), join(workspace, '.agents', 'plugins', 'webfetch', 'mcp_config.json'), join(root, 'runs'), join(root, 'guard-current.json'), join(root, 'task.json'), join(root, 'run.lock')]) {
    try {
      const st = lstatSync(target);
      if (st.isSymbolicLink() || (st.isFile() && st.nlink > 1)) throw new Error(`Linked managed path refused: ${target}`);
    }
    catch (e) { if (e.code !== 'ENOENT') throw e; }
  }
  inventory(workspace); // Includes .agents and configuration-file symlinks.
}
export function inventory(root, maxFiles = 1000, maxBytes = 20 * 1024 * 1024) {
  const files = []; let size = 0;
  function visit(dir) {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      if (['.git', 'node_modules', '__pycache__', '.venv', '.pytest_cache'].includes(e.name)) continue;
      const p = join(dir, e.name), st = lstatSync(p);
      if (st.isSymbolicLink()) throw new Error(`Symlink in workspace/input: ${p}`);
      if (st.isDirectory()) visit(p);
      else if (st.isFile()) {
        size += st.size;
        if (files.length >= maxFiles || size > maxBytes) throw new Error('File inventory exceeds limits');
        files.push({ path: relative(root, p).replaceAll('\\', '/'), bytes: st.size, sha256: sha256(readFileSync(p)) });
      } else throw new Error(`Special file refused: ${p}`);
    }
  }
  visit(root); return files.sort((a, b) => a.path.localeCompare(b.path));
}
export function settingsFor(mode, workspace, commands = [], domains) {
  if (domains !== undefined) validateDomains(domains);
  const deny = [...(mode === 'web' ? [] : ['mcp(*)', 'read_url(*)']), 'execute_url(*)', 'download_url(*)'];
  if (mode === 'none' || mode === 'web') deny.push('read_file(*)', 'write_file(*)');
  if (mode !== 'code') deny.push('command(*)', 'unsandboxed(*)');
  return {
    modelProvider: '', useG1Credits: false, toolPermission: 'request-review',
    allowNonWorkspaceAccess: false, enableTerminalSandbox: mode === 'code',
    permissions: {
      allow: mode === 'web' ? [...(domains === undefined ? ['read_url(*)'] : domains.map(d => `read_url(${d})`)), 'mcp(webfetch_webfetch/web_fetch)'] : mode === 'none' ? [] : [`read_file(${normalized(workspace)})`, `write_file(${normalized(workspace)})`, ...commands.map(c => `command(${c})`)],
      ask: [], deny: [...deny, `write_file(${normalized(join(workspace, '.agents'))})`],
    },
  };
}
export function parseQuota(raw, groupName, reservePercent = 0) {
  const j = JSON.parse(raw);
  if (j.status !== 'SUCCESS' || j.command?.name !== 'usage' || j.num_turns !== 0 || j.usage?.total_tokens !== 0) throw new Error('Quota query was not a zero-turn /usage command');
  const groups = j.command?.data?.groups;
  if (!Array.isArray(groups)) throw new Error('Missing quota groups');
  const g = groups.find(g => g.name === groupName);
  if (!g || !Array.isArray(g.buckets) || !g.buckets.length) throw new Error(`Quota group unavailable: ${groupName}`);
  for (const b of g.buckets) {
    if (!Number.isFinite(b.remaining_fraction) || b.remaining_fraction < 0 || b.remaining_fraction > 1) throw new Error('Invalid quota remaining_fraction');
    if (b.remaining_fraction <= reservePercent / 100) throw new Error(`Quota unavailable/reserved: ${g.name} / ${b.name}`);
  }
  return { group: g.name, buckets: g.buckets };
}
export function quotaGroup(model) {
  // 2026-11-19：/usage 的 Gemini Models 群組說明明列 Gemini 4 Neon 與 Orchestrator (Neon)，要排在 Argon 規則之前。
  if (/^(gemini-4-neon-|gemini-pro-orchestrator-neon$)/.test(model)) return 'Gemini Models';
  // Orchestrator (Argon) 的群組是依名稱歸入 Argon，/usage 沒有它的專屬群組，未獲官方證實（11-17 量到扣 Argon）。
  if (/^(gemini-4-argon-|gemini-pro-orchestrator-)/.test(model)) return 'Gemini 4 Argon';
  if (/^(claude-|gpt-oss-)/.test(model)) return 'Claude and GPT models';
  // 2026-11-17：/usage 群組說明寫 Gemini Models 含 Gemini 4 Hydrogen 與 Gemini 3.8 Flash
  if (/^gemini-(3\.8-flash|4-hydrogen)-/.test(model)) return 'Gemini Models';
  throw new Error(`Unknown model-to-quota mapping: ${model}; provide --quota-group explicitly`);
}
// agy 回傳 error 的第一行（例如帳號沒有該模型），放進 receipt 讓呼叫端不必翻 stderr
export function agyErrorLine(envelope) {
  return String(envelope?.error ?? '').split('\n')[0].trim().slice(0, 300);
}
export function validateResult(r) {
  if (r?.finished_reason === 'print_timeout') throw new Error('Partial print-timeout response');
  if (!r || r.status !== 'SUCCESS') throw new Error(`agy status: ${r?.status ?? 'missing'} ${r?.error ?? ''}`);
  if (typeof r.conversation_id !== 'string' || !/^[0-9a-f-]{36}$/i.test(r.conversation_id)) throw new Error('Invalid conversation_id');
  const s = r.structured_output;
  if (!s || typeof s.summary !== 'string' || typeof s.answer !== 'string' || !s.answer.trim()) throw new Error('Missing structured answer');
  for (const k of ['checks', 'unverified', 'blockers']) if (!Array.isArray(s[k]) || !s[k].every(x => typeof x === 'string')) throw new Error(`Invalid structured field: ${k}`);
  if (!r.usage || !Number.isFinite(r.usage.total_tokens)) throw new Error('Missing usage');
  return s;
}
export function auditEvents(events, mode, workspace) {
  const allowed = new Set(toolsFor(mode)), violations = [], calls = new Map();
  const init = events.find(e => e.event === 'init')?.init;
  if (!init || !Array.isArray(init.tools)) violations.push('Missing init/tool capability evidence');
  // agy init lists all built-ins even for a custom agent; capability restriction is
  // enforced by the per-task PreToolUse hook, not this discovery list.
  for (const e of events) {
    const s = e.step_update;
    if (e.event !== 'step_update' || s?.step_type !== 'tool') continue;
    const info = s.tool_info ?? {}, name = s.tool_name ?? info.name;
    calls.set(s.step_index, { step_index: s.step_index, conversation_id: s.conversation_id, tool: name, state: s.state, parameters: info.parameters ?? {}, error: info.error ?? null });
    if (!allowed.has(canonicalTool(name))) violations.push(`Unexpected tool invocation: ${name}`);
    if (mode === 'web' && name === 'call_mcp_tool' && !isWebFetch(info.parameters)) violations.push('Unexpected MCP target: call_mcp_tool');
    for (const [key, value] of Object.entries(info.parameters ?? {})) {
      if (typeof value !== 'string' || !/^(?:AbsolutePath|TargetFile|SearchPath|SearchDirectory|DirectoryPath|Directory|Cwd|FilePath|Path)$/i.test(key)) continue;
      const p = resolve(workspace, value);
      if (!inside(workspace, p)) violations.push(`Outside workspace: ${name}.${key}=${value}`);
      if (inside(join(workspace, '.agents'), p) && /write|replace/.test(name)) violations.push('Agent configuration modification attempted');
    }
  }
  return { calls: [...calls.values()], errors: [...calls.values()].filter(c => c.error), violations: [...new Set(violations)] };
}
export const isWebFetch = args => args?.ServerName === 'webfetch_webfetch' && args?.ToolName === 'web_fetch';
export const isBudgetDeny = row => row.decision === 'deny' && typeof row.reason === 'string' && row.reason.includes('budget reached');
export function matchGuardEvidence(calls, rows, conversationId, workspace) {
  const errors = [];
  for (const c of calls) {
    const matches = rows.filter(g => g.tool === c.tool && g.step === c.step_index && g.conversation_id === conversationId && (g.decision === 'allow' || ((c.error || /error|fail/i.test(c.state ?? '')) && isBudgetDeny(g))));
    if (matches.length !== 1 || c.conversation_id !== conversationId) { errors.push(`Missing/ambiguous guard identity: ${c.tool} step=${c.step_index}`); continue; }
    const args = matches[0].effective_args ?? matches[0].args ?? {};
    for (const [k, v] of Object.entries(c.parameters)) {
      const pathKey = /^(AbsolutePath|TargetFile|SearchPath|SearchDirectory|DirectoryPath|Directory|Cwd|FilePath|Path)$/i.test(k);
      const norm = x => pathKey && typeof x === 'string' ? normalized(resolve(workspace, x)).toLowerCase() : JSON.stringify(x);
      if (norm(v) !== norm(args[k])) errors.push(`Guard argument mismatch: ${c.tool} step=${c.step_index} key=${k}`);
    }
  }
  return errors;
}
export function briefReceipt(receipt, limit = 1500) {
  // Safety fields/paths are never truncated. Narrative stays in answer.md and receipt.json.
  return {
    run_id: receipt.run_id, status: receipt.status, exit_code: receipt.exit_code,
    model: receipt.model, conversation_id: receipt.conversation_id ?? null,
    receipt_path: receipt.receipt_path, answer_path: receipt.answer_path, workspace: receipt.workspace,
    summary: receipt.summary?.slice(0, Math.min(limit, 400)) ?? '',
    checks_count: receipt.checks?.length ?? 0, blockers_count: receipt.blockers?.length ?? 0,
    unverified_count: receipt.unverified?.length ?? 0,
    warnings: receipt.warnings ?? [],
    needs_review: true, // Process success is NOT independent verification or permission to merge.
  };
}
export function childEnv(env = process.env) {
  return {
    ...Object.fromEntries(Object.entries(env).filter(([k]) => !/(?:KEY|TOKEN|SECRET|PASSW|CREDENTIAL)/i.test(k))),
    MSYS_NO_PATHCONV: '1', MSYS2_ARG_CONV_EXCL: '*', PYTHONUTF8: '1',
  };
}
export function killTree(pid) {
  return new Promise(resolveKill => {
    if (!pid) return resolveKill(false);
    if (process.platform === 'win32') {
      execFile('taskkill.exe', ['/PID', String(pid), '/T', '/F'], { windowsHide: true, timeout: 8000, env: childEnv() }, err => resolveKill(!err));
    } else {
      try { process.kill(-pid, 'SIGKILL'); resolveKill(true); } catch { resolveKill(false); }
    }
  });
}
export function runProcess(command, args, { cwd, timeoutMs, stdoutPath, stderrPath, onEvent, stdinData, env = childEnv(), maxBytes = 8 * 1024 * 1024 } = {}) {
  return new Promise(resolveRun => {
    let stdout = '', stderr = '', pending = '', bytes = 0, stopped = null, finished = false, stopPromise;
    if (stdoutPath) writeFileSync(stdoutPath, '');
    if (stderrPath) writeFileSync(stderrPath, '');
    const p = spawn(command, args, { cwd, env, shell: false, windowsHide: true, detached: process.platform !== 'win32', stdio: [stdinData === undefined ? 'ignore' : 'pipe', 'pipe', 'pipe'] });
    if (stdinData !== undefined) { p.stdin.on('error', () => {}); p.stdin.end(stdinData); }
    const stop = reason => {
      if (!stopped) { stopped = reason; stopPromise = killTree(p.pid); }
    };
    const signal = () => stop('interrupted');
    process.once('SIGINT', signal); process.once('SIGTERM', signal);
    const timer = setTimeout(() => stop('timeout'), timeoutMs ?? 18000);
    const finish = async (code, error) => {
      if (finished) return; finished = true; clearTimeout(timer);
      process.off('SIGINT', signal); process.off('SIGTERM', signal);
      const treeKilled = stopPromise ? await stopPromise : null;
      resolveRun({ code, error: error?.message ?? null, stdout, stderr, stopped, treeKilled, pid: p.pid });
    };
    const acceptLine = line => {
      if (!onEvent || !line.trim()) return;
      try { const stopReason = onEvent(JSON.parse(line)); if (stopReason) stop(stopReason); }
      catch { stop('invalid-stream'); }
    };
    p.stdout.setEncoding('utf8'); p.stderr.setEncoding('utf8');
    p.stdout.on('data', data => {
      bytes += Buffer.byteLength(data);
      if (bytes > maxBytes) return stop('output-limit');
      stdout += data; if (stdoutPath) appendFileSync(stdoutPath, data);
      if (onEvent) { pending += data; let pos; while ((pos = pending.indexOf('\n')) !== -1) { acceptLine(pending.slice(0, pos)); pending = pending.slice(pos + 1); } }
    });
    p.stderr.on('data', data => {
      bytes += Buffer.byteLength(data);
      if (bytes > maxBytes) return stop('output-limit');
      stderr += data; if (stderrPath) appendFileSync(stderrPath, data);
    });
    p.on('error', err => finish(null, err));
    p.on('close', code => { if (onEvent && pending.trim()) acceptLine(pending); finish(code); });
  });
}
export function writeJson(path, data) { mkdirSync(resolve(path, '..'), { recursive: true }); writeFileSync(path, JSON.stringify(data, null, 2) + '\n'); }
