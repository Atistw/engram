#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""預測封存：AI 問你做選擇之前，先把它的推薦與「猜你選哪個」封存；你回答後自動對帳，累積分身的準度。

為什麼：分身準不準，平常沒有可用的數字。AI 每次問你選擇題時本來就會標推薦，這本身就是事前預測，
不必另外出題。說明見 docs/分身做法.md；安裝見同資料夾 README.md。

封存（三個 hook 自動做，包裝檔是同資料夾的 pseal_*.py）：
  PostToolUse（matcher mcp__ccd_turn__wrap_up，Claude 桌面 app 專用）：有 ask 和 actions 就封存，推薦＝actions[0]。
  Stop：讀這一輪最後的回覆，找「A：…／B：…」選項行，帶「推薦」字樣的那個當推薦；
        同一輪已有 wrap_up 封存就由文字版取代（文字版選項較完整，使用者多半回字母）。
  UserPromptSubmit：你下一則訊息是單一字母、「方案 B」、或等於某個按鈕的文字，就記成答案；
        回別的就記「文字」，不算命中也不算未中；系統訊息、其他 session 的訊息不算你的回覆。
  只寫 <庫根>/99-memory/預測封存/seals.jsonl（每筆帶前一筆的雜湊，直接改舊紀錄看得出來）。
  任何錯誤都寫 ~/.claude/mod-errors/prediction_seal_<日期>.txt 後放行；UserPromptSubmit 不印字（印出的字會進對話）。
  壞行跳過並記錯、不讓整條停擺；寫入加鎖檔；Stop 的每一步各自包住；
  還沒顯示過的錯誤，下一次 Stop 用 systemMessage 給你看。

查詢（手動，在庫根執行）：
  python -I -X utf8 _hooks/prediction_seal/prediction_seal.py report     依類別列命中率、機率準度、跳出選項比例、未對帳
  python -I -X utf8 _hooks/prediction_seal/prediction_seal.py verify     檢查雜湊鏈有沒有被改
  python -I -X utf8 _hooks/prediction_seal/prediction_seal.py split [--min-days 14]   列你沒照推薦、還沒回驗誰對的題，和文字回覆
  python -I -X utf8 _hooks/prediction_seal/prediction_seal.py seal --q 問題 --opt A=… --opt B=… --rec A [--conf 70] [--cat 人事]
  python -I -X utf8 _hooks/prediction_seal/prediction_seal.py settle --id <id> --answer B [--quote 原話]
  python -I -X utf8 _hooks/prediction_seal/prediction_seal.py outcome --id <id> --winner 使用者|模型|都不是 [--note 出處]
  python -I -X utf8 _hooks/prediction_seal/prediction_seal.py override --id <id> [--answer 字母] [--note 原話]   代做的題你事後推翻
類別由關鍵字自動判（系統／人事／工作），原文都留著，之後可重分。系統題測的不是業務判斷，報表分開算。
限制：只抓得到有標推薦的選擇題；你用自己的話回答（不是字母或按鈕）會記成「文字」，要手動 settle。

機率與反對理由：
  選項後的「約 N%」與「其他 … 約 N%」由 Stop hook 讀進封存（kind=probs），報表列「說的機率 vs 實際」。
  你用文字回＝沒選列出的選項，算「其他」發生；常跳出選項代表思路或掌握的細節不同，比例往下走才代表分身懂這類事。
  回覆寫「沒找到會改變選擇的理由」算合格（kind=noobj），報表列占比。
  開關：同資料夾 config.json 的 probs＝show（顯示，預設）／hidden（寫在 <!-- 猜你選 A=70 其他=30 -->）／off。

守門與代做：
  只有〔守門〕要標（碰到你自己訂的重大決策規則或已知盲點）；其餘記「一般」。
  猜測＝機率最高的字母；回覆裡有「我猜你會選 X」另記一筆 guess；兩樣都沒有＝猜測等於推薦。
  你回「你決定」「懶得看」這類話＝代做：答案記成當時的猜測，結果「代做」；事後推翻用 override 記。
  命中＝你的答案等於猜測；答案和推薦不同＝分歧，結果看得到之後用 outcome 記誰對（你確認才算）。

環境變數（都可省略）：
  ENGRAM_VAULT   庫根目錄；不設就從本腳本位置往上找第一個含 99-memory/ 的資料夾
  PSEAL_STORE    封存檔路徑；PSEAL_ERRDIR 錯誤檔資料夾；PSEAL_CONFIG 設定檔路徑（測試用）
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find_vault():
    """ENGRAM_VAULT 優先；否則從腳本位置往上找含 99-memory/ 的資料夾；找不到回 None（寫入時報錯，不亂建資料夾）。"""
    env = os.environ.get("ENGRAM_VAULT")
    if env:
        return Path(env)
    for p in HERE.parents:
        if (p / "99-memory").is_dir():
            return p
    return None


