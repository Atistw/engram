# Engram — Antigravity 規則入口

本檔為 Google Antigravity（以及 Codex 等支援 `AGENTS.md` 的代理）自動載入入口；所有正式規則與治理規範以根目錄 `CLAUDE.md` 為**單一真相源**，不維護兩套規則。

## 開場必讀順序

1. **`CLAUDE.md`**：硬閘門（出處分級、證據、人事阻尼、外送外部模型、大決策）與日常工作規則（入庫、分身做法、模型檔次、派工、寫回、完成前驗收、被更正時、不覆述）。
2. **`HOME.md`**：知識庫定位、目標與各資料夾導航。
3. **`TASKS.md`**：讀到 `停讀邊界` 註解為止；僅在任務命中特定專案時才往下展開對應明細。
4. **`99-memory/user_工作訴求.md`**：<使用者> 判斷方案基準與協作習慣（由 SessionStart hook 自動注入）。

## Claude Code × Antigravity 雙軌治理原則

- **單一邏輯來源**：核心判斷規則（紅線、白話與反證檢查、原題複述、熔斷、預測封存、模式規則）全部保留在 `_hooks/` 與 `scripts/`，`.agents/hooks/` 下僅放薄轉接層（adapter）負責轉換 Antigravity camelCase 事件格式。
- **跨端契約驗證**：`scripts/test_dual_governance_contract.py` 與 `scripts/governance_contract_cases.json` 驗證 Claude Code 與 Antigravity 兩端對同一批測資產出一致裁決，避免兩套環境越跑越分叉。
- **互不干擾**：Antigravity 專案級 hook 獨立掛載於 `.agents/hooks.json`，不覆寫 `~/.claude/` 既有設定。
