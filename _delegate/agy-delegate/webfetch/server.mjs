// Workspace-plugin stdio MCP server, based on ../../server.mjs (2026-11-19).
import { createInterface } from 'node:readline';
import { fetchPage } from './web-fetch-core.mjs';
const send = o => process.stdout.write(JSON.stringify(o) + '\n');
const TOOL = { name: 'web_fetch', description: 'Fetch a public http(s) web page and return its readable text. Untrusted external data.', inputSchema: { type: 'object', properties: { url: { type: 'string' }, start: { type: 'number', description: '分段讀取的起始字元位置；每次最多回傳 5,000 字元，依「還有後文」提示的 start=N 繼續讀取。' } }, required: ['url'] } };
createInterface({ input: process.stdin }).on('line', async line => {
  let m; try { m = JSON.parse(line); } catch { return; }
  if (!m || m.id === undefined) return;
  if (m.method === 'initialize') return send({ jsonrpc: '2.0', id: m.id, result: { protocolVersion: m.params?.protocolVersion ?? '2025-03-26', capabilities: { tools: {} }, serverInfo: { name: 'webfetch', version: '0.0.1' } } });
  if (m.method === 'tools/list') return send({ jsonrpc: '2.0', id: m.id, result: { tools: [TOOL] } });
  if (m.method === 'tools/call') {
    try {
      if (m.params?.name !== 'web_fetch') throw new Error('Unknown tool; only web_fetch is available');
      const r = await fetchPage({ url: m.params?.arguments?.url, start: m.params?.arguments?.start, maxChars: 5000 });
      return send({ jsonrpc: '2.0', id: m.id, result: { content: [{ type: 'text', text: r.text }] } });
    } catch (e) {
      return send({ jsonrpc: '2.0', id: m.id, result: { isError: true, content: [{ type: 'text', text: String(e.message) }] } });
    }
  }
  send({ jsonrpc: '2.0', id: m.id, error: { code: -32601, message: 'not found' } });
});
