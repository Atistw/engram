---
tags: [Antigravity, 雙軌治理, hook, 選用]
updated: 2026-12-11
status: active
related: ["[[AGENTS]]", "[[CLAUDE]]", "[[_hooks/README]]"]
---

# .agents：Antigravity 2.0 雙軌治理轉接層（選用）

> **一句話定位**：讓同一個知識庫同時支援 Claude Code 與 Google Antigravity，兩端共用 `_hooks/` 核心邏輯與 `CLAUDE.md` 單一真相源，透過薄轉接層（adapter）與跨端契約測試防止規則漂移。

## 目錄結構

| 路徑 | 作用 |
|---|---|
| `AGENTS.md`（庫根） | Antigravity 自動載入入口，指向 `CLAUDE.md` |
| `.agents/hooks.json` | Antigravity 專案級 hook 註冊檔（自動生效，不影響 `~/.claude/`） |
| `.agents/hooks/` | 薄轉接層，將 Antigravity camelCase payload 轉給 `_hooks/` 與 `scripts/` 核心邏輯 |
| `scripts/governance_contract_cases.json` | 兩端共用的黑盒契約測資 |
| `scripts/test_dual_governance_contract.py` | 驗證 Claude Code 與 Antigravity 裁決一致的自動化契約測試 |

## 啟用方式

1. 用 Antigravity 開啟知識庫資料夾，`.agents/hooks.json` 與根目錄 `AGENTS.md` 會自動被讀取。
2. 執行跨端契約測試與轉接層單元測試，確認本機 Python 環境可用：
   ```bash
   python -X utf8 -m unittest discover -s .agents/hooks -p "test_*.py"
   python -X utf8 -m unittest scripts/test_dual_governance_contract.py
   ```
3. 若想把個人常用 skill 掛進 Antigravity，將 `_skills/` 內需要的資料夾複製到 `.agents/skills/` 即可。
