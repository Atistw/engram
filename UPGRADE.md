---
tags: [升級指南]
updated: 2026-12-11
version: v2.4.0→v2.5.0
status: active
---

> **一句話定位**：已在用舊版 Engram 的人，照這份指南升級，不用重新複製整個資料夾、不會丟掉你自己填的內容。

# 升級指南：v2.4.0 → v2.5.0（2026-12-11）

這一版聚焦三件事：**Antigravity × Claude Code 雙端協同**（有鑑於近期 Gemini Neon 的亮眼表現與 Antigravity 迭代至穩定可用，以 `CLAUDE.md` 為單一真相源、透過 `AGENTS.md` 與 `.agents/hooks/` 薄轉接層共用核心規則並附跨端契約測試）、**分身選擇題新制**（拿掉猜機率，改寫效益／代價＋有出處的反證，並修正對帳）、以及**防漂移／紅線／IDE 更新偵測**。全部選用。

## v2.5.0 改了什麼

| 變更 | 為什麼 | 你要做什麼 |
|------|--------|-----------|
| 新增 `AGENTS.md`、`.agents/hooks.json`、`.agents/hooks/` 與 `scripts/test_dual_governance_contract.py` | 同時使用 Antigravity 與 Claude Code 時避免維護兩套規則、防止兩端行為漂移 | 用 Antigravity 開啟知識庫即自動載入；跑 `test_dual_governance_contract.py` 確認兩端一致 |
| `CLAUDE.md`、`docs/分身做法.md`、`_mods/modes`、`_hooks/prediction_seal/`：拿掉選項猜機率（預設 `probs: "off"`），改寫每個選項的效益、代價與「反證：」行；選擇題只在需要拍板時出現；修正對帳（認選項文字、多選、追問略過） | 實測發現把「其他」壓 50% 變文字遊戲，且舊對帳把按鈕文字與追問都算錯 | 換新版 `CLAUDE.md`「分身做法」條文，覆蓋 `_hooks/prediction_seal/` 與 `_mods/modes` |
| 新增三支 hook：`plan_quote_gate.py`（原題逐字節錄）、`circuit_breaker.py`（連 2 次推翻／擋回自動熔斷）、`redline_guard.py`（未信任雲端 API／全域記憶／治理檔紅線）；新增共用模式規則 `modes_rules.json` | 防止模型偷換原題與無限重試，並把紅線從純文字改成機械攔截 | 依 `_hooks/README.md` 挑要的註冊 |
| 減摩擦修補：`readability_gate.py` 支援本機查證放行、反證出處檢查、子代理與背景通知不再當新一輪誤攔；`dispatch_model_gate.py` 遇讀網頁助手自動補降檔模型；`vault-guards` 修 Windows `/d/` 與相對路徑；`style_nudge.sh` 瘦身 | 修掉 v2.4.0 在實戰中會誤擋正常操作的幾個痛點 | 覆蓋對應 hook 與 mod，重開 session |
| 新增 IDE 更新偵測與舊改新對照卡：`scripts/ide_update_brief.py`、`scripts/ide_habit_count.py`、`99-memory/ide_capabilities_delta.md`，串接進 `session_brief.sh` 與 `.agents/hooks/session_brief_agy.py` | 工具版本更新後模型常沿用舊習慣；平常 0 用量，更新時才提醒並限期 7 天退場 | 複製上述檔案，覆蓋 `session_brief.sh` |
| 新增 `_mods/dispatch-board`（跨 session 派工看板）與兩支通用技能 `_skills/decision-triage`、`_skills/report-coauthor` | 跨視窗追蹤子代理進度；補齊決策前篩與重要報告三步共筆流程 | 挑需要的安裝 |

---

# 升級指南：v2.3.0 → v2.4.0（2026-11-19）

這一版補上三件事：**治理**（依據行、驗收時點、外送信任清單、派工）、**選用的外派機制**（把機械活整段交給 GPT 或 Google Antigravity），以及**五支新 hook**。全部選用；不想用的話，把 `README.md` 換成新版就好。

## v2.4.0 改了什麼

