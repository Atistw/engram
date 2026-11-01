---
tags: [mod, 選用, Claude-Code, 分身, 選擇題]
updated: 2026-11-01
status: active
related: ["[[CLAUDE]]", "[[docs/分身做法]]", "[[_hooks/prediction_seal/README]]"]
---

# choice-mode：選擇題模式（選用）

> **一句話定位**：每輪在你的提問後面附一段選擇題規則，讓 AI 要你做決定時照固定格式寫：推薦排第一、每個選項附「猜你選它的機率」、反對理由有根據才寫、你說「你決定」才代做、碰到你自己訂的重大決策規則就守門不代做。

它是 `CLAUDE.md`「分身做法」那條的機械版：那條靠模型自己記得，這個 mod 每輪重新提醒。搭配 `_hooks/prediction_seal`，AI 寫出的選項與機率會被封存、對帳。為什麼要這樣做，見 [[docs/分身做法]]。

## 它做什麼，不做什麼

| 做 | 不做 |
|---|---|
| 開著時，每輪把選擇題規則附在你的提問後面（不動系統提示，不破壞快取） | 不改你的提問內容，不換模型，不連網 |
| 打「選擇題：關」「選擇題：開」（或 `choice off`、`choice on`），也可用 `/choice` 切換；狀態跨 session 記住 | 排程、subagent 回報、其他 session 傳來的訊息不附規則 |
| 依 `~/.claude/choice-mode.json` 的 `probs` 決定機率怎麼寫 | 不封存、不對帳（那是 `prediction_seal` 的事） |
| 自己出錯時寫 `~/.claude/mod-errors/choice-mode_<日期>.txt`，照原樣放行 | 出錯不印字到對話 |

## 安裝

1. 把本資料夾（`_mods/choice-mode`，內有 `.claude-plugin/`、`hooks/`、`types/`）複製到 `~/.claude/mods/choice-mode`。
2. 在 `~/.claude/settings.json` 的 `env.CLAUDE_CODE_PLUGIN_DIRS` 加入這個路徑；已裝其他 mod 就追加在後面，Windows 用 `;` 分隔，macOS 與 Linux 用 `:`：

   ```json
   { "env": { "CLAUDE_CODE_PLUGIN_DIRS": "<你的家目錄>/.claude/mods/choice-mode" } }
   ```

3. **開一個新 session**。裝上就是開著，狀態列顯示 `選擇題`。

前提：Claude Code 要支援 mod（作者在桌面版 2.1.309 跑過測試）。

## 機率顯示（選用設定檔）

建立 `~/.claude/choice-mode.json`：

```json
{ "probs": "show" }
```

| 值 | 效果 |
|---|---|
| `show`（預設，沒有設定檔也是這個） | 每個選項後附「約 N%」，最後一行「其他 約 N%」 |
| `hidden`（也可寫 `hide`） | 機率寫在回覆最後的 HTML 註解；在 Claude 桌面 app 會不會被隱藏**沒驗證過** |
| `off` | 不寫機率，其他規則照附 |

裝了 `prediction_seal` 的話，它的 `config.json` 要設成同一個值，否則提醒與封存會對不上。

## 怎麼驗

```bash
claude plugin validate ~/.claude/mods/choice-mode
claude plugin test     ~/.claude/mods/choice-mode
```

裝好後在新 session 問「下一步該先做 A 還是 B？」，回覆應有推薦、每個選項的「約 N%」與「其他」。

## 已知限制

- 規則是提醒，不是強制：模型可能不照格式寫，這時封存也會漏。
- 「守門」的範圍要你自己寫在 `CLAUDE.md`「大決策」那條；沒寫，模型只能憑字面猜。
- 驗證範圍：10 項 mod 測試（`claude plugin test`，含設定檔三段、壞設定檔、開關跨 session、出錯寫檔）。**沒有在真實 session 實測過**；作者自己的庫跑的是另一個合在一起的版本。
