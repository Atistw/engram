import type { Register } from 'claude-code'

// vault-guards：知識庫的三個機械護欄。
// 1. 寫回護欄：CHANGELOG／TASKS 不得被整檔覆寫成較少內容（作者的庫曾發生 CHANGELOG 被整檔覆寫、歷史只剩幾行）。
// 2. Windows UTF-8：Bash／PowerShell 執行 python 前補 PYTHONIOENCODING=utf-8（中文輸出被系統預設編碼截斷）。
// 3. TASKS 長行：停讀邊界以上不得新增超過上限（預設 500 字）的行（作者的 TASKS 瘦身後幾天，同一行越寫越長、篇幅又長回來）。
//    只看這次寫入新產生的長行，既有長行不擋別處的修改。
// 三者都只在高把握時動作；護欄自己出錯一律放行，不擋正常工作，錯誤寫進 ~/.claude/mod-errors/。
// 1 與 3 只管 ~/.claude/vault-guards.json 列出的知識庫資料夾；沒有設定檔就只做 UTF-8 那一項（見同資料夾 README.md）。

const MOD = 'vault-guards'
const nl = (s: string) => s.replace(/\r\n/g, '\n')
const slash = (p: string) => p.replace(/\\/g, '/')
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

// 以 shell 寫檔的常見形式：重導向（非 >>）、Set-Content、Out-File、open(..., 'w')、write_text
const SHELL_WRITE =
  /(?:[^>]|^)>\s*["']?[^\s"'|;&]*(?:CHANGELOG|TASKS)\.md|(?:Set-Content|Out-File)[^|;\n]*(?:CHANGELOG|TASKS)\.md|open\([^)]*(?:CHANGELOG|TASKS)\.md[^)]*['"]w|(?:CHANGELOG|TASKS)\.md['"]?\)?\.write_text/i

// python 必須在指令位置（開頭，或 ; & | ( 之後），避免 echo python 之類的字眼被誤改
const PYTHON = /(?:^|[;&|(])\s*(?:python3?|py)(?:\.exe)?(?=\s|$)/i
// 只有「已經在指派」才跳過；指令裡單純出現這個字（例如 os.environ.get('PYTHONIOENCODING')）不算
const HAS_ENCODING = /PYTHONIOENCODING\s*=|\$env:PYTHONIOENCODING\s*=/i

const WRITE_MSG = (name: string) =>
  `vault-guards：${name}.md 不能整檔覆寫成較少內容。請改用 Edit 在檔頭插入一行；整檔 Write 時必須保留原文全部內容。`

// 家目錄由環境變數取得（Windows: USERPROFILE，其他: HOME）。引擎規定 $ 只能傳給最上層函式。
async function homeDir($: any): Promise<string> {
  return slash(((await $.env.get('USERPROFILE')) || (await $.env.get('HOME')) || '') as string)
}

// 設定檔格式：{ "vaults": ["my-vault"], "taskLineMax": 500 }
// vaults 每項是知識庫資料夾名稱（路徑中的一段）；讀不到或格式錯誤就當沒設定。
// taskLineMax 是 TASKS 停讀邊界以上單行字數上限，省略或不是正整數時用 500；設 0 關掉這一項。
const LINE_MAX_DEFAULT = 500
type Conf = { dir: RegExp | null; lineMax: number }
let cached: { raw: string; conf: Conf } = { raw: '\u0000', conf: { dir: null, lineMax: LINE_MAX_DEFAULT } }
async function loadConf($: any): Promise<Conf> {
  let raw = ''
  try {
    const home = await homeDir($)
    if (home) raw = String(await $.fs.read(`${home}/.claude/vault-guards.json`))
  } catch {
    raw = ''
  }
  if (raw === cached.raw) return cached.conf
  const conf: Conf = { dir: null, lineMax: LINE_MAX_DEFAULT }
  try {
    const parsed = raw ? JSON.parse(raw) : {}
    const names = parsed?.vaults
    const list = Array.isArray(names) ? names.filter((x: unknown): x is string => typeof x === 'string' && x.trim() !== '') : []
    if (list.length) conf.dir = new RegExp(`(?:^|/)(?:${list.map(n => esc(slash(n.trim()))).join('|')})(?:/|$)`, 'i')
    const max = parsed?.taskLineMax
    if (typeof max === 'number' && Number.isInteger(max) && max >= 0) conf.lineMax = max
  } catch {
    conf.dir = null
  }
  cached = { raw, conf }
  return conf
}
const vaultDir = async ($: any) => (await loadConf($)).dir

// 停讀邊界以上、frontmatter 以外的長行（以字元數計，emoji 算一個字）。
// 邊界只認註解標記那一行（<!-- … 停讀邊界 …，與 vault-check.sh 同一判準），規則說明裡提到「停讀邊界」不算；沒有標記就看全檔。
const BOUNDARY = /^<!--.*停讀邊界/m
function longLines(text: string, max: number): string[] {
  let body = nl(text)
  const stop = body.search(BOUNDARY)
  if (stop >= 0) body = body.slice(0, stop)
  if (body.startsWith('---\n')) {
    const end = body.indexOf('\n---', 4)
    if (end >= 0) body = body.slice(end + 4)
  }
  return body.split('\n').filter(l => [...l].length > max)
}
function newLongLine(old: string, next: string, max: number): string | undefined {
  if (max <= 0) return undefined
  const before = new Set(longLines(old, max))
  return longLines(next, max).find(l => !before.has(l))
}
const LONG_MSG = (line: string, max: number) =>
  `vault-guards：TASKS 停讀邊界以上這行有 ${[...line].length} 字（上限 ${max}）：「${[...line].slice(0, 30).join('')}…」。` +
  `這行只留「標題｜下一步｜期限｜連結」；歷程與做完的子項寫進這條連結的會議記錄或明細檔（沒有就在待辦追蹤資料夾新建一個），` +
  `再重寫這行。不要把字壓成縮寫。`

// 出錯記錄：mod 出錯時引擎只寫 debug 日誌，對話裡看不到。每個 hook 的 .catch 先把錯誤寫進
// ~/.claude/mod-errors/vault-guards_<日期>.txt，再照原樣放行；不印字，不污染對話。
// 檔案第一行是當天累計次數，其後留最近 5 筆；scripts/hook_health.py 讀這個資料夾。記錄本身出錯一律忽略。
async function logModError($: any, event: string, err: any): Promise<void> {
  try {
    const home = await homeDir($)
    if (!home) return
    const d = new Date()
    const day = new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 10) // 本機日期
    const path = `${home}/.claude/mod-errors/${MOD}_${day}.txt`
    let count = 0
    let recent: string[] = []
    try {
      const old = String(await $.fs.read(path)).split('\n')
      count = Number(old[0]) || 0
      recent = old.slice(1).filter(Boolean)
    } catch {}
    const line = [d.toISOString(), event, err?.kind ?? '?', String(err?.message ?? '').replace(/\s+/g, ' ').slice(0, 200)].join('\t')
    await $.fs.write(path, [String(count + 1), ...[...recent, line].slice(-5)].join('\n') + '\n')
  } catch {}
}

