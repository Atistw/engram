---
tags: [hook, 選用, Claude-Code, 修正log, 省token]
updated: 2026-11-01
status: active
related: ["[[CLAUDE]]", "[[10-操作手冊/修正log/_模板_修正log]]", "[[99-memory/user_工作訴求]]", "[[_hooks/prediction_seal/README]]"]
---

# _hooks：Claude Code 的 hook 腳本（選用）

> **一句話定位**：四組 hook，各自獨立，挑要的裝。都只讀檔或只印字，不連網；只有 `prediction_seal` 會寫檔（寫在你的庫裡）。

| hook | 事件 | 做什麼 |
|---|---|---|
| `prediction_seal/` | UserPromptSubmit、Stop、PostToolUse | 封存 AI 的推薦與機率，你回答後自動對帳。安裝與驗證另見 [[_hooks/prediction_seal/README]] |
| `style_nudge.sh` | UserPromptSubmit | 每輪附三行提醒：結論先講、多步任務清單第一項寫「原題｜停在」、錯了才更正 |
| `correction_stamp.py` | PostToolUse（Read｜Edit｜Write） | 讀寫修正 log 時，附一行「本輪模型／檔位」供末欄照抄 |
| `session_brief.sh` | SessionStart | 新 session 開場注入 `99-memory/user_工作訴求.md` 整頁 |

## 註冊

在 `~/.claude/settings.json` 的 `hooks` 加入要用的段落。`<你的 engram 路徑>` 換成你的庫根（正斜線）；同一個事件已有別的 hook，就加進同一個陣列。macOS 與 Linux 把 `python` 換成 `python3`。`bash` 在 Windows 要有 Git Bash（Claude Code 的 Bash 工具用的那個）。

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "bash \"<你的 engram 路徑>/_hooks/session_brief.sh\"" } ] }
    ],
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "bash \"<你的 engram 路徑>/_hooks/style_nudge.sh\"" } ] }
    ],
    "PostToolUse": [
      { "matcher": "Read|Edit|Write",
        "hooks": [ { "type": "command", "command": "python -I -X utf8 \"<你的 engram 路徑>/_hooks/correction_stamp.py\"" } ] }
    ]
  }
}
```

改完開一個新 session 才生效。`prediction_seal` 的三段註冊見它自己的 README。

## style_nudge.sh：每輪三行提醒

把作者原本分散在幾處、每輪都要重講的規則合併成三行：✂️ 寫法（結論先講、不自創名詞、砍冗詞、不奉承）、🎯 停止點（多步任務清單第一項寫「原題：…｜停在：…」，到了先回報原題）、↩️ 更正（錯誤會改變程式碼、結論或決定時才更正）。三行約 300 字，每輪都佔上下文，所以只放「不提醒就會反覆犯」的；想改內容直接改腳本裡的三行。

**怎麼驗**：`bash _hooks/style_nudge.sh`，應印出三行、以 ✂️ 🎯 ↩️ 開頭。裝好後在新 session 問「你這輪收到哪些附加提醒」，應答得出這三行。

## correction_stamp.py：修正 log 的「模型／檔位」欄

**為什麼要記這欄**：月審修正 log 時，看得出同類錯誤是不是集中在某個模型或低檔位，用來決定哪類工作該換大模型或調高檔位。沒有這欄只能靠印象。

**何時出現**：只在 Read、Edit、Write 的檔案路徑含「修正log」時附一行「🏷️ 修正log 末欄可抄：…」，其他檔不出現、不佔上下文。寫修正 log 前一定會先讀它，所以時間點夠早；Edit／Write 後再附一次，填錯可當場改。

| 欄位 | 來源 | 取不到時 |
|---|---|---|
| 模型 | 這個 session 對話紀錄裡，最近一則 AI 回覆標的模型名稱 | 寫「未知」 |
| 檔位 | `~/.claude/effort-tier-trace.mods.json`，由 `_mods/effort-tier` 寫；附距今幾分鐘，看得出新舊 | 寫「未知」 |

沒裝 effort-tier 時檔位一律「未知」，腳本照常結束。stdin 以 UTF-8 讀（Windows 預設編碼會把中文路徑讀壞、當成空輸入）。

**怎麼驗**：餵一個假事件，路徑含「修正log」應印一行 JSON，路徑不含應什麼都不印：

```bash
echo '{"tool_name":"Read","tool_input":{"file_path":"10-操作手冊/修正log/2026-11_修正log.md"},"transcript_path":""}' | python -I -X utf8 _hooks/correction_stamp.py
```

## session_brief.sh：新 session 開場載入「跟我工作」頁

**為什麼**：`99-memory/` 存了偏好，但新 session 開場不會自己去讀，每次都像重新認識你。這支在 SessionStart 把 `99-memory/user_工作訴求.md` 去掉 frontmatter 整頁印出來，Claude Code 會把它放進開場上下文。

**庫根怎麼找**：有設環境變數 `ENGRAM_VAULT` 就用它；否則從腳本所在位置往上找含 `99-memory/` 的資料夾（腳本留在 `_hooks/` 裡就找得到）。找不到檔時印一行「找不到工作訴求檔：…」並正常結束，不擋開場。

**那一頁要短**：每個 session 都整頁注入，越長越貴。範本檔頭寫了「保持一頁」，舊的、已內化的條目要刪。

**怎麼驗**：`bash _hooks/session_brief.sh`，應印出「【開場載入：…】」與那頁內容（沒有 frontmatter）；`ENGRAM_VAULT=/不存在的路徑 bash _hooks/session_brief.sh` 應印「找不到工作訴求檔」並 exit 0。

## 驗證範圍

- `style_nudge.sh`、`session_brief.sh`（有檔、缺檔兩種）、`correction_stamp.py`（含修正log、不含、中文路徑三種事件）在 Windows 的 Git Bash 與 Python 3 手動實跑過，輸出符合上面的描述。`correction_stamp.py` 的事件格式是照腳本讀的欄位（`tool_input.file_path`、`transcript_path`）推的。
- 作者自己的環境跑的是寫死路徑的前一版；**這個版本沒有在真實 session 裡跑過**，macOS、Linux 沒有測過。