| 變更 | 為什麼 | 你要做什麼 |
|------|--------|-----------|
| `CLAUDE.md`「證據」補：說做不到前先搜；給推薦或說做不到時結尾加「依據：…」行，沒查就寫「憑記憶，沒查」且不推薦；對話裡驗證範圍縮成一行「沒驗：…」；交你跑的腳本先說有沒有實跑過 | 模型常憑記憶說「沒有現成的」；長篇驗證範圍讓回覆難讀 | 把新版「證據」那條整段換進你的 `CLAUDE.md` |
| `CLAUDE.md`「外送外部模型」：可列自己的信任清單，清單內免去識別；本機開源模型不算外送 | 作者實際只對自己訂閱、信任的廠商放寬，其他照舊 | 想放寬就填清單；不填就跟舊版一樣全部去識別 |
| `CLAUDE.md` 新增「派工」「外派主執行」兩條（選用）；「完成前驗收」改成只在幾個時點派一次，新增 `10-操作手冊/verifier分級.md`、`10-操作手冊/外派執行者守則.md` | 貴模型被雜事吃掉額度；每改一版就驗一次太貴；外派成果只看執行者自測會漏 | 用 Claude Code 又想省額度，補「派工」；裝了 `_delegate/` 才補「外派主執行」；有 verifier 子代理就換新版「完成前驗收」並複製兩份手冊 |
| 新增 hook（選用）：`model_tier_nudge.py`、`idle_guard.py`、`dispatch_model_gate.py`、`intake_effort_nudge.py`、`readability_gate.py`；附 `tier_words.example.json`、`readability_allow.txt` | 「要模型自覺」的規則反覆漏，改成機器提醒或擋（見 `已知陷阱` 第 11 段） | 照 `_hooks/README.md` 挑要的註冊；用 `model_tier_nudge` 先把詞表範例複製成 `tier_words.json` 填人名 |
| `style_nudge.sh`：✂️ 行改成「開頭三句內講完結論、差別、要你做什麼」，🎯 行加第二項「派工：…」；`correction_stamp.py`：檔位追蹤檔不是本 session 或最後一筆是子代理寫的，就寫「未知」 | 開頭三句最影響讀不讀得下去；以前會抄到別的 session 或子代理的檔位 | 已裝的人覆蓋檔案，開新 session |
| 新增 `_delegate/`（gpt-delegate、agy-delegate）與 `_mods/usage-band`（選用） | 主模型只做判斷，能寫出驗收線的機械活整段外派，額度夠才派 | 先看 `_delegate/README.md` 的前提（node 20 以上；GPT 要 Pi 登入 ChatGPT 訂閱；agy 要裝 Antigravity CLI 並登入）。`usage-band` 沒有 `~/.claude/usage-band.json` 時只顯示 Claude 用量，不註冊外派工具 |
| `_mods/choice-mode` 換成 `_mods/modes` | 多了「先提案」溝通模式與四種工作流（借鏡、對上文件、收尾交接、潤稿），切換方式打字就好 | 從 `CLAUDE_CODE_PLUGIN_DIRS` 移掉 choice-mode、加 modes，開新 session；設定檔仍是 `~/.claude/choice-mode.json`，不用改 |
| 機率「隱藏」模式：作者實測 Claude 桌面 app 會把 HTML 註解顯示出來 | 原本寫「沒驗證」 | 用 `hidden` 的人在桌面 app 改 `off` |
| `_mods/vault-guards`：拿掉 python 指令補 UTF-8 的改寫 | 改寫會讓測試過、真實 hook 環境卻壞，自動模式也會退回重送 | 在 `~/.claude/settings.json` 的 `env` 加 `"PYTHONUTF8": "1"`，再覆蓋新版 mod |
| `_mods/effort-tier`、`cache-keepalive`、`todo-pane` 更新 | 與作者環境同步；effort-tier 可讀 `ENGRAM_TIER_WORDS` 指的詞表，跟 hook 共用 | 覆蓋新版資料夾，開新 session |
| `已知陷阱` 新增第 10、11 段 | 外派自測全綠就採用；要模型自覺的規則會漏 | 不用動 |

## 驗證

