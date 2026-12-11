# 派工看板（dispatch-board）

Claude Code 桌面版的側邊窗格：列出所有視窗派出去的子代理還在跑哪些、跑多久、預估多久，以及最近 2 小時完成的。

## 安裝

1. 把整個 `dispatch-board` 資料夾放到 `C:\Users\<你的帳號>\.claude\my-mods\`。
2. 打開 `C:\Users\<你的帳號>\.claude\settings.json`，在 `"env"` 裡加上（已有這個變數就用分號接在後面）：

   ```json
   "CLAUDE_CODE_PLUGIN_DIRS": "C:/Users/<你的帳號>/.claude/my-mods/dispatch-board"
   ```

3. 重開 Claude 桌面版，開新對話。窗格會自動打開；關掉後輸入 `/board` 可以再叫出來。

## 會看到什麼

- 每筆顯示：工作名稱、類型（例如 `agent:Explore`）、哪個視窗、哪個資料夾、已跑幾分鐘。
- 預估時間＝同類型已完成工作的耗時中位數；沒有歷史就不估。跑超過預估兩倍標「⚠超時」。
- 跑超過 6 小時、該視窗也沒動靜，標成「可能中斷」。
- 紀錄存在 `~/.claude/state/dispatch-board/`，每個視窗一個檔，刪掉只會清空歷史。

## 限制

- 只記 Claude 子代理。原作者環境另有 usage-band mod 會補記 GPT／Gemini 外派；沒有那個 mod，這兩類不會出現。
- 出錯時會寫 `~/.claude/mod-errors/dispatch-board_<日期>.txt`。

## 測試（改程式才需要）

在這個資料夾執行 `claude plugin test .`（需要支援 plugin test 的 Claude Code 版本，2.1.96 沒有，2.1.330 有）。
