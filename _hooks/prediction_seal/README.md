---
tags: [hook, 選用, Claude-Code, 分身, 預測封存]
updated: 2026-11-01
status: active
related: ["[[docs/分身做法]]", "[[CLAUDE]]"]
---

# prediction_seal：分身的預測封存（選用）

> **一句話定位**：AI 問你選擇題時，先把它的推薦和「猜你選哪個、機率多少」封存，你回答後自動對帳。累積下來，你就知道分身猜你猜得準不準。為什麼要這樣做，見 [[docs/分身做法]]。

## 它做什麼

| 時機 | 掛的 hook | 做什麼 |
|---|---|---|
| AI 呼叫收尾工具 `mcp__ccd_turn__wrap_up` 帶選項時 | PostToolUse（`pseal_post.py`） | 封存，推薦＝第一個按鈕；提醒 AI 在收尾訊息寫出選項、機率、推薦理由。**這個 matcher 只有 Claude 桌面 app 有**，終端機版沒有這個工具，這一支可以不裝 |
| 每輪回覆結束 | Stop（`pseal_stop.py`） | 從回覆找「A：…／B：…」選項行與「（推薦）」，封存；讀「約 N%」「其他 約 N%」「我猜你會選 X」；有沒顯示過的錯誤就用 systemMessage 告訴你 |
| 你送出下一則訊息 | UserPromptSubmit（`pseal_prompt.py`） | 你回一個字母、「方案 B」或按鈕文字 → 記答案；回「你決定」「懶得看」→ 記代做；回別的話 → 記「文字」（你跳出了列出的選項） |

只寫一個檔：`<庫根>/99-memory/預測封存/seals.jsonl`。每筆帶前一筆的雜湊，直接改舊紀錄，`verify` 抓得到；整條重算擋不住（有寫檔權限的 AI 做得到），要更強的保證，把這個檔放進 git 版本控制。出錯寫 `~/.claude/mod-errors/prediction_seal_<日期>.txt`，不擋你的對話。不連網。

## 安裝

1. 確認 `python`（macOS、Linux 用 `python3`）能執行，3.8 以上。
2. 在 `~/.claude/settings.json` 的 `hooks` 加入下面三段（已有同名事件就加進同一個陣列）。`<你的 engram 路徑>` 換成你的庫根，路徑用正斜線：

   ```json
   {
     "hooks": {
       "UserPromptSubmit": [
         { "hooks": [ { "type": "command", "command": "python -I -X utf8 \"<你的 engram 路徑>/_hooks/prediction_seal/pseal_prompt.py\"" } ] }
       ],
       "Stop": [
         { "hooks": [ { "type": "command", "command": "python -I -X utf8 \"<你的 engram 路徑>/_hooks/prediction_seal/pseal_stop.py\"" } ] }
       ],
       "PostToolUse": [
         { "matcher": "mcp__ccd_turn__wrap_up",
           "hooks": [ { "type": "command", "command": "python -I -X utf8 \"<你的 engram 路徑>/_hooks/prediction_seal/pseal_post.py\"" } ] }
       ]
     }
   }
   ```

3. 開一個新 session。腳本從自己的位置往上找含 `99-memory/` 的資料夾當庫根；你把腳本搬到別處時，設環境變數 `ENGRAM_VAULT=<庫根>`。
4. 建議一起開 `_mods/modes`（每輪提醒 AI 用選擇題格式），或依 `CLAUDE.md`「分身做法」那條讓 AI 自己照做。AI 沒寫出選項行，這裡就沒東西封存。

## 機率顯示：三段開關

設定檔是同資料夾的 `config.json`，預設：

```json
{ "probs": "show" }
```

| 值 | 效果 |
|---|---|
| `show`（預設） | 機率寫在每個選項後面，報表算準度 |
| `hidden`（也可寫 `hide`） | 機率寫在回覆最後一行 HTML 註解 `<!-- 猜你選 A=70 B=10 其他=20 -->`，報表照算。**作者實測 Claude 桌面 app 會把這行顯示出來，隱藏不了** |
| `off` | 不提醒、不讀機率 |

你看到「A：80%」容易順著選，就別用 `show`，改 `off`（`hidden` 在桌面 app 藏不住）。改完不用重開，下一輪生效。若裝了 `_mods/modes`，它的設定檔（`~/.claude/choice-mode.json`）也要設成同一個值。

選填 `"people": ["王經理"]`：提到這些名字的題目歸到「人事」類（預設只認「人事、接班、面試、升遷、組織、主管、人選」這些詞）。

## 查詢

在庫根執行（`python -I -X utf8 _hooks/prediction_seal/prediction_seal.py <指令>`）：

| 指令 | 用途 |
|---|---|
| `report` | 猜中率、你沒照建議幾題與事後誰對、代做與推翻、附和警告、機率準度分組、逐週跳出選項比例、未對帳清單 |
| `split [--min-days 14]` | 月掃用：封存超過 N 天、你沒照推薦、還沒記誰對的題，與文字回覆原話 |
| `outcome --id <id> --winner 使用者\|模型\|都不是 [--note 出處]` | 記分歧題事後誰對（你確認才記） |
| `override --id <id> [--answer 字母]` | 代做的題你事後推翻 |
| `settle --id <id> [--answer 字母] [--quote 原話]` | 手動對帳 |
| `verify` | 檢查雜湊鏈 |

## 怎麼驗

1. `python -I -X utf8 _hooks/prediction_seal/test_prediction_seal.py`：用暫存目錄與自造資料，不碰你的封存檔，最後印 `N/N PASS`。
2. 裝好後在新 session 問一題選擇題，回一個字母，跑 `report`，應看到 1 題命中或未中；跑 `verify` 應印「雜湊鏈完整」。

## 已知限制

- 只抓得到有寫「推薦」的選擇題，選項字母限 A～D。AI 沒照格式寫，這題就漏封存。
- 你用自己的話回答，一律記「文字」；裡面是反對、同意還是無關，要月掃時人工分。
- 類別（系統／人事／工作）是關鍵字判斷，會分錯；原文都留著，可以重分。
- 驗證範圍：64 項測試（`test_prediction_seal.py`），加一次用暫存庫與暫存家目錄跑完 seal、settle、outcome、report、verify，以及用自造的 Stop／UserPromptSubmit／PostToolUse 事件分別餵三支包裝檔。事件格式是照本腳本讀的欄位（`session_id`、`transcript_path`、`prompt`、`tool_input`）推的。作者自己的庫跑的是寫死路徑的前一版，在真實 session 讀到過機率、記到過文字回覆；**這個可攜版本沒有在真實 session 裡跑過**；`hidden` 模式的註解在桌面 app 會顯示（作者實測）；只在 Windows 跑過。
