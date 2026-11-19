// Pi extension：code 模式的執行前攔截。由 gpt-delegate.mjs 用 --no-extensions -e <本檔> 載入。
// 環境變數：GPT_CODE_ROOT=工作區（必填）、GPT_CODE_LOG=被攔截記錄檔、GPT_CODE_MAX_CALLS=工具呼叫上限（預設 120）
import { appendFileSync } from 'node:fs'
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent'
import { checkToolCall } from './code-guard-core.mjs'

export default function (pi: ExtensionAPI) {
  const root = process.env.GPT_CODE_ROOT || ''
  const log = process.env.GPT_CODE_LOG || ''
  const cap = Number(process.env.GPT_CODE_MAX_CALLS) || 120
  let calls = 0
  const deny = (toolName: string, input: unknown, reason: string) => {
    if (log) {
      try { appendFileSync(log, JSON.stringify({ tool: toolName, reason, input: JSON.stringify(input).slice(0, 400) }) + '\n') } catch {}
    }
    return { block: true, reason: `code 模式攔截：${reason}。只能在工作區 ${root} 內用相對路徑操作，不能連網、裝套件、動工作區外的東西。` }
  }
  pi.on('tool_call', async (event: any) => {
    if (!root) return deny(event.toolName, event.input, '沒有設定工作區')
    if (++calls > cap) return deny(event.toolName, event.input, `工具呼叫超過 ${cap} 次`)
    const bad = checkToolCall(event.toolName, event.input, root)
    if (bad) return deny(event.toolName, event.input, bad)
    // 單一指令最長 300 秒
    if (event.toolName === 'bash' && event.input) {
      const t = Number(event.input.timeout)
      event.input.timeout = Number.isFinite(t) && t > 0 ? Math.min(t, 300) : 300
    }
    return undefined
  })
}