VAULT = find_vault()
_store = os.environ.get("PSEAL_STORE")
STORE = Path(_store) if _store else (VAULT / "99-memory" / "預測封存" / "seals.jsonl" if VAULT else None)
ERRDIR = Path(os.environ.get("PSEAL_ERRDIR") or Path.home() / ".claude" / "mod-errors")
SHOWN = ERRDIR / "prediction_seal_shown.txt"  # 已用 systemMessage 顯示過的錯誤行數（依錯誤檔名記）
CONFIG = Path(os.environ.get("PSEAL_CONFIG") or HERE / "config.json")
# 字母後可接括號註記：「- **A（推薦）**：…」
OPT = re.compile(r"^\s*(?:[-*]\s*)?\**([A-D])(?:（[^）\n]*）|\([^)\n]*\))?\**\s*[：:.、]\s*(.+?)\**\s*$")
# 「- **A 合併，守門保留（約 60%）（推薦）**：說明」：字母後先接粗體短標題，冒號可有可無
OPT_LABEL = re.compile(r"^\s*[-*]\s*\*\*([A-D])\s+([^*\n]{1,80})\*\*\s*(?:[：:]\s*(.*))?$")
BADSEEN = ERRDIR / "prediction_seal_badlines.txt"  # 已記過的壞行（行號＋內容雜湊），同一行只記一次
SYS_KW = re.compile(r"hook|mod\b|skill|friday-lint|排程|腳本|vault|TASKS|CHANGELOG|佈署|commit|plugin|雲端|護欄|機制|系統")
ROLE = re.compile(r"〔(守門)〕")
GUESS = re.compile(r"我猜你會選\s*\**([A-D])(?![A-Za-z])")
# 人事類關鍵字。PPL_NAMES 預設是空的：想讓提到某些人的題目歸到「人事」，把名字填進這個清單，
# 或寫進 config.json 的 "people": ["王經理", ...]（兩者合併）。名字只在你自己的電腦上比對，不會送出。
PPL_WORDS = ["人事", "接班", "面試", "升遷", "組織", "主管", "人選"]
PPL_NAMES = []
# 「- **A 三件一起改（約 70%）**：…」字母後可以先接選項文字，同一行第一個「約 N%」才算
PROB_LINE = re.compile(r"^\s*(?:[-*]\s*)?\**([A-D])(?![A-Za-z0-9]).*?約\s*(\d{1,3})\s*%")
PROB_OTHER = re.compile(r"^\s*(?:[-*]\s*)?\**其他.*?約\s*(\d{1,3})\s*%")
PROB_HIDDEN = re.compile(r"<!--\s*猜你選\s*(.+?)-->", re.S)
NOOBJ = "沒找到會改變選擇的理由"
# 系統提醒、其他 session 的訊息：不是你打的，不能當成你的回覆
NOISE = re.compile(r"^\s*<|Another Claude session sent a message|SYSTEM NOTIFICATION")
LETTER_WORD = re.compile(r"^(?:方案|選)\s*([A-Da-d])(?![A-Za-z0-9])")
# 「照你推薦」不算代做（那是選推薦，不是選猜測）
DELEGATE = re.compile(r"^\s*(?:你決定|你定吧|你選吧|你選就好|照你猜的|懶得看|你看著辦)")


def now():
    return datetime.now().astimezone()


def read_config():
    try:
        c = json.loads(CONFIG.read_text(encoding="utf-8"))
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def probs_mode():
    """機率開關。設定檔讀不到就用 show。hide 當 hidden 的別名。"""
    m = read_config().get("probs", "show")
    m = "hidden" if m == "hide" else m
    return m if m in ("show", "hidden", "off") else "show"


def ppl_regex():
    extra = read_config().get("people", [])
    names = PPL_NAMES + [x for x in extra if isinstance(x, str) and x.strip()] if isinstance(extra, list) else PPL_NAMES
    return re.compile("|".join(re.escape(w) for w in PPL_WORDS + names))


