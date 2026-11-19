# usage-band（選用 mod）

v2.4.0 新增此選用 mod。輸入框上方顯示 Claude 的費用、token、上下文與用量；啟用後另顯示 GPT 或 AGY 用量。用量查詢失敗顯示未知，不視為額度足夠。啟用外派後，一般提示會附上額度狀態與機械工作可外派的提示；系統通知等不附提示。

## 前提

先依 [外派工具說明](../../_delegate/README.md) 安裝並設定所需工具與登入。GPT 用量讀取 Pi 的 Codex 登入資料；AGY 用量需要可執行的 `agy` 指令。額度資料會透過各服務查詢；GPT 登入過期時原程式可能在背景啟動 Pi 更新登入。

## 設定

在使用者家目錄的 `~/.claude/usage-band.json` 建立 JSON；家目錄優先取 `USERPROFILE`，其次取 `HOME`：

```json
{
  "gpt": true,
  "agy": false,
  "gptTool": "/完整路徑/gpt-delegate.mjs",
  "agyTool": "/完整路徑/agy-delegate.mjs",
  "quotaOkBelow": 70
}
```

- `gpt`、`agy` 各自為 `true` 才啟用，預設皆為 `false`；啟用時也必須提供對應的非空工具路徑。路徑原樣傳給 Node，請使用實際安裝位置。
- `gptTool`、`agyTool` 是各 runner 的 `.mjs` 路徑；分別控制 `gpt_delegate`、`agy_delegate` 的註冊與用量顯示。
- `quotaOkBelow` 為 0～100 的數字，預設 70；所有已回報的用量視窗均低於門檻才算額度夠。AGY 以各群組視窗已用百分比判斷。這只是提示門檻，runner 自身的額度檢查仍適用。
- 設定缺失、無法讀取或 JSON 格式錯誤時，兩者皆關閉。重啟 session 套用設定。

沒有設定檔時只顯示 Claude 列，不註冊外派工具、不附外派提示。要關閉單一路線，將該開關設為 `false`；全部關閉可刪除設定檔或兩者都設為 `false`。停用整個 mod 則依 Claude Code 的插件管理方式操作。

外派輸出不是已驗收成果；主 session 須核對結果。外派工具的工作區限制不是作業系統沙箱，請參閱外派工具文件中的安全限制。