// 只在知識庫內動作：指令提到知識庫路徑，或 session 起始目錄在知識庫內。其他專案的 CHANGELOG.md 不管。
async function inVault($: any, command: string, dir: RegExp): Promise<boolean> {
  // 指令裡的路徑可能沒加引號、後面接空白，或是相對路徑開頭，所以把引號、空白、等號都當成路徑分隔再比
  if (dir.test(slash(command).replace(/["'\s=]/g, '/'))) return true
  try {
    return dir.test(slash(String(await $.session.cwd())))
  } catch {
    return false
  }
}

async function shellDenied($: any, command: string): Promise<boolean> {
  if (!SHELL_WRITE.test(command)) return false
  const dir = await vaultDir($)
  return dir !== null && (await inVault($, command, dir))
}

export const register: Register = on => {
  on('tool.call', { tool: 'Write' }, async ($, e, next) => {
    const m = /(?:^|\/)(CHANGELOG|TASKS)\.md$/i.exec(slash(e.file_path))
    if (!m) return next(e)
    const conf = await loadConf($)
    if (conf.dir === null || !conf.dir.test(slash(e.file_path))) return next(e)
    let old: string
    try {
      old = nl((await $.fs.read(e.file_path)) as string)
    } catch {
      return next(e) // 檔案不存在或讀不到：當新檔放行
    }
    const body = nl(e.content)
    const name = m[1].toUpperCase()
    if (name === 'CHANGELOG' && !body.includes(old)) return { deny: WRITE_MSG('CHANGELOG') }
    if (name === 'TASKS' && body.length < old.length * 0.7) return { deny: WRITE_MSG('TASKS') }
    if (name === 'TASKS') {
      const long = newLongLine(old, body, conf.lineMax)
      if (long) return { deny: LONG_MSG(long, conf.lineMax) }
    }
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'tool.call', next.error)
    return next(e)
  })

  // Edit 不會洗掉整檔，只管 TASKS 長行：把這次修改套到原檔上，看有沒有多出超過上限的行。
  on('tool.call', { tool: 'Edit' }, async ($, e, next) => {
    const m = /(?:^|\/)TASKS\.md$/i.exec(slash(e.file_path))
    if (!m) return next(e)
    const conf = await loadConf($)
    if (conf.dir === null || !conf.dir.test(slash(e.file_path)) || conf.lineMax <= 0) return next(e)
    const old = nl((await $.fs.read(e.file_path)) as string) // 讀不到就丟出去，由 .catch 記錯後放行
    const from = nl(e.old_string)
    const to = nl(e.new_string)
    if (!from || !old.includes(from)) return next(e) // 對不到就交給 Edit 自己報錯
    const after = e.replace_all ? old.split(from).join(to) : old.replace(from, () => to)
    const long = newLongLine(old, after, conf.lineMax)
    if (long) return { deny: LONG_MSG(long, conf.lineMax) }
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'tool.call', next.error)
    return next(e)
  })

  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    if (await shellDenied($, e.command))
      return { deny: 'vault-guards：不要用 shell 重導向或腳本整檔覆寫 CHANGELOG／TASKS。請用 Edit 在檔頭插入；要追加請用 >>。' }
    if (PYTHON.test(e.command) && !HAS_ENCODING.test(e.command))
      return next({ ...e, command: `export PYTHONIOENCODING=utf-8; ${e.command}` })
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'tool.call', next.error)
    return next(e)
  })

  on('tool.call', { tool: 'PowerShell' }, async ($, e, next) => {
    if (await shellDenied($, e.command))
      return { deny: 'vault-guards：不要用重導向或 Set-Content 整檔覆寫 CHANGELOG／TASKS。請用 Edit 在檔頭插入；要追加請用 Add-Content。' }
    if (PYTHON.test(e.command) && !HAS_ENCODING.test(e.command))
      return next({ ...e, command: `$env:PYTHONIOENCODING='utf-8'; ${e.command}` })
    return next(e)
  }).catch(async ($, e, next) => {
    await logModError($, 'tool.call', next.error)
    return next(e)
  })
}
