---
tags: [mod, 選用, Claude-Code, 省token, 快取]
updated: 2026-11-01
status: active
related: ["[[CLAUDE]]", "[[README]]"]
---

# cache-keepalive：閒置將滿 1 小時前保住對話快取（選用）

> **一句話定位**：長對話的 prompt cache 一過期，下一輪就要把整段上下文重新寫進快取，又貴又慢。這個 mod 在主對話閒置 50 分鐘時，在輸入框上方問你要不要保留；3 分鐘沒按，就用主對話快取發一次只回「ok」的極短請求，讓快取續命。

## 它做什麼，不做什麼

| 做 | 不做 |
|---|---|
| 工作時段內，主對話閒置 50 分鐘：跳 toast、輸入框上方出現「保留／這個對話不要」 | 非工作時段不問、不保活 |
| 3 分鐘沒按 → 發一次極短請求（`model.fork`），狀態列顯示命中與讀了多少快取 | 閒置超過 58 分鐘不保活（快取可能已過期，保活等於整段重寫） |
| `/keepalive off｜on｜status`：關、開、看目前狀態（只影響目前這個對話） | 不看子代理的 turn；主對話還在跑時不保活 |
| 事件寫 `~/.claude/keepalive.log`（留最近 300 行：建立計時器、詢問、保活結果、略過原因） | 不記提問內容；保活請求之外不發任何請求 |
| 自己出錯時寫 `~/.claude/mod-errors/cache-keepalive_<日期>.txt`（第一行是當天累計次數，其後最近 5 筆），照原樣放行；`scripts/hook_health.py` 讀這個資料夾 | 出錯不印字到對話 |

保活本身會花一次請求的 token（主要是讀快取，費用比重寫低很多），所以只在你設定的工作時段做。

## 安裝

1. 把本資料夾（`_mods/cache-keepalive`，內有 `.claude-plugin/`、`hooks/`、`types/`）複製到 `~/.claude/mods/cache-keepalive`。
2. 在 `~/.claude/settings.json` 的 `env.CLAUDE_CODE_PLUGIN_DIRS` 加入這個路徑；已裝其他 mod 就追加在後面，Windows 用 `;` 分隔，macOS 與 Linux 用 `:`：

   ```json
   { "env": { "CLAUDE_CODE_PLUGIN_DIRS": "<你的家目錄>/.claude/mods/cache-keepalive" } }
   ```

3. （選填）建立 `~/.claude/cache-keepalive.json` 改工作時段。每項都可省略，省略就用預設：

   ```json
   { "enabled": true, "days": [1, 2, 3, 4, 5], "start": "09:00", "end": "18:00", "utcOffset": 8 }
   ```

   | 欄位 | 意思 | 預設 |
   |---|---|---|
   | `enabled` | `false` 時完全不問、不保活 | `true` |
   | `days` | 哪幾天算工作日，0＝週日、6＝週六 | 週一到週五 |
   | `start`、`end` | 24 小時制 `HH:MM`，`end` 不含；`end` 早於 `start` 視為跨午夜 | `09:00`、`18:00` |
   | `utcOffset` | 時區與 UTC 差幾小時（台北 8、倫敦冬令 0、紐約冬令 -5） | 省略＝本機時區 |

   單項不合法就那一項用預設；檔案壞掉就全用預設。改完不用重開，下一次計時器跳動（30 秒內）生效。
4. **開一個新 session**（已開的 session 不會載入）。

## 怎麼驗

1. `claude plugin test <本資料夾>`：24 項，用假時鐘與記憶體檔案，不寫你的 `~/.claude`。
2. 裝好後打 `/keepalive status`，應看到「快取保活：開啟；工作時段：週一二三四五 09:00-18:00（本機時區）；計時器：…跳動」。計時器顯示「還沒跳動過」或「疑似已停」時，看 `~/.claude/keepalive.log` 的最後幾行。
3. 工作時段內閒置 50 分鐘，應跳出詢問；3 分鐘後狀態列顯示「快取保活 HH:MM 命中，讀 NK tokens」。

## 已知限制

- 以 prompt cache 存活 1 小時為前提（作者環境）。你的環境快取只存活 5 分鐘時，閒置 50 分鐘早就過期，這個 mod 只會花錢、保不住；先確認再裝。
- 「命中」是看保活請求回報的 `cache_read_input_tokens` 大於 0，不代表下一輪一定命中同一段快取。
- 計時器靠 mod 引擎的時鐘；電腦睡眠、app 關閉時不會跳動，醒來後由下一個 turn 事件重建。
- 舊版驗證範圍：21 項 mod 測試（`claude plugin test`，2.1.309），含預設本機時區、改時段、改工作日、換時區、停用、設定檔壞掉、出錯寫檔不印字、fork 丟錯。作者自己的環境跑的是工作時段寫死的前一版；**這個可設定的版本只跑過測試，沒有在真實 session 實測過**。`utcOffset` 用固定差值，不處理日光節約時間；要跟著日光節約走，就省略 `utcOffset` 用本機時區。

## v2.4.0 變更

跨程序保存並還原每個對話的最後活動時間，最多保留 40 個；成功保活時寫入 `~/.claude/keepalive-ping.json`，供其他工具參考。事件日誌保留 300 行，等待狀態不再每分鐘重複記錄。工作時段設定機制不變。