def log_err(where, msg):
    """錯誤一行一筆、tab 分隔（健康檢查腳本用 tab 切）；記錯本身失敗就放棄。"""
    try:
        ERRDIR.mkdir(parents=True, exist_ok=True)
        with (ERRDIR / f"prediction_seal_{now():%Y-%m-%d}.txt").open("a", encoding="utf-8") as f:
            f.write(f"{now().isoformat(timespec='seconds')}\t{where}\t{msg}".replace("\n", " ") + "\n")
    except Exception:
        pass


def need_store():
    if STORE is None:
        raise RuntimeError("找不到知識庫根目錄（往上找不到 99-memory/），請設環境變數 ENGRAM_VAULT")
    return STORE


def load():
    """壞行跳過並記錯；否則一行寫壞（逾時被殺、同步衝突）就讓之後每次讀都丟例外、封存整條停擺。"""
    if STORE is None or not STORE.is_file():
        return []
    rows, bad = [], []
    for i, l in enumerate(STORE.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not l.strip():
            continue
        try:
            rows.append(json.loads(l))
        except ValueError:
            bad.append(f"{i}:{hashlib.sha256(l.encode('utf-8', 'replace')).hexdigest()[:8]}")
    if bad:
        # 一次 Stop 會呼叫 load 好幾次；壞行不修就每輪重記，會讓警告天天跳、蓋掉真正的新錯誤
        try:
            seen = set(BADSEEN.read_text(encoding="utf-8").split())
        except OSError:
            seen = set()
        new = [b for b in bad if b not in seen]
        if new:
            try:
                ERRDIR.mkdir(parents=True, exist_ok=True)
                with BADSEEN.open("a", encoding="utf-8") as f:
                    f.write("\n".join(new) + "\n")
            except OSError:
                pass
            log_err("load", f"seals.jsonl 第 {'、'.join(b.split(':')[0] for b in new)} 行不是完整 JSON，已跳過；跑 verify 看位置")
    return rows


class Lock:
    """鎖檔防兩個 session 同時追加、寫出同一個 prev（verify 會誤報竄改）。等 3 秒拿不到就照寫並記錯；10 秒以上的舊鎖視為殘留。"""
    def __init__(self):
        self.p = need_store().with_name(STORE.name + ".lock")
        self.fd = None

    def __enter__(self):
        STORE.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        while True:
            try:
                self.fd = os.open(self.p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.p.stat().st_mtime > 10:
                        self.p.unlink()
                        continue
                except OSError:
                    pass
                if time.time() - t0 > 3:
                    log_err("lock", "等鎖逾時 3 秒，照寫")
                    return self
                time.sleep(0.05)

    def __exit__(self, *a):
        if self.fd is not None:
            os.close(self.fd)
            try:
                self.p.unlink()
            except OSError:
                pass


def append(rec):
    with Lock():
        rows = load()
        rec["prev"] = rows[-1]["hash"] if rows else ""
        body = json.dumps({k: v for k, v in rec.items() if k != "hash"}, ensure_ascii=False, sort_keys=True)
        rec["hash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
        # 上一筆若只寫了半行（沒有換行結尾），先補換行，新紀錄才不會黏在殘行後面一起壞掉
        lead = ""
        if STORE.is_file() and STORE.stat().st_size:
            with STORE.open("rb") as f:
                f.seek(-1, 2)
                lead = "" if f.read(1) == b"\n" else "\n"
        with STORE.open("a", encoding="utf-8", newline="\n") as f:
            f.write(lead + json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def state():
    """把 seal／settle／supersede 等紀錄合成每題目前的狀態。"""
    seals = {}
    for r in load():
        if r["kind"] == "seal":
            seals[r["id"]] = dict(r, answer=None, result="open")
            seals[r["id"]].setdefault("guess", r["rec"])
            seals[r["id"]].setdefault("role", "一般")
        elif r["kind"] in ("settle", "supersede", "guess", "outcome", "lint", "probs", "noobj", "obj", "override") and r["id"] in seals:
            s = seals[r["id"]]
            if r["kind"] == "supersede":
                s["result"] = "superseded"
            elif r["kind"] == "guess":
                s["guess"], s["said_guess"] = r["guess"], True
            elif r["kind"] == "probs":
                s["probs"] = r["probs"]
                letters = {k: v for k, v in r["probs"].items() if k != "其他"}
                if letters and not s.get("said_guess"):
                    s["guess"] = max(letters, key=letters.get)
            elif r["kind"] in ("noobj", "obj"):
                s[r["kind"]] = True
            elif r["kind"] == "override":
                s["overridden"], s["override_answer"] = True, r.get("answer")
            elif r["kind"] == "lint":
                s.setdefault("miss", []).extend(r["miss"])
            elif r["kind"] == "outcome":
                s["winner"], s["note"] = r["winner"], r.get("note", "")
            else:
                s["answer"], s["result"], s["quote"] = r.get("answer"), r["result"], r.get("quote", "")
    return seals


def category(text):
    if ppl_regex().search(text):
        return "人事"
    return "系統" if SYS_KW.search(text) else "工作"


def seal(question, options, rec, conf=None, cat=None, source="manual", session="", role=None, guess=None):
    text = question + " " + " ".join(options.values())
    m = ROLE.search(question)
    # 編號加流水號：只用秒數時同一秒兩題會撞號
    return append({"kind": "seal", "id": f"{now():%Y%m%d-%H%M%S}-{len(load())}", "ts": now().isoformat(timespec="seconds"),
                   "session": session, "source": source, "question": question[:300],
                   "options": {k: v[:200] for k, v in options.items()}, "rec": rec, "conf": conf,
                   "cat": cat or category(text), "role": role or (m.group(1) if m else "一般"),
                   "guess": guess or rec})


def settle(sid, answer, quote="", delegated=False):
    s = state().get(sid)
    if not s:
        raise SystemExit(f"找不到 {sid}")
    if delegated:  # 你叫 AI 代做：答案就是它當時的猜測，不算命中也不算未中
        return append({"kind": "settle", "id": sid, "ts": now().isoformat(timespec="seconds"),
                       "answer": s["guess"], "result": "代做", "quote": quote[:80]})
    # 命中看猜測（機率最高的；沒有就看「我猜你會選」，再沒有就等於推薦）；答案和推薦不同另記分歧，報表用
    result = "文字" if answer is None else ("命中" if answer == s["guess"] else "未中")
    return append({"kind": "settle", "id": sid, "ts": now().isoformat(timespec="seconds"),
                   "answer": answer, "result": result, "quote": quote[:80]})


def latest_open(session, within_h=48):
    cut = now() - timedelta(hours=within_h)
    c = [s for s in state().values() if s["result"] == "open" and s.get("session") == session
         and datetime.fromisoformat(s["ts"]) >= cut]
    return max(c, key=lambda s: s["ts"]) if c else None


# ---------- hooks ----------

def hook_post(ev):
    ti = ev.get("tool_input") or {}
    acts = ti.get("actions") or []
    if not ti.get("ask") or not acts:
        return
    opts = {}
    for i, a in enumerate(acts[:4]):
        label = a.get("label") or a.get("action") or ""
        m = re.match(r"^([A-D])\b", label)
        opts[m.group(1) if m else "ABCD"[i]] = (label + "｜" + (a.get("message") or "")).strip("｜")
    seal(ti["ask"], opts, next(iter(opts)), source="wrap_up", session=ev.get("session_id", ""))
    # json.dumps 預設把中文跳脫成純 ASCII：hook 行程的 stdout 在 Windows 可能是系統預設編碼，直接印中文會變亂碼
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                             "additionalContext": role_nudge(ti["ask"])}}))


