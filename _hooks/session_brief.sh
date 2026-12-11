#!/usr/bin/env bash
# SessionStart hook：每個新 session 開場，把「跟使用者工作」那一頁（去掉 frontmatter）注入上下文。
# 為什麼：99-memory 有偏好記憶，但新 session 開場不會自己去讀，使用者每次都覺得 AI 不認識他；改由 hook 機械注入。
# 讀 <庫根>/99-memory/user_工作訴求.md。庫根：有設環境變數 ENGRAM_VAULT 就用它；
# 否則從本腳本所在位置往上找含 99-memory/ 的資料夾。只讀檔，不寫檔、不連網。
# 找不到檔就印一行提示並正常結束（失敗要看得見，但不擋開場）。

find_vault() {
  if [ -n "${ENGRAM_VAULT:-}" ]; then
    printf '%s\n' "$ENGRAM_VAULT"
    return
  fi
  d="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
  while [ -n "$d" ] && [ "$d" != "/" ]; do
    if [ -d "$d/99-memory" ]; then
      printf '%s\n' "$d"
      return
    fi
    parent="$(dirname "$d")"
    [ "$parent" = "$d" ] && break
    d="$parent"
  done
}

VAULT="$(find_vault)"
F="${VAULT:+$VAULT/}99-memory/user_工作訴求.md"
if [ -z "$VAULT" ] || [ ! -f "$F" ]; then
  echo "【session_brief】找不到工作訴求檔：${VAULT:-（找不到庫根）}/99-memory/user_工作訴求.md。設環境變數 ENGRAM_VAULT 指到你的庫根，或把本腳本放在庫裡。"
  exit 0
fi
echo "【開場載入：使用者的工作訴求，來源 99-memory/user_工作訴求.md】"
awk 'NR==1 && $0=="---" {fm=1; next} fm && $0=="---" {fm=0; next} !fm' "$F"

if [ -n "$VAULT" ] && [ -f "$VAULT/scripts/ide_update_brief.py" ]; then
  ENGRAM_VAULT="$VAULT" python -X utf8 "$VAULT/scripts/ide_update_brief.py" --ide claude_desktop 2>/dev/null || true
fi
