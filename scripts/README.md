---
tags: [腳本, 健康檢查, 選用]
updated: 2026-11-01
status: active
related: ["[[_schedules/排程範本]]", "[[10-操作手冊/已知陷阱]]"]
---

# scripts：壞了看得見的健康與對帳腳本（選用）

> **一句話定位**：Python 腳本，純標準函式庫、不連網。每週五庫管家排程（`_schedules/friday-lint.sh`）會依序呼叫它們；你也可以自己跑。除 `lint_streak.py` 會更新一個狀態檔、`state_reconcile.py` 帶 `--json` 或 `--out` 時會寫報告檔外，全部只讀。

知識庫根目錄＝本資料夾的上一層；要指到別處，設環境變數 `ENGRAM_VAULT`。一律用 `python -I -X utf8 scripts/<腳本>` 跑（Windows 預設編碼會在輸出中文時當機）。

| 腳本 | 做什麼 | 怎麼看輸出 | friday-lint 步驟 |
|---|---|---|---|
| `hook_health.py` | 掃 `~/.claude/projects/` 對話紀錄裡的 hook 報錯，加上 `~/.claude/mod-errors/` 裡 `_mods` 寫的錯誤檔 | 第一行是報錯筆數；每個報錯的腳本或 mod 一行，附筆數與起訖日。exit 0＝沒報錯、1＝有、2＝參數錯 | 第 8 步 |
| `lint_streak.py`（連同 `pending_oldest.py`） | 跑 `vault-check.sh`，記每個 FAIL 項第一次出現的日期，距首次 7 天以上標「⚠️ 升級」；狀態存在 `10-操作手冊/lint_streak.json`。`pending_oldest.py` 印一行 TASKS 指標：系統待拍板最舊的幾條，加上庫檢查沒過 2 週以上的項數 | 「新」是這次剛出現，「⚠️ 升級」是連 2 週以上，「已解」是上次有這次沒了。exit 0＝全過、1＝有 FAIL、2＝vault-check 跑不起來（需要 bash 與 gawk） | 第 4 步（`pending_oldest` 在第 6 步） |
| `state_reconcile.py`（連同 `state_reconcile_brief.md`） | 找「庫裡寫著未修／未驗／待你，但 CHANGELOG 後來已經處理」的過時狀態；另查否決題目回流、日期已過仍寫預計。`--json` 輸出候選，交給模型照 brief 逐筆判讀 | 報告分「候選過時」「否決題目回流」「日期已過」「略過」。**「略過」列的是這次沒掃到的來源（缺檔），不是沒問題**。exit 1＝有候選 | 第 6 步 |
| `skill_drift.py` | 比對 Claude **桌面 app** 的雲端 skill 快取與 `_skills/` 正本 | 每個 skill 一行「一致」或「不同」（內容不同／雲端缺／正本缺）。找不到快取 exit 2 並印出找過哪些位置 | 第 9 步 |

## 第一次用

1. 先跑 `python -I -X utf8 scripts/test_<名稱>.py` 確認這台機器跑得動（測試用暫存目錄，不碰你的檔案；`test_lint_streak.py` 沒有 bash 或 awk 時會說明並略過）。
2. `hook_health.py` 建議先加 `--days 30` 跑一次。對話紀錄的欄位是依 Claude Code 目前的格式讀的，官方改格式時會漏報；0 筆不一定代表沒壞。
3. `state_reconcile.py` 缺的來源不會報錯而是跳過。要讓它有東西可對：開始用 `99-memory/否決題目.md`、`02-日常運作/待辦追蹤/系統待拍板.md`（兩個範本已附，照裡面說明填），並照 `10-操作手冊/修正log/` 範本記修正 log。

## 已知限制

- `skill_drift.py` 只適用桌面 app；快取路徑在 Windows 上驗過，macOS 與另一種 Windows 安裝位置是推測，找不到請用 `--cache`。剛上傳 skill、還沒開新 session，會誤報落後。
- `state_reconcile.py` 靠關鍵字比對，抽不到關鍵字就比對不到；候選要人或模型讀原文判斷。
- 這些腳本只抓「會報錯」或「有留下痕跡」的故障，不報錯但沒效果的抓不到。
