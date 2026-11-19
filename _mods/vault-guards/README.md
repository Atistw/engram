---
tags: [mod, 選用, Claude-Code, 寫回護欄]
updated: 2026-11-01
status: active
related: ["[[CLAUDE]]", "[[README]]"]
---

# vault-guards：擋住 CHANGELOG／TASKS 被整檔覆寫、TASKS 單行越寫越長（選用）

> **一句話定位**：AI 寫回知識庫時，偶爾會用「整檔重寫」取代「在檔頭插一行」，結果歷史紀錄被洗掉。這個 mod 在工具執行前擋下這種寫法；也擋 TASKS 開頭區塊出現超過上限（預設 500 字）的單行。

## 為什麼需要

作者的庫在同一個月裡發生兩次 CHANGELOG 被整檔覆寫，其中一次從幾百行剩下個位數行，是事後週回顧翻 git 紀錄才發現。之後改在寫檔前用程式擋，不只靠文字規則。

TASKS 長行同理：作者把 TASKS 瘦身後沒幾天，某幾條待辦每次更新都往同一行後面接，篇幅又長回來。文字規則寫了「一行只留標題、下一步、期限、連結」，擋不住，所以改成寫檔前檢查。

## 它做什麼，不做什麼

| 做 | 不做 |
|---|---|
| `Write` 寫知識庫內的 `CHANGELOG.md`：新內容沒有完整包含原檔 → 擋 | 縮水護欄不擋 `Edit`（Edit 只改指定段落，不會洗掉整檔） |
| `Write` 寫知識庫內的 `TASKS.md`：新內容比原檔少三成以上 → 擋 | 不擋小幅改寫、不擋新檔 |
| `Write` 或 `Edit` 寫知識庫內的 `TASKS.md`：停讀邊界以上多出一行超過上限 → 擋，訊息叫你把歷程移到明細檔 | 既有長行不擋別處修改；frontmatter 與停讀邊界註解行以下不算；字數以字元計，emoji 算一字 |
| Bash／PowerShell 用重導向 `>`、`Set-Content`、`Out-File`、python `open(..., 'w')` 覆寫這兩個檔 → 擋 | 不擋追加（`>>`、`Add-Content`），不擋唯讀指令 |
| Python UTF-8 由設定環境提供 | 不改寫 Bash／PowerShell 指令 |
| 只管你在設定檔列出的知識庫資料夾 | 其他專案的 CHANGELOG.md、TASKS.md 不管 |

護欄自己出錯（讀不到檔、設定檔壞掉）一律放行，不擋正常工作；出錯時寫 `~/.claude/mod-errors/vault-guards_<日期>.txt`（第一行是當天累計次數，其後最近 5 筆，`scripts/hook_health.py` 讀這個資料夾），不印字到對話。

## 前提

Claude Code 要夠新、支援 mod。作者在桌面版 2.1.308 驗證；舊版終端機 `claude`（例如 2.1.214）不認得 mod 格式。

## 安裝

1. 把本資料夾（`_mods/vault-guards`，內有 `.claude-plugin/` 與 `hooks/`）複製到 `~/.claude/mods/vault-guards`。
2. 在 `~/.claude/settings.json` 的 `env.CLAUDE_CODE_PLUGIN_DIRS` 加入這個路徑。已經裝了其他 mod 就追加在後面，Windows 用 `;` 分隔，macOS 與 Linux 用 `:`：

   ```json
   {
     "env": {
       "CLAUDE_CODE_PLUGIN_DIRS": "<你的家目錄>/.claude/mods/vault-guards",
       "PYTHONUTF8": "1"
     }
   }
   ```

3. 建立 `~/.claude/vault-guards.json`，列出知識庫資料夾名稱（路徑中的一段，要整段相符）：

   ```json
   { "vaults": ["my-vault"], "taskLineMax": 500 }
   ```

   `taskLineMax` 可省略（預設 500）；設 `0` 關掉長行檢查；不是非負整數時用 500。沒有這個檔，寫回護欄與長行檢查都不動作。改設定不用重開，下一次寫檔生效。
4. **開一個新 session**（已開的 session 不會載入）。

## 怎麼判斷「在知識庫內」

- `Write`、`Edit`：檔案路徑裡有你列的資料夾名稱。
- Bash／PowerShell：指令裡寫的路徑有資料夾名稱，或 session 起始目錄在知識庫內（這時 `echo x > CHANGELOG.md` 這種相對路徑也會擋）。
- 資料夾名稱要整段相符：設 `my-vault` 時，`my-vault-old` 不算。

## 已知限制

- 這是字面規則比對。用別的寫法覆寫（例如其他語言的寫檔指令、先刪再建）擋不到。
- TASKS 的「少三成」是門檻，不是語意判斷：一次清掉大量已完成項目也會被擋，這時改用 Edit 分段刪。
- 長行檢查的邊界認的是 `<!-- … 停讀邊界 …` 這種註解行（與 `vault-check.sh` 同一判準；規則說明文字裡提到「停讀邊界」不算）；你的 TASKS 沒有這行，就整檔都檢查。既有長行不擋，所以裝上前已經很長的行要自己拆。
- 舊版驗證範圍：33 項 mod 測試（`claude plugin test`，2.1.309），包含沒有設定檔、設定檔壞掉、路徑沒加引號與相對路徑開頭；長行檢查的 `Edit` 與 `Write` 兩條路徑、`replace_all`、上限設定值（100、0、不合法值退回 500）、規則說明文字提到「停讀邊界」不被當成邊界；`Edit` 與 `Write` 出錯時寫錯誤檔、照樣放行、不印字。測試涵蓋面有限：一位審視者對作者的私庫版做過突變測試（故意把程式改壞，看測試抓不抓得到），19 種改壞有 4 種測試仍全過；作者沒有獨立重跑，這個可設定的版本也沒重做。作者的庫用的是寫死路徑、上限寫死 500、以第一次出現「停讀邊界」字樣為界的版本，長行檢查的 `Write` 路徑在作者環境沒有實測過；這個可設定的舊版只跑過測試，**沒有在真實 session 實測過**。

## v2.4.0 變更

不再改寫 Python 指令；請在 `~/.claude/settings.json` 的 `env` 加入 `"PYTHONUTF8": "1"`。保留可設定的知識庫與長行護欄。
