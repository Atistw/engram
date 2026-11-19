// 查 AGY（Antigravity CLI）額度：呼叫內建的 /usage 指令，零回合、零 token，不需模型推論。
// 直接傳 argv 給子程序、不經 shell（Git Bash 會把 /usage 當檔案路徑，意外觸發模型請求）；工作目錄用系統暫存目錄。
// 成功時原樣印出 agy 的 JSON，由 mod 驗證與解析；失敗印 {"ok":false,"error":...}。
import { execFile } from 'node:child_process'
import { tmpdir } from 'node:os'

const out = o => process.stdout.write(typeof o === 'string' ? o : JSON.stringify(o))

execFile(
  'agy',
  ['-p', '/usage', '--output-format', 'json'],
  {
    cwd: tmpdir(),
    timeout: 18000,
    maxBuffer: 1024 * 1024,
    windowsHide: true,
    env: { ...process.env, MSYS_NO_PATHCONV: '1', MSYS2_ARG_CONV_EXCL: '*' },
  },
  (err, stdout) => {
    if (err) return out({ ok: false, error: err.killed ? 'timeout' : err.code === 'ENOENT' ? 'agy-not-found' : 'agy-failed' })
    out(stdout)
  },
)