def role_nudge(ask):
    """wrap_up 問句欄限 100 字、放不下推薦與機率，這裡在模型寫收尾訊息前提醒它把選擇題寫進文字。"""
    m = ROLE.search(ask)
    lines = ["收尾訊息要有：選項 A／B 逐行、推薦排第一並附一句理由；你猜使用者會選的（最高%）跟推薦不同時，另寫「我猜你會選 X」。"]
    mode = probs_mode()
    if mode == "show":
        lines.append("每個選項後附「約 N%」（猜使用者選它的機率），最後加一行「其他（不選這幾個）約 N%」，合計 100。")
    elif mode == "hidden":
        lines.append("機率不顯示給使用者：回覆最後加一行 <!-- 猜你選 A=70 B=10 其他=20 -->，合計 100。")
    lines.append("「最強反對理由」只在有出處或標[臆測]、成立時會改變選擇才寫；沒有就不寫，不要湊。")
    if m:
        lines.append("〔守門〕題：引用使用者自己訂的重大決策規則條款，要使用者明說「動用例外」；不可代做。")
    return chr(10).join(lines)


def last_assistant_text(path):
    p = Path(path)
    if not path or not p.is_file():
        return ""
    with p.open("rb") as f:
        f.seek(max(0, p.stat().st_size - 3_000_000))
        lines = f.read().decode("utf-8", "replace").splitlines()
    texts = []
    for l in reversed(lines):
        try:
            r = json.loads(l)
        except Exception:
            continue
        msg = r.get("message") or {}
        if r.get("type") == "user" and isinstance(msg.get("content"), str):
            break
        if r.get("type") == "user" and any(c.get("type") == "text" for c in msg.get("content") or [] if isinstance(c, dict)):
            break
        if r.get("type") == "assistant":
            for c in reversed(msg.get("content") or []):
                if isinstance(c, dict) and c.get("type") == "text":
                    texts.append(c["text"])
                    break
            if texts:
                break
    return texts[0] if texts else ""


