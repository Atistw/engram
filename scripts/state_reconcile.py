#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""狀態對帳：找出「庫裡寫著未修／未驗證／待拍板，但 CHANGELOG 後來已經處理」的過時狀態。

為什麼要有它：AI 寫下的狀態（「未修」「待驗證」）很容易在事情處理完之後沒人更新，
下一個 session 又把它當成現況沿用。這支腳本機械地撈出「可能過時」的候選，給人或模型讀原文判斷。

用法：
  python -I -X utf8 scripts/state_reconcile.py [--rev <git rev>] [--out 報告.md] [--json 候選.json] [--today YYYY-MM-DD]

做法（純機械，只產候選，不改任何檔；--out、--json 才會寫你指定的檔）：
  1. 撈「未結」宣稱：狀態文字含 未修／未解／待審／待驗／未驗／待你 等（詞表在本檔 OPEN，可自行增減）。
  2. 從宣稱裡抽關鍵字：反引號內字串、[[連結]] 檔名、檔名樣式（xxx.py 等）、提案檔名。
  3. 在 CHANGELOG 找「日期不早於宣稱、含同一關鍵字、又有結案字詞」的行，列成候選。
  4. 否決題目：99-memory/否決題目.md 表格第一欄是正規表示式，掃 TASKS 停讀邊界以上、HOME 與系統待拍板；
     同一行有「作廢／否決／不要了／已移除」不算。
  5. 日期已過仍寫「預計／未驗證／口述」的 TASKS 條目。
  掃描來源（缺哪個就跳過那個，並在報告的「略過」一節說明）：
    - 10-操作手冊/修正log/YYYY-MM_修正log.md 最近兩個月的狀態欄（倒數第二欄）
    - TASKS.md 的 📅 近期日程（停讀邊界以上）與 🤖 系統維護
    - 02-日常運作/待辦追蹤/系統待拍板.md 與 TASKS明細/*.md（若有）
    - 99-memory/proposals/*.md 中 status: proposed 的提案（若有）
    - CHANGELOG.md 以 `- YYYY-MM-DD` 開頭的行（證據來源，必須有）
    - 99-memory/否決題目.md（若有）
  知識庫根目錄＝本腳本的上一層；要指到別處，設環境變數 ENGRAM_VAULT。
候選只代表「可能過時」，要人或模型讀原文判斷；沒列出也不代表狀態正確（關鍵字抽不到就比對不到）。
state_reconcile_brief.md 是交給模型逐筆判讀 --json 輸出的指示。
--rev 用 git 的舊版檔案跑，回測用。
exit 0＝沒有候選；exit 1＝有候選（列在輸出）；exit 2＝讀不到 CHANGELOG.md。
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(os.environ["ENGRAM_VAULT"]).resolve() if os.environ.get("ENGRAM_VAULT") else Path(__file__).resolve().parent.parent
OPEN = re.compile(r"未修|未解|待審|待驗|未驗|待你|待下一輪|尚未(?:修|上線|驗)|仍待")
CLOSE = re.compile(r"已修|修好|修掉|已完成|完成|已上線|上線|已安裝|已落地|落地|核可|核准|駁回|通過|作廢|不要了|已處理|已改|根因")
VETO_OK = re.compile(r"作廢|否決|不要了|已移除")
FILELIKE = re.compile(r"[\w\-./]+\.(?:py|mjs|ts|tsx|md|json|sh|ps1|jsonl)\b")
SYS_PENDING = "02-日常運作/待辦追蹤/系統待拍板.md"
TASKS_DETAIL = "02-日常運作/待辦追蹤/TASKS明細"
VETO_FILE = "99-memory/否決題目.md"
PROPOSALS = "99-memory/proposals"
CORRECTION_LOGS = "10-操作手冊/修正log"
GENERIC = {"CLAUDE.md", "TASKS.md", "CHANGELOG.md", "HOME.md", "MEMORY.md", "README.md", "SKILL.md", "out"}
COMMON_MAX = 6  # 在 CHANGELOG 出現超過這麼多行的關鍵字太常見，比對沒有鑑別力


def reader(rev):
    def read(rel):
        if rev:
            r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(ROOT), "show", f"{rev}:{rel}"], capture_output=True)
            return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
        p = ROOT / rel
        return p.read_text(encoding="utf-8") if p.exists() else ""
    return read


def list_files(rev, prefix):
    if rev:
        r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(ROOT), "ls-tree", "--name-only", f"{rev}:{prefix}"], capture_output=True)
        return [f"{prefix}/{n}" for n in r.stdout.decode("utf-8", "replace").split("\n") if n]
    d = ROOT / prefix
    return [f"{prefix}/{p.name}" for p in d.iterdir()] if d.is_dir() else []


def moved_out(rev):
    """從 TASKS 搬出、仍算 TASKS 一部分的檔：系統待拍板＋TASKS明細/*.md（沒有就不掃）。"""
    return [SYS_PENDING] + sorted(f for f in list_files(rev, TASKS_DETAIL) if f.endswith(".md"))


def mmdd_to_iso(mm, dd, today):
    """(更新 MM-DD) 沒有年份：取「不晚於今天 60 天」的那一年。"""
    try:
        d = date(today.year, int(mm), int(dd))
    except ValueError:
        return ""
    return (d if (d - today).days < 60 else date(today.year - 1, int(mm), int(dd))).isoformat()


BOUNDARY = re.compile(r"^<!--.*停讀邊界", re.M)


def above_boundary(text):
    """TASKS 停讀邊界以上。只認註解標記那一行（與 vault-check.sh 同一判準），規則說明裡提到的「停讀邊界」不算。"""
    m = BOUNDARY.search(text)
    return text[: m.start()] if m else text


def keys_of(text):
    ks = set()
    for t in re.findall(r"`([^`\n]{3,80})`", text):
        # 長名稱另拆小段：`a__b__tool_name` 在 CHANGELOG 常只寫 `tool_name`
        for part in [t.strip()] + re.split(r"__|/|\s+|:", t):
            if len(part) >= 5 or re.search(r"[^\x00-\x7f_./-]", part):
                ks.add(part)
    for t in re.findall(r"\[\[([^\]|#]+)", text):
        ks.add(t.strip().split("/")[-1])
    ks.update(FILELIKE.findall(text))
    return {k for k in ks if k not in GENERIC and not k.isdigit()}


def changelog(read):
    rows = []
    for i, line in enumerate(read("CHANGELOG.md").split("\n"), 1):
        m = re.match(r"- (\d{4}-\d{2}-\d{2})", line)
        if m:
            rows.append((i, m.group(1), line))
    return rows


def evidence(cl, since, keys):
    """since 當天的 CHANGELOG 不算：同一天多半就是寫下這條宣稱的那次。"""
    keys = {k for k in keys if sum(k in line for _, _, line in cl) <= COMMON_MAX}
    hits = []
    for i, d, line in cl:
        if since and d <= since:
            continue
        k = next((k for k in keys if k in line), None)
        if k and CLOSE.search(line):
            hits.append((i, d, k, line))
    return hits


def claims(read, rev, today):
    out = []
    # 修正 log：取最近兩個月，狀態欄＝倒數第二欄（最後一欄是模型／檔位）
    logs = sorted(f for f in list_files(rev, CORRECTION_LOGS) if re.search(r"/\d{4}-\d{2}_修正log\.md$", f))[-2:]
    for f in logs:
        for i, line in enumerate(read(f).split("\n"), 1):
            m = re.match(r"\|\s*(\d{4}-\d{2}-\d{2})\s*\|", line)
            if not m:
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            status = cells[-2] if len(cells) >= 3 else ""
            # 狀態欄晚於事件的補記（「10-24：…已修」）視為已處理
            if OPEN.search(status) and not re.search(r"^\**已修|\d{2}-\d{2}[^|]{0,40}(?:已修|根因已)", status):
                # 事故當天就修掉很常見，所以從前一天起算
                day = (date.fromisoformat(m.group(1)) - timedelta(days=1)).isoformat()
                out.append((f, i, day, status, keys_of(line)))
    # TASKS：📅 近期日程只看停讀邊界以上；🤖 系統維護放在邊界以下，整段都看
    t = read("TASKS.md")
    sec, past = "", False
    for i, line in enumerate(t.split("\n"), 1):
        if BOUNDARY.match(line):
            past = True
        if line.startswith("## ") or line.startswith("### 🤖"):
            sec = line
        if not ("🤖" in sec or ("📅" in sec and not past)):
            continue
        # 一行常塞好幾件事：只取「未結字詞」前後一段抽關鍵字，日期取該段之前最近的 (更新 MM-DD)
        for m in OPEN.finditer(line):
            win = line[max(0, m.start() - 150): m.end() + 60]
            ds = re.findall(r"\(更新 (\d{2})-(\d{2})\)", line[: m.end() + 60]) or re.findall(r"\(更新 (\d{2})-(\d{2})\)", line)
            since = mmdd_to_iso(*ds[-1], today) if ds else ""
            out.append(("TASKS.md", i, since, win, keys_of(win)))
    # 從 TASKS 搬出的檔：系統待拍板、TASKS明細，整檔都掃
    for f in moved_out(rev):
        sec = ""
        for i, line in enumerate(read(f).split("\n"), 1):
            # 系統待拍板的一、二段：條目本身就是未結，不必寫「待你」
            if f == SYS_PENDING:
                if line.startswith("## "):
                    sec = line
                if sec.startswith(("## 一、", "## 二、")) and re.match(r"^(?:\d+\.|-) \*\*", line):
                    ds = re.findall(r"\(更新 (\d{2})-(\d{2})\)", line)
                    out.append((f, i, mmdd_to_iso(*ds[0], today) if ds else "", line[:210], keys_of(line)))
                    continue
            for m in OPEN.finditer(line):
                win = line[max(0, m.start() - 150): m.end() + 60]
                ds = re.findall(r"\(更新 (\d{2})-(\d{2})\)", line[: m.end() + 60]) or re.findall(r"\(更新 (\d{2})-(\d{2})\)", line)
                since = mmdd_to_iso(*ds[-1], today) if ds else ""
                out.append((f, i, since, win, keys_of(win)))
    # 提案：status: proposed，關鍵字＝檔名
    for f in list_files(rev, PROPOSALS):
        if not f.endswith(".md") or "_模板" in f:
            continue
        s = read(f)
        if re.search(r"^status:\s*proposed", s, re.M):
            d = re.search(r"^date:\s*(\d{4}-\d{2}-\d{2})", s, re.M)
            out.append((f, 1, d.group(1) if d else "", "status: proposed", {Path(f).stem}))
    return out


HEDGE = re.compile(r"未驗證|預計|口述|是否真|待確認是否|說會|應該會")
SETTLED = re.compile(r"如期|已上線|已完成|已確認|已驗|告知|已發版")
MMDD = re.compile(r"(?<![\d/])(1[0-2]|0?[1-9])/([12]\d|3[01]|0?[1-9])(?![\d/])")


def overdue(read, today, rev=None):
    """TASKS 裡「預計／未驗證／口述」附近的 MM/DD 已經過了：該去確認，不能再當未發生。"""
    hits = []
    for rel in ["TASKS.md"] + moved_out(rev):
        t = read(rel)
        if rel == "TASKS.md":
            t = above_boundary(t)
        for i, line in enumerate(t.split("\n"), 1):
            for h in HEDGE.finditer(line):
                win = line[max(0, h.start() - 80): h.end() + 40]
                if SETTLED.search(win):
                    continue
                for m in MMDD.finditer(win):
                    mon = int(m.group(1))
                    # 月份比今天早半年以上，視為明年（10 月寫的 1/16 是明年 1 月）
                    try:
                        d = date(today.year + (1 if mon < today.month - 6 else 0), mon, int(m.group(2)))
                    except ValueError:
                        continue
                    if d < today:
                        hits.append((rel, i, f"{m.group(0)}", win))
                        break
    return list({(f, i): (f, i, d, w) for f, i, d, w in hits}.values())


def vetoes(read, rev=None):
    rows, bad = [], []
    for line in read(VETO_FILE).split("\n"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not (line.startswith("|") and len(cells) >= 2):
            continue
        head = cells[0].strip("`")
        if cells[0] == "比對字樣（正規表示式）" or set(cells[0]) <= set("-: ") or head.startswith("（範例）"):
            continue
        try:
            re.compile(head)
        except re.error as e:
            bad.append((head, str(e)))
            continue
        rows.append((head, cells[1]))
    hits = []
    for rel in ["TASKS.md", "HOME.md"] + moved_out(rev):
        t = read(rel)
        if rel == "TASKS.md":
            t = above_boundary(t)
        for i, line in enumerate(t.split("\n"), 1):
            for pat, day in rows:
                if re.search(pat, line) and not VETO_OK.search(line):
                    hits.append((rel, i, pat, day, line))
    return rows, hits, bad


def skipped(read, rev):
    """列出這次沒掃到的來源，讓「0 筆」不被誤讀成「全部正確」。"""
    s = []
    if not any(re.search(r"/\d{4}-\d{2}_修正log\.md$", f) for f in list_files(rev, CORRECTION_LOGS)):
        s.append(f"{CORRECTION_LOGS}/YYYY-MM_修正log.md：沒有當月檔，略過修正 log 狀態欄")
    if not read(SYS_PENDING):
        s.append(f"{SYS_PENDING}：不存在或是空的，略過")
    if not [f for f in list_files(rev, TASKS_DETAIL) if f.endswith(".md")]:
        s.append(f"{TASKS_DETAIL}/：沒有這個資料夾，略過")
    if not [f for f in list_files(rev, PROPOSALS) if f.endswith(".md")]:
        s.append(f"{PROPOSALS}/：沒有這個資料夾，略過 proposed 提案")
    if not read(VETO_FILE):
        s.append(f"{VETO_FILE}：不存在，略過否決題目回流檢查")
    return s


def main():
    ap = argparse.ArgumentParser(description="狀態對帳：撈出可能已過時的『未結』宣稱（純機械，只產候選）")
    ap.add_argument("--rev")
    ap.add_argument("--out")
    ap.add_argument("--json", help="另存候選全文（宣稱原文＋CHANGELOG 證據全行），給模型判讀用")
    ap.add_argument("--today", help="YYYY-MM-DD，回測用；預設今天")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    read = reader(a.rev)
    today = date.fromisoformat(a.today) if a.today else date.today()
    if not read("CHANGELOG.md"):
        print("⚠️ 讀不到 CHANGELOG.md（庫根目錄：" + str(ROOT) + "），沒有證據可比對，無法對帳。")
        sys.exit(2)
    cl = changelog(read)
    cs = claims(read, a.rev, today)
    found = [(c, ev) for c in cs for ev in [evidence(cl, c[2], c[4])] if ev]
    vrows, vhits, vbad = vetoes(read, a.rev)
    late = overdue(read, today, a.rev)
    skips = skipped(read, a.rev)
    L = [f"# 狀態對帳 {'（rev ' + a.rev + '）' if a.rev else ''}", "",
         f"掃了：未結宣稱 {len(cs)} 筆，CHANGELOG {len(cl)} 行，否決題目 {len(vrows)} 條。",
         f"候選過時：{len(found)} 筆；否決題目回流：{len(vhits)} 筆；日期已過仍寫預計／未驗證：{len(late)} 筆。候選只代表可能過時，要讀原文判斷。", ""]
    if late:
        L += ["## 日期已過仍寫預計／未驗證（問當事人或自己確認，別再當未發生）", "", "| 位置 | 日期 | 節錄 |", "|---|---|---|"]
        for f, i, d, w in late:
            L.append(f"| {f}:{i} | {d} | {w.replace('|', '／')} |")
        L.append("")
    if found:
        L += ["## 候選過時", "", "| 宣稱位置 | 宣稱（節錄） | 對到的關鍵字 | CHANGELOG 證據（節錄） |", "|---|---|---|---|"]
        for (f, i, since, text, _), ev in found:
            for j, d, k, line in ev[:3]:
                L.append(f"| {f}:{i} | {text[:70].replace('|', '／')} | `{k}` | L{j}（{d}）{line[13:120].replace('|', '／')} |")
        L.append("")
    if vhits:
        L += ["## 否決題目回流", "", "| 位置 | 字樣 | 否決日 | 該行節錄 |", "|---|---|---|---|"]
        for rel, i, pat, day, line in vhits:
            L.append(f"| {rel}:{i} | `{pat}` | {day} | {line[:90].replace('|', '／')} |")
        L.append("")
    if vbad:
        L += ["## 否決題目：正規表示式寫錯，這幾列沒比對", ""] + [f"- `{p}`：{e}" for p, e in vbad] + [""]
    if skips:
        L += ["## 略過（來源不存在，不代表這些地方的狀態正確）", ""] + [f"- {s}" for s in skips] + [""]
    if not cl:
        L.append("⚠️ CHANGELOG.md 裡沒有任何 `- YYYY-MM-DD` 開頭的行，「候選過時」無從比對（否決題目與日期已過兩項照常檢查）。")
    if not cs:
        L.append("⚠️ 一筆未結宣稱都沒撈到，可能是路徑或格式變了（或庫裡真的沒有），不代表庫內狀態都正確。")
    report = "\n".join(L)
    if a.json:
        items = [{"id": f"C{n}", "where": f"{f}:{i}", "claim": text,
                  "evidence": [f"CHANGELOG L{j}: {line}" for j, d, k, line in ev[:3]]}
                 for n, ((f, i, since, text, _), ev) in enumerate(found, 1)]
        Path(a.json).write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.out:
        Path(a.out).write_text(report, encoding="utf-8")
    print(report)
    sys.exit(1 if (found or vhits or late) else 0)


if __name__ == "__main__":
    main()