- hook：`_hooks/` 裡逐支 `python -X utf8 -m unittest test_<名稱>`，全過（`test_model_tier_nudge` 1 項略過）。
- 外派工具：`node --test _delegate/gpt-delegate/gpt-delegate.test.mjs`、`node --test _delegate/agy-delegate/*.test.mjs`，0 fail（agy 2 項 symlink 測試在 Windows 會略過）。
- mod：每個資料夾跑 `claude plugin test .`（要支援 mod 的桌面版附的執行檔），0 fail。
- 這一版在 engram 副本上實跑了上面的測試；**engram 版本沒有在真實 session 裡跑過**，外派工具沒有用 engram 版本實際登入外派過，macOS、Linux 沒測。出問題先看 `~/.claude/mod-errors/`（`usage-band` 不寫這裡）。

---

# 升級指南：v2.2.0 → v2.3.0（2026-11-01）

新增「分身」：AI 給選擇題時附推薦與每項機率，預測先封存、事後對帳；另加幾支讓你看得見「哪裡壞了」的腳本與排程步驟。**全部選用**，不想用的話，把 `README.md` 換成新版就好，其他什麼都不用做。

## v2.3.0 改了什麼

| 變更 | 為什麼 | 你要做什麼 |
|------|--------|-----------|
| 新增 `_hooks/prediction_seal/`（選用）：預測封存、對帳、報表、三段開關 | 量分身猜你猜得準不準，而且直接改舊紀錄會被抓到 | 想用再裝：照 `_hooks/prediction_seal/README.md` 註冊三支 hook；庫根可用環境變數 `ENGRAM_VAULT` 指定 |
| 新增 `_mods/choice-mode`（選用）；`CLAUDE.md` 新增一條「分身做法」閘門 | 選擇題的格式（推薦、機率、反對理由有根據才寫、「你決定」才代做、守門題不代做）由 mod 在每輪提醒，閘門是常駐的底線 | 想用分身，把新版 `CLAUDE.md` 裡「分身做法」那一條補進你的 `CLAUDE.md`；mod 照該資料夾 README 安裝 |
| 新增 `scripts/`（選用）：`hook_health.py`、`lint_streak.py`、`pending_oldest.py`、`state_reconcile.py`、`skill_drift.py` | 排程、hook、庫檢查壞了，原本沒人會說 | 週五排程會呼叫它們；想用就連同下一列的排程一起更新 |
| 排程：週五加第 6 到 9 步（狀態對帳、排程對帳、hook 與 mod 報錯、雲端 skill 落後），第 4 步串上「庫檢查連兩週沒過就升級」；月初加分歧回驗與減法清單；新增「分身準度季審」排程 | 同上；分身與減法機制都靠排程定期看 | 重建排程，或把 `_schedules/排程範本.md` 裡新增的步驟貼進你現有的排程 prompt。排程檔裡標「依作者私庫排程的文件描述重寫」的步驟還沒實跑過，第一次跑請看輸出檔 |
| 新增 `_hooks/style_nudge.sh`、`_hooks/session_brief.sh`（選用） | 每輪三行提示；新 session 開場就讀「怎麼跟你工作」那一頁 | 想用再裝；`session_brief` 要先填 `99-memory/user_工作訴求.md` |
| `_hooks/correction_stamp.py` 改成 PostToolUse：只在讀寫修正 log 時提示，且以 UTF-8 讀輸入 | 原本每輪都輸出，多數輪用不上 | 已裝的人把 settings.json 裡的註冊改成 PostToolUse（matcher `Read\|Edit\|Write`），見 `_hooks/README.md` |
| `_mods/effort-tier`、`_mods/todo-pane`、`_mods/vault-guards`：出錯會寫 `~/.claude/mod-errors/`，不再默默放行。`vault-guards` 另加 TASKS 單行上限（`taskLineMax`，預設 500，設 0 關掉）。新增 `_mods/cache-keepalive`（選用，工作時段可設定） | 壞了看得見；TASKS 變長會拖慢每個新對話 | 已裝的人把新版 `hooks/register.tsx` 覆蓋過去，開新 session。你的 TASKS 若有超過 500 字的單行，先拆短或把 `taskLineMax` 設大 |
| 新增範本：`99-memory/user_工作訴求.md`、`99-memory/否決題目.md`、`02-日常運作/待辦追蹤/系統待拍板.md`；`TASKS.md` 加單行字數規則與系統待拍板指標行 | 給上面幾支腳本與 hook 讀 | 想用再填；不想用可不理 |
| `README.md` 重排：開頭先講你會得到什麼，再逐一說明；新增 `docs/分身做法.md` 與架構圖 | 現代人看不完長開場 | 不用動 |