def parse_text_question(text):
    lines = text.splitlines()
    opts, first, rec = {}, None, None
    for i, l in enumerate(lines):
        m = OPT.match(l)
        lm = None if m else OPT_LABEL.match(l)
        if lm and lm.group(1) not in opts:
            opts[lm.group(1)] = (lm.group(2) + ("：" + lm.group(3) if lm.group(3) else "")).strip()
            first = i if first is None else first
            if rec is None and "推薦" in l:
                rec = lm.group(1)
        elif m and m.group(1) not in opts:
            opts[m.group(1)] = m.group(2)
            first = i if first is None else first
            if rec is None and "推薦" in l:
                rec = m.group(1)
    if len(opts) < 2 or rec is None:
        return None
    q = next((lines[j].strip() for j in range(first - 1, -1, -1) if "？" in lines[j] or "?" in lines[j]), "")
    return q, opts, rec


def stop_seal_text(text, sess):
    parsed = parse_text_question(text)
    if not parsed:
        return
    q, opts, rec = parsed
    prev = latest_open(sess, within_h=1)
    if prev and prev["source"] == "wrap_up":
        append({"kind": "supersede", "id": prev["id"], "ts": now().isoformat(timespec="seconds")})
        q = prev["question"]  # 問句以 wrap_up 的 ask 為準；文字版只往上找「？」行，常抓錯
    elif prev and prev["source"] == "text" and prev["options"] == {k: v[:200] for k, v in opts.items()}:
        return
    m = ROLE.search(q) or ROLE.search(text)
    seal(q, opts, rec, source="text", session=sess, role=m.group(1) if m else None)


def stop_guess(text, sess):
    # 「我猜你會選 X」寫在回覆文字裡，wrap_up 沒有欄位放，補記到這一輪最新那題
    g = GUESS.search(text)
    s = latest_open(sess, within_h=1)
    if g and s and g.group(1) in s["options"] and s["guess"] == s["rec"] and g.group(1) != s["rec"]:
        append({"kind": "guess", "id": s["id"], "ts": now().isoformat(timespec="seconds"), "guess": g.group(1)})


def parse_probs(text, options):
    """選項行的「約 N%」與「其他 … 約 N%」；隱藏模式讀 <!-- 猜你選 A=70 其他=30 -->。只收題目裡有的字母，少於兩個不算。"""
    got = {}
    h = PROB_HIDDEN.search(text)
    if h:
        for k, v in re.findall(r"([A-D]|其他)\s*[=＝:：]\s*(\d{1,3})", h.group(1)):
            got.setdefault(k, int(v))
    else:
        for l in text.splitlines():
            m = PROB_LINE.match(l)
            if m:
                got.setdefault(m.group(1), int(m.group(2)))
            o = PROB_OTHER.match(l)
            if o:
                got.setdefault("其他", int(o.group(1)))
    got = {k: v for k, v in got.items() if k == "其他" or k in options}
    return got if len(got) >= 2 else None


def stop_probs(text, sess):
    if probs_mode() == "off":
        return
    s = latest_open(sess, within_h=1)
    if not s or s.get("probs"):
        return
    p = parse_probs(text, s["options"])
    if p:
        append({"kind": "probs", "id": s["id"], "ts": now().isoformat(timespec="seconds"), "probs": p})


def stop_lint(text, sess):
    # 推薦要附理由：回覆裡連「推薦」都沒有就記一筆，報表看得到
    s = latest_open(sess, within_h=1)
    if not s or s["ts"] < (now() - timedelta(minutes=30)).isoformat(timespec="seconds"):
        return
    # 反對理由有根據才寫、可以不寫；有寫就記一筆，報表看占比（每題都有可能又在湊，從來沒有可能在附和）
    if NOOBJ in text and not s.get("noobj"):
        append({"kind": "noobj", "id": s["id"], "ts": now().isoformat(timespec="seconds")})
    elif "最強反對理由" in text and not s.get("obj"):
        append({"kind": "obj", "id": s["id"], "ts": now().isoformat(timespec="seconds")})
    if not s.get("miss") and "推薦" not in text:
        append({"kind": "lint", "id": s["id"], "ts": now().isoformat(timespec="seconds"), "miss": ["推薦理由"]})


