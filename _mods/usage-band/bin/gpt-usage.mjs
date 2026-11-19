// 查 ChatGPT（Codex 訂閱）用量。本腳本只讀 Pi 已存的 access token，不自己刷新、不寫回、不印出 token。
// token 過期（約 10 天一次）時，Pi 只有在實際跑一次請求才會刷新；所以這裡在背景叫 Pi 跑一次極小的請求，
// 由 Pi 自己刷新並寫回，下一輪輪詢就恢復。同一台機器 30 分鐘內最多叫一次。
import { spawn } from 'node:child_process'
import { existsSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'

const out = o => process.stdout.write(JSON.stringify(o))
const REFRESH_COOLDOWN_MS = 30 * 60 * 1000
const EXPIRY_MARGIN_MS = 2 * 60 * 1000

function findPi() {
  if (process.env.GPT_PI_CLI) return process.env.GPT_PI_CLI
  try {
    const root = join(homedir(), 'AppData/Local/npm-cache/_npx')
    return readdirSync(root)
      .map(d => join(root, d, 'node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js'))
      .find(existsSync)
  } catch {
    return undefined
  }
}

// 背景叫 Pi 跑一次極小請求讓它刷新 token；回傳是否真的叫了
function kickRefresh() {
  const lock = join(tmpdir(), 'gpt-usage-refresh.lock')
  try {
    if (Date.now() - statSync(lock).mtimeMs < REFRESH_COOLDOWN_MS) return false
  } catch {}
  const cli = findPi()
  if (!cli) return false
  try {
    writeFileSync(lock, String(Date.now()))
    const p = spawn(
      process.execPath,
      [cli, '-p', '--no-session', '--no-tools', '--model', 'openai-codex/gpt-6-luna:low', '只回答：OK'],
      { detached: true, stdio: 'ignore', cwd: tmpdir() },
    )
    p.on('error', () => {})
    p.unref()
    return true
  } catch {
    return false
  }
}

try {
  const auth = JSON.parse(readFileSync(`${homedir()}/.pi/agent/auth.json`, 'utf8'))['openai-codex']
  if (!auth?.access) throw new Error('no-login')
  const expired = (auth.expires && auth.expires - EXPIRY_MARGIN_MS < Date.now()) || process.env.GPT_USAGE_FORCE_REFRESH === '1'
  if (expired) {
    out({ ok: false, error: 'token-expired', refreshing: kickRefresh() })
    process.exit(0)
  }
  const res = await fetch('https://chatgpt.com/backend-api/wham/usage', {
    headers: {
      Authorization: `Bearer ${auth.access}`,
      ...(auth.accountId ? { 'ChatGPT-Account-Id': auth.accountId } : {}),
    },
    signal: AbortSignal.timeout(15000),
  })
  if (!res.ok) throw new Error(`http-${res.status}`)
  const j = await res.json()
  const rl = j.rate_limit ?? {}
  const win = w =>
    w ? { pct: w.used_percent, secs: w.limit_window_seconds, resetAfter: w.reset_after_seconds, resetAt: w.reset_at } : null
  out({ ok: true, plan: j.plan_type, primary: win(rl.primary_window), secondary: win(rl.secondary_window) })
} catch (e) {
  out({ ok: false, error: String(e?.message ?? e) })
}
