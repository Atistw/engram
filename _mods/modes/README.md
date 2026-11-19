# modes

## 安裝

把本資料夾複製至 `~/.claude/mods/modes`，在 `~/.claude/settings.json` 的 `env.CLAUDE_CODE_PLUGIN_DIRS` 加入該路徑，開啟新 session。

## 切換

輸入「溝通：選擇題」、「工作：借鏡」、「工作：關」，或輸入「模式」／`/mode` 開窗格切換。溝通槽跨 session 記住，工作流只在本 session 生效。

- 選擇題：一次一題，推薦優先，守門題不代決。
- 先提案：改動前先提草稿等核可。
- 借鏡：依 `_skills/framework-adoption-gate/SKILL.md` 調研審視後再決定建置。
- 對上文件：初稿、自審、修正、交出。
- 收尾交接：記錄驗證、未完成與下一步，列出不隨庫同步的設定。
- 潤稿：保留論點與語氣，只改必要處。

## 從 choice-mode 升級

移除原 choice-mode 的插件路徑並安裝 modes，避免規則重複附加；新插件的狀態不會自動沿用，請重新選擇溝通模式。

選擇題模式每輪讀取 `~/.claude/choice-mode.json` 的 `probs`：`show` 在選項後顯示機率；`hidden`（也可寫 `hide`）將機率放在回覆末尾的 HTML 註解（作者實測 Claude 桌面 app 會顯示註解，藏不住）；`off` 不附機率規則。設定檔讀不到、格式錯誤或值不認得時，預設為 `show`。
