#!/bin/bash
# 排程一：週五庫管家 + 週報（每週五 16:00）（cron 版；prompt 與 _schedules/排程範本.md 相同，改一邊要同步改另一邊）
# 第 4 步的 lint_streak 串接，與第 6～9 步（狀態對帳、排程對帳、hook 與 mod 報錯、雲端 skill 落後）是依作者私庫排程的文件描述重寫，不是原文。
# 這幾步呼叫的腳本在 scripts/（見 scripts/README.md）；腳本不存在時 prompt 會讓 agent 跳過該步。
set -euo pipefail

VAULT_DIR="${VAULT_DIR:-/path/to/your-knowledge-base}"   # 改成你 cron 主機上的實際路徑
LOG_DIR="$VAULT_DIR/_schedules/logs"
mkdir -p "$LOG_DIR"

cd "$VAULT_DIR"

claude -p "你是知識庫的庫管家。工作目錄：$VAULT_DIR

先讀 CLAUDE.md、schema.md，再讀 TASKS.md 全文，然後執行兩段工作：

【第一段：庫衛生清理】
1. TASKS.md：
   - frontmatter updated 改為今天
   - 「📅 近期日程」：刪過期列；TASKS 或 DECISIONS 有新死線就補進來
   - 🎯／🗓／👀 裡 \`(更新 MM-DD)\` 超過 21 天的條目：原文搬到「🟡 待確認還活著」，尾端加〔移入 MM-DD〕
   - 🟡 裡移入超過 14 天、期間沒被點名要留的條目：刪除，CHANGELOG 記一行「結案（未點名）：…」
   - 還留著 [x] 的條目：刪掉並在 CHANGELOG 記一行完成
   - 👀 我在追：期限已到或本週到期的承諾加 ⚠️
   - 🎯 超過 8 條：不刪，列入回報
2. HOME.md：本週新增的檔案是否已入導覽，缺的補上
3. 99-memory/MEMORY.md：索引與實際檔案比對，缺漏補索引
4. 跑 bash 10-操作手冊/vault-check.sh，FAIL 項列入回報（只列不改）。再跑 python -I -X utf8 scripts/lint_streak.py（沒有這支腳本就跳過）：標「⚠️ 升級」的項目（同一個 FAIL 距首次出現已第 2 週以上）列在回報最前面，並寫進 02-日常運作/待辦追蹤/系統待拍板.md 的「四、每週五腳本自動改寫」段（覆蓋該段，不累積；檔案不存在就只列在回報）。這支腳本會更新 10-操作手冊/lint_streak.json，那是它唯一會寫的檔
5. 一致性掃描：發現 status 標記矛盾（舊版 active、新版 draft）只記錄不擅自改，列入回報
6. 狀態對帳：跑 python -I -X utf8 scripts/state_reconcile.py --json _schedules/logs/state_reconcile.json（沒有這支腳本就跳過）。有候選（exit 1）時，讀 scripts/state_reconcile_brief.md，照裡面的規則逐筆判讀那份 JSON；判成「過時」或「部分過時」的，在回報列「位置｜原本寫什麼｜CHANGELOG 哪一行已處理」，並在該條目尾端補註〔週五對帳 MM-DD：疑似已處理，待確認〕，只補註，不刪不改條目原文。報告裡的「否決題目回流」「日期已過仍寫預計」兩節也原樣列進回報。報告的「略過」一節列出的來源，在回報裡寫成「未檢查」，不要寫成「無問題」。再跑 python -I -X utf8 scripts/pending_oldest.py：TASKS.md 若已有以「- 已搬到 [[02-日常運作/待辦追蹤/系統待拍板]]」開頭的指標行，就用輸出取代它；沒有就只把輸出貼進回報
7. 排程對帳：列出過去 7 天每個排程的每次執行，每次執行要對到一個產出。有 scheduled-tasks 工具（list_scheduled_tasks、list_task_runs）就用它們列；用系統 cron 的，以 _schedules/*.sh 的清單當應有的排程，以 _schedules/logs/ 裡「排程名_YYYY-MM-DD.log」的日期與檔案大小當執行紀錄。產出的判準：CHANGELOG.md 有含該排程名或標題、日期相符的一行，或該排程指定的檔當天有 git 修改（週報看 02-日常運作/週報/、季審看 02-日常運作/分身準度季審/）。對不上的，回報列「排程名｜執行時間｜跑多久（查得到才寫）｜缺什麼」，並在 02-日常運作/待辦追蹤/系統待拍板.md 的「二、要你動手」加一條「重跑或改期」（檔案不存在就只列在回報）。一次性排程對不上時標 ⚠️。這一步只回報，不重跑排程、不改排程
8. hook 與 mod 報錯：跑 python -I -X utf8 scripts/hook_health.py --days 7（沒有這支腳本就跳過）。exit 1 時，把輸出裡每個報錯的 hook 腳本或 mod 列一行進回報，並在系統待拍板「一、要你決定」加一題「某某報錯 N 筆（起訖日），修還是停用？」，格式照該檔開頭的規則。exit 0 時回報「七天內無報錯」，並註明這只涵蓋對話紀錄裡的 hook 報錯與有寫錯誤檔的 mod。exit 2 是腳本自己出錯，照實列出
9. 雲端 skill 落後（只適用 Claude 桌面 app；不用桌面 app 就跳過並回報「略過」）：跑 python -I -X utf8 scripts/skill_drift.py。exit 1 時，把「不同」與「雲端沒有」的 skill 寫進系統待拍板「四、每週五腳本自動改寫」段（覆蓋該段）；exit 2（找不到快取）把原因列進回報，不當成失敗。這一步只回報，不上傳、不改 skill

【第二段：週報草稿】
1. 讀 02-日常運作/raw/ 本週週記（YYYY-WXX_週記.md，ISO 週數）
2. 對照本週 CHANGELOG 的完成項與 DECISIONS.md 本週變動
3. 產出 02-日常運作/週報/YYYY-WXX_週報.md（參考既有週報格式；已存在則更新）

【完成後】
CHANGELOG.md 頂部補一行維護摘要（搬了幾條到 🟡、結案幾條、vault-check 結果、連兩週沒過幾項、排程對帳缺幾筆、hook 與 mod 報錯幾筆、skill 落後幾個）。
輸出回報：清了什麼、週報重點三行、需要我判斷的事項（若有）。回報「已清理」時寫出檢查了哪些區塊。

原則：機械性清理直接做；涉及判斷的只標記回報，不擅自改。第 6～9 步只回報與標記，不重跑排程、不修 hook、不上傳 skill。"   --dangerously-skip-permissions   >> "$LOG_DIR/friday-lint_$(date +%F).log" 2>&1