def unshown_errors():
    """還沒顯示過的錯誤行（今天與昨天的錯誤檔），顯示後記下行數，同一筆只顯示一次。"""
    try:
        seen = dict(l.split("\t", 1) for l in SHOWN.read_text(encoding="utf-8").splitlines() if "\t" in l)
    except OSError:
        seen = {}
    new, keep = [], {}
    for d in (now() - timedelta(days=1), now()):
        f = ERRDIR / f"prediction_seal_{d:%Y-%m-%d}.txt"
        try:
            lines = [l for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
        except OSError:
            continue
        new += lines[int(seen.get(f.name, 0)):]
        keep[f.name] = str(len(lines))
    if new:
        try:
            SHOWN.write_text("".join(f"{k}\t{v}\n" for k, v in keep.items()), encoding="utf-8")
        except OSError:
            pass
    return new


def hook_stop(ev):
    if ev.get("stop_hook_active"):
        return
    text = last_assistant_text(ev.get("transcript_path", ""))
    sess = ev.get("session_id", "")
    # 每步各自包住：任一步丟例外，同一輪後面的封存、猜測、lint 照做
    for step in (stop_seal_text, stop_guess, stop_probs, stop_lint):
        try:
            step(text, sess)
        except Exception as e:
            log_err(f"stop.{step.__name__}", f"{type(e).__name__}: {e}")
    new = unshown_errors()
    if new:
        last = new[-1].split("\t")
        detail = "｜".join(last[1:]) if len(last) > 1 else new[-1]  # 包裝檔寫的錯誤用空白分隔，整行照顯示
        msg = (f"⚠️ 預測封存 hook 有 {len(new)} 筆錯誤還沒給你看過，最新：{detail[:160]}。"
               f"封存可能漏記，細節在 ~/.claude/mod-errors/。")
        print(json.dumps({"systemMessage": msg}))  # 純 ASCII 跳脫，避開系統預設編碼


def hook_prompt(ev):
    s = latest_open(ev.get("session_id", ""))
    if not s:
        return
    p = (ev.get("prompt") or "").strip()
    try:  # 曾見過 prompt 中文到這裡變成 \udcXX 跳脫，盡量還原（原因未查）
        p = p.encode("utf-8", "surrogateescape").decode("utf-8")
    except UnicodeError:
        pass
    if NOISE.search(p[:300]):
        return  # 不是你打的，題目留著等你回
    # 字母後接中文也算（「A先做」）；排除「D:/」「C:\」這類路徑與英文單字
    m = re.match(r"^([A-Da-d])(?![A-Za-z0-9:/\\])", p) or LETTER_WORD.match(p)
    if not m and DELEGATE.match(p):
        settle(s["id"], None, quote=p, delegated=True)
        return
    ans = m.group(1).upper() if m and m.group(1).upper() in s["options"] else None
    if ans is None:
        for k, v in s["options"].items():
            parts = [x.strip() for x in v.split("｜") if x.strip()]
            if p and (p in parts or any(p.startswith(x) for x in parts if len(x) >= 4)):
                ans = k
                break
    settle(s["id"], ans, quote=p)


def run_hook(mode):
    try:
        # utf-8-sig：stdin 開頭若帶 BOM，json 會丟 JSONDecodeError
        ev = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace").strip() or "{}")
        {"post": hook_post, "stop": hook_stop, "prompt": hook_prompt}[mode](ev)
    except Exception as e:
        log_err(mode, f"{type(e).__name__}: {e}")
    return 0


# ---------- 查詢 ----------

def cmd_roles(st):
    """一般題看猜中、分歧、代做；守門題另列，代做就警告。"""
    rows = sorted(st.values(), key=lambda s: s["ts"])
    for role in ("一般", "守門"):
        rs = [s for s in rows if (s["role"] == "守門") == (role == "守門") and s["result"] in ("命中", "未中", "文字", "代做", "open")]
        if not rs:
            continue
        done = [s for s in rs if s["result"] in ("命中", "未中")]
        hit = sum(s["result"] == "命中" for s in done)
        line = f"〔{role}〕{len(rs)} 題，猜中 {hit}／{len(done)}"
        split = [s for s in done if s["answer"] != s["rec"]]
        won = {w: sum(s.get("winner") == w for s in split) for w in ("使用者", "模型", "都不是")}
        line += (f"；你沒照建議 {len(split)} 題（事後你對 {won['使用者']}、模型對 {won['模型']}、"
                 f"都不是 {won['都不是']}、未回驗 {len(split) - sum(won.values())}）")
        line += f"；猜的跟建議不同 {sum(s['guess'] != s['rec'] for s in rs)} 題"
        dele = [s for s in rs if s["result"] == "代做"]
        if dele:
            line += f"；代做 {len(dele)} 題（事後推翻 {sum(bool(s.get('overridden')) for s in dele)}）"
            if role == "守門":
                line += " ⚠️ 守門題不該代做"
        line += f"；附反對理由 {sum(bool(s.get('obj')) for s in rs)} 題、寫沒找到 {sum(bool(s.get('noobj')) for s in rs)} 題"
        last = rs[-20:]
        if role == "一般" and len(last) == 20 and all(s["guess"] == s["rec"] for s in last):
            line += "；⚠️ 連續 20 題猜的都等於建議，可能只在附和"
        lack = [s for s in rs if s.get("miss")]
        if lack:
            line += f"；⚠️ 缺 推薦理由 {len(lack)} 題"
        print(line)


def cmd_beyond(st):
    """文字回覆＝沒選列出的選項；照週、照類別看比例有沒有往下走。類別只有系統／人事／工作三種，比「項目」粗。"""
    by = {}
    for s in st.values():
        if s["result"] in ("命中", "未中", "文字"):
            wk = datetime.fromisoformat(s["ts"]).strftime("%G-W%V")
            b = by.setdefault((wk, s["cat"]), [0, 0])
            b[0] += 1
            b[1] += s["result"] == "文字"
    if by:
        print("沒選列出的選項（你用文字回）：")
        for (wk, cat), (n, out) in sorted(by.items()):
            print(f"  {wk} {cat}：{out}／{n}（{out / n:.0%}）")


def cmd_calib(st):
    """說的機率 vs 實際：每題每個選項（含其他）算一對；文字回覆算「其他」發生。"""
    buckets = [(0, 30), (30, 60), (60, 90), (90, 101)]
    tally = {b: [0, 0, 0] for b in buckets}  # 次數、實際發生、說的機率總和
    odd = 0
    for s in st.values():
        p = s.get("probs")
        if not p or s["result"] not in ("命中", "未中", "文字"):
            continue
        odd += not 90 <= sum(p.values()) <= 110
        actual = "其他" if s["result"] == "文字" else s["answer"]
        for k, v in p.items():
            b = next(x for x in buckets if x[0] <= v < x[1]) if v <= 100 else buckets[-1]
            tally[b][0] += 1
            tally[b][1] += k == actual
            tally[b][2] += v
    if not any(t[0] for t in tally.values()):
        print("機率準度：還沒有附機率、已回覆的題目")
        return
    print("機率準度（說的機率 vs 你實際選的）：")
    for (lo, hi), (n, hit, tot) in tally.items():
        if n:
            print(f"  {lo}～{min(hi, 100)}%：說了 {n} 次（平均 {tot / n:.0f}%），實際發生 {hit} 次（{hit / n:.0%}）")
    if odd:
        print(f"  ⚠️ {odd} 題的機率加起來不在 90～110")


def cmd_report():
    st = state()
    cmd_roles(st)
    by = {}
    for s in st.values():
        b = by.setdefault(s["cat"], {"命中": 0, "未中": 0, "文字": 0, "代做": 0, "open": 0, "superseded": 0})
        b[s["result"]] = b.get(s["result"], 0) + 1
    if not by:
        print("還沒有封存紀錄")
        return 0
    for cat, b in sorted(by.items()):
        n = b["命中"] + b["未中"]
        rate = f"{b['命中'] / n:.0%}" if n else "—"
        print(f"{cat}：命中 {b['命中']}／{n}（{rate}），文字回覆 {b['文字']}，未對帳 {b['open']}")
    cmd_beyond(st)
    cmd_calib(st)
    opened = sorted((s for s in st.values() if s["result"] == "open"), key=lambda s: s["ts"])
    if opened:
        print("未對帳（手動記答案：settle --id 編號 --answer 字母）：")
        for s in opened:
            print(f"  {s['id']}｜推薦 {s['rec']}｜{s['question'][:40]}")
    return 0


def cmd_split(min_days):
    """月掃分歧回驗用：列出封存超過 min_days 天、你沒照推薦、還沒記誰對的題；另列同期的文字回覆供分類。"""
    cut = now() - timedelta(days=min_days)
    st = sorted(state().values(), key=lambda s: s["ts"])
    old = [s for s in st if datetime.fromisoformat(s["ts"]) <= cut]
    split = [s for s in old if s["result"] in ("命中", "未中") and s["answer"] != s["rec"] and not s.get("winner")]
    text = [s for s in old if s["result"] == "文字"]
    print(f"分歧待回驗（封存超過 {min_days} 天、你沒照推薦、還沒記誰對）：{len(split)} 題")
    for s in split:
        print(f"  {s['id']}｜推薦 {s['rec']}｜你選 {s['answer']}｜{s['question'][:60]}")
    print(f"文字回覆（沒選列出的選項）：{len(text)} 題")
    for s in text:
        print(f"  {s['id']}｜推薦 {s['rec']}｜原話：{(s.get('quote') or '')[:40]}｜{s['question'][:40]}")
    return 0


def cmd_verify():
    prev, bad = "", 0
    lines = STORE.read_text(encoding="utf-8", errors="replace").splitlines() if STORE is not None and STORE.is_file() else []
    for i, l in enumerate(lines, 1):
        if not l.strip():
            continue
        try:
            r = json.loads(l)
        except ValueError:
            print(f"第 {i} 行不是完整 JSON（寫到一半或同步衝突），之後的鏈從下一筆接續檢查")
            prev, bad = None, bad + 1
            continue
        if prev is None:  # 壞行之後的第一筆：只驗自己的雜湊，prev 指向壞掉那筆，對不上是預期
            prev = r.get("prev")
        body = json.dumps({k: v for k, v in r.items() if k != "hash"}, ensure_ascii=False, sort_keys=True)
        if r.get("prev") != prev or hashlib.sha256(body.encode("utf-8")).hexdigest()[:16] != r.get("hash"):
            print(f"第 {i} 筆雜湊對不上，封存紀錄被改過")
            return 1
        prev = r["hash"]
    if bad:
        print(f"雜湊鏈有 {bad} 行壞掉，其餘各段完整")
        return 1
    print("雜湊鏈完整" if lines else "還沒有封存紀錄（雜湊鏈為空）")
    return 0


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "hook":
        return run_hook(sys.argv[2])
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("report")
    sub.add_parser("verify")
    sp = sub.add_parser("split")
    sp.add_argument("--min-days", type=int, default=14)
    s = sub.add_parser("seal")
    s.add_argument("--q", required=True)
    s.add_argument("--opt", action="append", required=True, help="A=選項文字")
    s.add_argument("--rec", required=True)
    s.add_argument("--conf", type=int)
    s.add_argument("--cat")
    s.add_argument("--role", choices=["一般", "守門"])
    s.add_argument("--guess")
    v = sub.add_parser("override")
    v.add_argument("--id", required=True)
    v.add_argument("--answer")
    v.add_argument("--note", default="")
    o = sub.add_parser("outcome")
    o.add_argument("--id", required=True)
    o.add_argument("--winner", required=True, choices=["使用者", "模型", "都不是"])
    o.add_argument("--note", default="")
    t = sub.add_parser("settle")
    t.add_argument("--id", required=True)
    t.add_argument("--answer", help="字母；不給＝文字回覆（沒選列出的選項）")
    t.add_argument("--quote", default="")
    a = ap.parse_args()
    if a.cmd == "report":
        return cmd_report()
    if a.cmd == "verify":
        return cmd_verify()
    if a.cmd == "split":
        return cmd_split(a.min_days)
    if STORE is None:
        raise SystemExit("找不到知識庫根目錄（往上找不到 99-memory/），請設環境變數 ENGRAM_VAULT")
    if a.cmd == "seal":
        r = seal(a.q, dict(o.split("=", 1) for o in a.opt), a.rec, a.conf, a.cat, role=a.role, guess=a.guess)
        print(r["id"])
        return 0
    if a.cmd == "override":
        s = state().get(a.id)
        if not s or s["result"] != "代做":
            raise SystemExit(f"{a.id} 不是代做的題")
        append({"kind": "override", "id": a.id, "ts": now().isoformat(timespec="seconds"),
                "answer": a.answer.upper() if a.answer else None, "note": a.note[:200]})
        print("已記推翻")
        return 0
    if a.cmd == "outcome":
        if a.id not in state():
            raise SystemExit(f"找不到 {a.id}")
        append({"kind": "outcome", "id": a.id, "ts": now().isoformat(timespec="seconds"), "winner": a.winner, "note": a.note[:200]})
        print("已記")
        return 0
    r = settle(a.id, a.answer.upper() if a.answer else None, a.quote)
    print(r["result"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