## 驗證

- 有裝預測封存的：`python -I -X utf8 _hooks/prediction_seal/test_prediction_seal.py` 全過。
- 有用 `scripts/` 的：`scripts/` 下每個 `test_*.py` 用 `python -I -X utf8` 跑，全過。
- 有裝 mod 的：每個 mod 資料夾跑 `claude plugin test .`（要支援 mod 的版本），全過。
- `bash 10-操作手冊/vault-check.sh` 仍應全 PASS。
- 這一版的 hook 與排程都是在範本副本上實跑，**真實 session 長期使用還沒驗**；出問題先看 `~/.claude/mod-errors/`。

---

# 升級指南：v2.1.x → v2.2.0（2026-10-22）

小版號：新增幾個選用項目，修正 log 多一欄。知識庫結構、排程、其他閘門都沒改。

## v2.2.0 改了什麼

| 變更 | 為什麼 | 你要做什麼 |
|------|--------|-----------|
| 修正 log 加最後一欄「模型／檔位」；`CLAUDE.md`「被更正時」補一句：記犯錯當下的模型與檔位，不知道寫「檔位未知」 | 月審時才看得出同類錯誤是不是集中在某個模型或低檔位 | 在你的 `CLAUDE.md`「被更正時」那條末尾補同一句；當月修正 log 表頭加一欄（舊列留空即可） |
| 新增 `_hooks/correction_stamp.py`（選用） | 每輪提示當下的模型與檔位，讓上面那欄照抄 | 想用再裝，見 `_hooks/README.md` |
| 新增 `_mods/vault-guards`（選用） | 擋住 CHANGELOG／TASKS 被整檔覆寫（作者的庫同月發生兩次） | 想用再裝，見該資料夾 README；要建 `~/.claude/vault-guards.json` 列出知識庫資料夾名 |
| 新增 `_mods/todo-pane`（選用） | 在側邊窗格看 TASKS | 想用再裝 |
| `_mods/effort-tier` 0.3.0：新增「組織決策題」規則（決策問法＋組織對象＋拆合動作） | 部門拆合類問題原本不會被抬到 high | 已裝的人把新版 `hooks/register.tsx` 覆蓋過去，開新 session |
| 新增 `_skills/decision-matrix`、`_skills/framework-adoption-gate`（選用） | 加權評分挑選；導入外部框架前先審 | 想用再打包安裝 |
| `README.md`：拿掉「搭配 fable-harness」段落；「核心理念」第 5 點與常見問題的實測主張改成照實寫（樣本小；拆掉流程提醒後修正紀錄反而變多，也照實寫） | 作者自己的庫已拆掉那套常駐流程；原寫法說過頭 | 不用動 |
| 已知陷阱：刪兩條判例 | 判例來源不適合公開 | 你自己的判例照留 |

## 驗證

- 修正 log：在你的當月檔表頭看到「模型／檔位」欄。
- 有裝 mod 的：每個 mod 資料夾跑 `claude plugin test .`（要支援 mod 的版本），全過。
- `bash 10-操作手冊/vault-check.sh` 仍應全 PASS。

---

# 升級指南：v2.0.0 → v2.1.0（2026-10-20）

小版號：只**新增一個選用項目**，知識庫本身的結構、閘門、排程、skill 都沒改。不想用的話，這一版什麼都不用做。

## v2.1.0 改了什麼

| 變更 | 為什麼 |
|------|--------|
| 新增 `_mods/effort-tier/`（選用）：Claude Code mod，依提問類型自動調整思考檔位，只改 effort，不換模型、不連網；人名與詞用 `~/.claude/effort-tier.rules.json` 自己加 | `CLAUDE.md`「模型檔次（選用）」那條只靠模型記得提醒；這個 mod 在請求送出前直接處理 |
| `README.md`：新增 Step 6.7（選用）、資料夾結構補 `_mods/`、版本徽章 2.1.0 | 讓新使用者找得到 |

