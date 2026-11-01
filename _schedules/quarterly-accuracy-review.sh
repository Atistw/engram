#!/bin/bash
# 排程五：分身準度季審（每季第一個月 5 日 09:00，也就是 1、4、7、10 月）（cron 版；prompt 與 _schedules/排程範本.md 相同，改一邊要同步改另一邊）
# 依作者私庫季審排程的文件描述重寫，不是原文。需要先裝 _hooks/prediction_seal；沒有封存資料就只回報不做。
# 權限：不用 --dangerously-skip-permissions，只開讀檔、寫檔與 prediction_seal.py 這支腳本。
set -euo pipefail

VAULT_DIR="${VAULT_DIR:-/path/to/your-knowledge-base}"   # 改成你 cron 主機上的實際路徑
LOG_DIR="$VAULT_DIR/_schedules/logs"
mkdir -p "$LOG_DIR"

cd "$VAULT_DIR"

claude -p "你是知識庫的分身準度審查員。工作目錄：$VAULT_DIR

先讀 CLAUDE.md（「分身做法」與「大決策」兩條）、docs/分身做法.md。沒有 99-memory/預測封存/seals.jsonl 就回報「未啟用預測封存」並結束。

【準備】
1. 跑 python -I -X utf8 _hooks/prediction_seal/prediction_seal.py verify，雜湊鏈不完整就停下，只回報哪一行壞了
2. 跑 python -I -X utf8 _hooks/prediction_seal/prediction_seal.py report，以下各項以這份輸出為準；讀 02-日常運作/分身準度季審/ 上一季的檔（若有）做對照
3. 已回覆、附機率的題目合計不到 30 題：每項照列數字，但結論一律寫「樣本不足，只列不判」

【一、機率準度】
1. 照報表的 0～30%、30～60%、60～90%、90% 以上四組，列「說的平均機率」與「實際發生比例」
2. 某組實際比說的低很多：分身高估自己懂我；高很多：低估。差距超過 15 個百分點的組標出來（門檻是起點，不是量過的）
3. 「其他」那一項單獨看：說得低、我卻常用文字跳出，代表分身低估我不照劇本走

【二、跳出選項比例】
1. 照報表「沒選列出的選項」逐週、逐類別列比例，和上一季比
2. 某類別比例往下走＝分身在這類事上越來越懂我；往上走或持平偏高，列出那一類最近 3 則文字回覆的原話

【三、代做被推翻】
1. 列代做幾題、事後推翻幾題，照類別拆
2. 某類別推翻 2 題以上，或推翻比例超過三分之一：起草「這類事不再代做」的建議，標「待確認」
3. 守門題出現代做：一律列為事故，附題目編號

【四、附和偵測】
1. 報表若出現「連續 20 題猜的都等於建議」：列出來，抽 5 題看當時猜的是否真的和推薦相同
2. 看「附反對理由」與「寫沒找到」各占幾成：幾乎每題都有反對理由＝可能在湊，抽 5 則對出處；幾乎每題都「沒找到」且猜的都等於推薦＝可能只在附和

【五、分歧回驗累計】
1. 照報表列「我沒照建議」的題數，以及事後我對、模型對、都不是、未回驗各幾題
2. 某類別確認過的分歧累計 5 題以上：我對的超過三分之二，建議分身在這類事少反對；模型對的超過三分之二，提醒我這類事常被結果推翻（門檻是推測，標「待確認」）

【完成後】
1. 產出 02-日常運作/分身準度季審/YYYY-QN.md（季別照執行當天的上一季），五節照上面順序，每個數字附報表原句
2. CHANGELOG.md 頂部補一行：「YYYY-MM-DD 分身準度季審 YYYY-QN：已回覆 N 題，標出 M 項」

輸出回報：樣本數、五節各一句結論、需要我決定的事（若有）。
原則：只產審查檔與建議；不改 CLAUDE.md、不改 _hooks/prediction_seal/config.json、不改封存檔；所有建議標「待確認」。" \
  --permission-mode acceptEdits \
  --allowedTools "Read,Grep,Glob,Edit,Write,Bash(python -I -X utf8 _hooks/prediction_seal/prediction_seal.py:*)" \
  >> "$LOG_DIR/quarterly-accuracy-review_$(date +%F).log" 2>&1
