#!/bin/bash
# 排程二：月初決策掃描 + 修正 log 月審 + 分歧回驗 + 減法清單（每月 1 日 09:00）（cron 版；prompt 與 _schedules/排程範本.md 相同，改一邊要同步改另一邊）
# 【分歧回驗】【減法清單】兩段依作者私庫排程的文件描述重寫，不是原文；作者那邊的排程原文沒有一起發佈。
set -euo pipefail

VAULT_DIR="${VAULT_DIR:-/path/to/your-knowledge-base}"   # 改成你 cron 主機上的實際路徑
LOG_DIR="$VAULT_DIR/_schedules/logs"
mkdir -p "$LOG_DIR"

cd "$VAULT_DIR"

claude -p "你是知識庫的決策掃描員。工作目錄：$VAULT_DIR

先讀 CLAUDE.md、DECISIONS.md、TASKS.md（讀到停讀邊界即可），然後執行：

【DECISIONS 月掃】
1. 更新「上次月掃 / 下次月掃」日期
2. 「近期已決」：超過 30 天的條目移除（確認對應決策案例已存在 03-決策案例庫/，不存在則列入回報）
3. 「決策中（醞釀型）」：比對近一個月的會議記錄與週記，「等的信號」出現了嗎？出現的標注「⚠️ 信號已到，待決」
4. 「待決（擱置型）」：截止訊號已過或 30 天內到期的標注提醒
5. 「結構性問題」：逐條檢查前提在當下還成立嗎？有變化的標注，附「繼續／修正／放棄」建議與證據

【決策回驗】
1. 「決策回驗總覽」中決定日超過 30 天但回驗結果空白的案例：打開對應案例檔，從會議記錄、週記、CHANGELOG 找實際結果的證據
2. 找得到 → 填一行摘要草稿（標「待確認」）；找不到 → 列入回報請我口頭補
3. 回驗結果與當初判斷有落差的案例特別標出——這是方法論升級的素材

【修正 log 月審】
1. 讀 10-操作手冊/修正log/ 上個月的 YYYY-MM_修正log.md（沒有這個檔就回報「上月無修正事件」）
2. 同類事件出現 2 次以上 → 起草一段補進 10-操作手冊/已知陷阱.md（標「待確認」）
3. 跨月反覆出現 → 起草 CLAUDE.md 修改提案，只列在回報裡，不改 CLAUDE.md
4. 其餘事件狀態填「不升級」＋一句理由

【分歧回驗】（有裝 _hooks/prediction_seal 才做；沒有 99-memory/預測封存/seals.jsonl 就回報「未啟用預測封存」並跳過）
1. 跑 python -I -X utf8 _hooks/prediction_seal/prediction_seal.py verify，雜湊鏈不完整就列入回報
2. 跑 python -I -X utf8 _hooks/prediction_seal/prediction_seal.py split --min-days 14，取得「我沒照分身推薦、還沒記誰對」的題與文字回覆
3. 每一題分歧：從會議記錄、週記、CHANGELOG、決策案例找結果的證據，起草「結果是什麼、誰對（使用者／模型／都不是）」並附出處，標「待確認」；結果還看不到的列「下月再看」
4. 列成勾選清單給我，不要自己記 outcome。我確認後才用 prediction_seal.py outcome --id 編號 --winner 使用者|模型|都不是 --note 出處 記下；我沒確認的不算進統計
5. 文字回覆（我沒選列出的選項）：逐則分成「反對／改題」「同意」「無關」，列在回報讓我抽查，不改封存檔

【減法清單】
1. 列出庫裡與本機在用的機制：排程（_schedules/ 與你實際掛的排程）、_hooks/、_mods/、scripts/（若有）、_skills/ 的 skill
2. 每一項查兩件事：最後一次被用到的證據（CHANGELOG、_schedules/logs/、git log、~/.claude/mod-errors/、修正 log 的引用）；當初寫下的停損條件（該項 README、提案或 CHANGELOG），現在成立了沒
3. 符合任一條就列「建議刪除」：一次性且已跑完的排程；停用超過 30 天的排程；沒有任何檔案引用、30 天沒改的腳本；30 天沒被用過的 skill；停損條件已成立的機制。每項附證據與刪掉的影響，最多 10 項，超過的挑證據最強的 10 項
4. 寫成 02-日常運作/減法清單/YYYY-MM_減法清單.md，每項一個 - [ ] 勾選框。只列不刪：我勾了才刪；刪之前先把要刪的檔複製到 _backup/減法_YYYY-MM-DD/，刪完在 CHANGELOG 記一行

【完成後】
CHANGELOG.md 頂部補一行。
輸出回報：決策狀態總覽、信號已到待決清單、回驗完成與待補清單、判斷落差（若有）、修正 log 月審結果與 CLAUDE.md 提案（若有）、分歧回驗勾選清單與文字回覆分類、減法清單（建議刪除幾項、檔名）。

原則：狀態標記直接做；回驗結論與規則提案一律標「待確認」，不擅自定論。"   --dangerously-skip-permissions   >> "$LOG_DIR/monthly-decision-scan_$(date +%F).log" 2>&1