## 想用的話（約 10 分鐘）

1. 複製 `_mods/` 資料夾與更新後的 `README.md` 到你的知識庫。
2. 照 `_mods/effort-tier/README.md` 安裝：放到 `~/.claude/mods/effort-tier`、在 `~/.claude/settings.json` 設 `CLAUDE_CODE_PLUGIN_DIRS`、開新 session。
3. 前提：Claude Code 桌面版夠新、支援 mod；用其他模型或 Bedrock／Google Cloud 時改 effort 會讓快取重算，不要用。細節都在該 README。

## 驗證

照 `_mods/effort-tier/README.md` 的「驗證」節：打一句會命中的話，狀態列應出現 `effort medium → high`。知識庫本身的檢查不受影響，`bash 10-操作手冊/vault-check.sh` 仍應全 PASS。

---

# 升級指南：v1.1.0 → v2.0.0（2026-10-14）

若你從 v1.x 升級，**先照本節的步驟做完，再看上面 v2.1.0 的選用項目**。

大版號的原因：TASKS 結構、HOME 的「最近更新」、常駐指示層的位置都變了，排程 prompt 也跟著改。舊排程配新 TASKS 會找不到區塊，所以**第 3、5 步要一起做**。

## v2.0.0 改了什麼

| 變更 | 為什麼 |
|------|--------|
| 新增根目錄 `CLAUDE.md`：常駐閘門（出處分級、證據、人事阻尼、外送外部模型、大決策）＋日常規則（入庫、寫回、被更正時、不覆述） | 舊版把常駐指示寫在 README 的範本框裡，要你自己複製。現在直接給檔案，Claude Code 自動載入。「證據」閘門是新的：沒讀檔就下結論、只驗格式就說「已驗證」，是作者庫裡最常見的真實錯誤 |
| 新增 `10-操作手冊/`：`已知陷阱.md`、`修正log/`、`專名消歧登記表.md`（正本）、`vault-check.sh` | 每條閘門都要對應一個真實事故，改閘門前先讀；AI 被更正就記一列，月掃時同類 2 次以上才長新規則，不預先堆規則 |
| TASKS 改三桶：🎯 我要做（上限 8）／🗓 我要開的會／👀 我在追（一人一行），加「停讀邊界」，以下放 🟡 待確認、🤖 系統維護；刪「已完成」區 | 舊結構會越堆越長。作者的庫一度堆到 258 條未完成、150 多 KB，每個新對話都要吃進去。新規則：21 天沒更新移 🟡，🟡 兩週沒點名就結案，完成就刪並記 CHANGELOG |
| HOME 不再有「最近更新」；CHANGELOG 改成唯一變更軌跡，新條目直接插最上方 | 兩處記同一件事必飄移；HOME 只做導航 |
| `schema.md`：新增 status 三態判準（`draft` 是唯一勿用信號）、版本號小數點規則、原始逐字稿與修正 log 頁面型態 | 舊版 `active`／`draft` 判準模糊，持續在改的文件常被標成 draft，結果 AI 不敢採信 |
| `transcript-intake`：專名「語境讀得通不是正名依據」、多份逐字稿衝突不各自定案、與會者行為紀錄（不打分）、TASKS「先對帳再寫」、選用的盲點四視角、語氣三不、「庫裡沒有的組織事實停下來問」 | 都是作者庫裡實際出過的錯 |
| `vault-weekly-review`：TASKS 膨脹改看 🎯 是否超過 8、殭屍改 21 天、加跑 vault-check、寫回改 CHANGELOG | 對齊新 TASKS 結構 |
| 排程範本 v2：週五庫管家改搬 🟡／結案／跑 vault-check；月掃加修正 log 月審；全部改寫 CHANGELOG。cron 腳本 log 路徑修正（舊版誤寫成 `_starter-kit/_schedules/logs`） | 對齊新結構；修 bug |
| README：核心理念加兩條（閘門要少且從事故長出來、skill 只留一份正本）、Step 4 改指向 `CLAUDE.md` | — |

## 升級步驟（約 30 分鐘）

