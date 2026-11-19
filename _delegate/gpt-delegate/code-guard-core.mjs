// gpt-delegate「code 模式」的攔截規則（純函式，給 code-guard.ext.ts 用，也能單獨用 node 測）。
// 這是「防誤操作」不是安全邊界：它只看工具參數與 bash 指令字串；GPT 寫進檔案、再由 bash 執行的程式碼本身看不到。
import { resolve, sep } from 'node:path'
import { realpathSync, existsSync } from 'node:fs'
import { dirname } from 'node:path'

const norm = p => p.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()

// 取最近一個存在的上層做 realpath（擋 junction／symlink 指到外面），再接回不存在的尾段
function realish(p) {
  let cur = resolve(p)
  const tail = []
  while (!existsSync(cur)) {
    const up = dirname(cur)
    if (up === cur) break
    tail.unshift(cur.slice(up.length).replace(/^[\\/]+/, ''))
    cur = up
  }
  let base = cur
  try { base = realpathSync.native(cur) } catch {}
  return tail.length ? resolve(base, ...tail) : base
}

export function underRoot(p, root) {
  const r = norm(realish(root))
  const n = norm(realish(resolve(root, p)))
  return n === r || n.startsWith(r + '/')
}

export function checkPathArg(p, root) {
  if (typeof p !== 'string') return null
  if (/(^|[\\/])\.\.([\\/]|$)/.test(p)) return `路徑含 ..：${p}`
  if (/^~|\$\{?[A-Za-z_]|%[A-Za-z_]+%/.test(p)) return `路徑含家目錄或環境變數：${p}`
  if (!underRoot(p, root)) return `路徑在工作區外：${p}`
  return null
}

const OK_DEV = new Set(['/dev/null', '/dev/stdout', '/dev/stderr', '/dev/stdin'])

const RULES = [
  [/\b(curl|wget|nc|ncat|netcat|ssh|scp|sftp|ftp|telnet|rsync|nslookup|ping|tftp)\b/i, '網路指令'],
  [/invoke-webrequest|invoke-restmethod|\biwr\b|\birm\b|start-bitstransfer|bitsadmin|certutil|new-object\s+net\.webclient/i, '網路指令'],
  [/\bgit\s+(push|remote|clone|fetch|pull|submodule|config)\b/i, 'git 對外或改設定'],
  [/\b(pip3?|pipx|uv|poetry|conda|npm|pnpm|yarn|bun|winget|choco|scoop|apt|apt-get|brew|cargo)\s+(install|add|i|ci|get|update|upgrade|remove|uninstall)\b/i, '安裝套件'],
  [/\bnpx\b|-m\s+pip\b/i, '安裝或下載套件'],
  [/\b(urllib|requests\.|socket\.|httpx|aiohttp|http\.client|ftplib|smtplib)\b/i, '指令內含網路函式庫（要寫程式請用 write 工具存檔）'],
  [/\b(powershell|pwsh|wscript|cscript|mshta|rundll32|regsvr32)\b|\bcmd(\.exe)?\s+\/[ck]|\bstart\s+""/i, '呼叫其他 shell 或腳本主機'],
  [/\b(shutdown|reboot|diskpart|taskkill|tskill|wmic|regedit|setx|schtasks|runas|sudo|takeown|icacls|cacls|mklink)\b|\breg\s+(add|delete|import|export|query)\b|\bnet\s+(user|use|localgroup|share)\b|\bsc\s+(create|delete|stop|start|config)\b|\bformat\s+[a-z]:/i, '系統管理指令'],
  [/\.pi\b|\.claude|auth\.json|appdata/i, '憑證或設定位置'],
  [/(^|[\s"'=(])~([\\/\s"']|$)|\$\{?(HOME|USERPROFILE|APPDATA|LOCALAPPDATA|HOMEPATH|HOMEDRIVE|TEMP|TMP)\b|%(USERPROFILE|APPDATA|LOCALAPPDATA|HOMEPATH|HOMEDRIVE|TEMP|TMP)%|\$env:/i, '家目錄或系統環境變數'],
  [/(^|[\\/\s"'=(])\.\.([\\/\s"')]|$)/, '路徑含 ..'],
]

// 抽出指令裡的絕對路徑：C:\x、C:/x、/c/x（Git Bash）、/mnt/c/x、UNC、其他 / 開頭
export function absPathsIn(cmd) {
  const found = []
  const add = (m, conv) => { if (m) found.push(conv ? conv(m) : m) }
  for (const m of cmd.matchAll(/[A-Za-z]:[\\/][^\s"'|;&<>)]*/g)) add(m[0])
  for (const m of cmd.matchAll(/\\\\[^\s"'|;&<>)]+/g)) add(m[0])
  for (const m of cmd.matchAll(/(?<![\w.:\/])\/(?:mnt\/)?([a-zA-Z])(\/[^\s"'|;&<>)]*)?(?=$|[\s"'|;&<>)])/g)) add(`${m[1]}:${m[2] ?? '/'}`)
  for (const m of cmd.matchAll(/(?:^|[\s"'=(])(\/[^\s"'|;&<>)]*)/g)) {
    const p = m[1]
    if (/^\/(?:mnt\/)?[a-zA-Z](\/|$)/.test(p)) continue // 已當磁碟路徑處理
    if (p.length > 1) add(p)
  }
  return [...new Set(found)]
}

export function checkBash(cmd, root) {
  if (typeof cmd !== 'string' || cmd.trim() === '') return '指令是空的'
  // 工作區自己的路徑（可能在 AppData 底下）先換掉，不然會被「憑證或設定位置」誤擋
  const r1 = resolve(root).replace(/\\/g, '/')
  const variants = [r1, r1.replace(/\//g, '\\'), r1.replace(/^([A-Za-z]):/, (_, d) => `/${d.toLowerCase()}`)]
  let rest = cmd
  for (const v of variants) rest = rest.split(v).join('<ROOT>')
  for (const [re, why] of RULES) if (re.test(rest)) return `指令被攔截（${why}）`
  for (const p of absPathsIn(rest)) {
    if (OK_DEV.has(p)) continue
    if (!underRoot(p, root)) return `指令含工作區外的絕對路徑：${p}；請改用工作區內的相對路徑`
  }
  return null
}

export const FILE_TOOLS = ['read', 'write', 'edit', 'grep', 'find', 'ls']

export function checkToolCall(toolName, input, root) {
  if (toolName === 'bash') return checkBash(input?.command, root)
  if (FILE_TOOLS.includes(toolName)) {
    for (const k of ['path', 'file_path', 'directory', 'dir', 'cwd', 'glob', 'pattern']) {
      const v = input?.[k]
      if (typeof v !== 'string') continue
      if ((k === 'glob' || k === 'pattern') && /(^|[\\/])\.\.([\\/]|$)/.test(v)) return `${k} 含 ..：${v}`
      if (k === 'glob' || k === 'pattern') continue
      const bad = checkPathArg(v, root)
      if (bad) return bad
    }
    return null
  }
  return `不在 code 模式的工具清單：${toolName}`
}