1. **常駐指示層**：把新版 `CLAUDE.md` 複製到你的知識庫根目錄，照檔頭註解改。你原本貼在 Cowork 偏好設定／`CLAUDE.md`／`AGENTS.md` 的舊版規則（【讀回紀律】【放大器紀律】等）已收進新檔，**用新檔整份取代舊規則，不要兩份並存**。你自己加過的規則，搬進新檔「日常規則」段。
2. **操作手冊**：複製整個 `10-操作手冊/` 資料夾。若你已經在 `_skills/transcript-intake/references/專名消歧登記表.md` 累積了易混組，把內容搬進 `10-操作手冊/專名消歧登記表.md`（正本），`references/` 那份換成新版快照說明。
3. **TASKS 搬家**：先把舊 TASKS.md 另存為 `02-日常運作/TASKS封存/YYYY-MM-DD_TASKS重整.md`，再換成新版 TASKS.md。然後對你的 agent 說：
   > 「照新版 TASKS 三桶規則，把封存檔裡還沒完成的條目分流：我自己要做的進 🎯（最多 8 條）、要開會收斂的進 🗓、等別人交的進 👀 一人一行，其餘全部進 🟡 待確認。每條補 `(更新 MM-DD)`。原文不要刪，最後回報每一桶幾條、總數有沒有對上。」
   對帳：封存檔未完成條數 ＝ 新 TASKS 各桶條數加總（合併成一行的要列出來）。
4. **HOME／CHANGELOG**：把 HOME 的「最近更新」區塊整段搬到 CHANGELOG 最上方，然後刪掉 HOME 那段。換上新版 CHANGELOG 的定位說明（只增不刪、新條目插最上方）。
5. **排程**：刪掉舊的週五庫管家、月初決策掃描、月度體檢排程，照新版 `_schedules/排程範本.md` 重建；用 cron 的換新版 `.sh`。
6. **schema 與 skill**：換上新版 `schema.md`（若你自己加過頁面型態，把那幾列搬回去）；換新版 `_skills/transcript-intake/SKILL.md`、`_skills/vault-weekly-review/SKILL.md`，重新打包安裝。
7. `.gitignore` 補一行 `_schedules/logs/`。

## 驗證（升級完成後跑一次）

在你的知識庫根目錄執行：

```bash
bash 10-操作手冊/vault-check.sh
```

7 項全 PASS、退出碼 0 才算升級完成。常見 FAIL：
- 「TASKS 含停讀邊界標記」→ 第 3 步 TASKS 沒換成新版
- 「決策案例庫全含 author 欄」→ 舊案例沒有 `author` 欄，補上（本人寫的填本人，AI 起草的填模型名）
- 「部署版 skill 未落後正本」→ 第 6 步改了 `_skills/` 但沒重新安裝

另外確認舊結構已清乾淨（三條都應該沒有輸出）：

```bash
grep -n "最近更新" HOME.md
grep -n "近期已完成" TASKS.md
grep -rn "HOME.md 最近更新" _schedules/
```

---

# 升級指南：v1.0.0 → v1.1.0（2026-07-24，歷史）

## v1.1.0 改了什麼

| 變更 | 為什麼 |
|------|--------|
| `_skills/transcript-intake/SKILL.md` 步驟0.5：人名消歧 → 專名消歧 | 涵蓋範圍擴大到客戶名、產品名——這兩類沒有名冊擋，寫錯字會安靜污染整條產品線的檢索與後續寫回，比人名誤植更難察覺 |
| 新增「完成準則」：每個待查實體都要結案，無漏 | 原本沒有收斂條件，容易漏查一半就當作跑完了 |
| 新增 `_skills/transcript-intake/references/專名消歧登記表.md` | 具體易混組會隨時間累積，不該塞進 SKILL.md 主幹——主幹只放規則，登記表放案例（v2.0.0 起正本改放 `10-操作手冊/`） |
| `README.md`：砍雙語，`README.zh-TW.md` 併入唯一 `README.md` | 資料夾名/schema/skill 檔全中文，維護英文版是個進去就破功的門面承諾 |

升級 v1.1.0 的人直接照上面 v2.0.0 的步驟做即可，v1.1.0 的內容已包含在內。
