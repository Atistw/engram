#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""系統待拍板最舊的「待你」：產生 TASKS 指標行，讓積壓的題目每個 session 開場都看得到。

為什麼要有它：系統待拍板搬出 TASKS 之後，開場不再讀它，積壓的題目沒有任何東西會再提醒你。

用法：
  python -I -X utf8 scripts/pending_oldest.py [--top 3] [--today YYYY-MM-DD]

做法（純讀取，不改任何檔）：
  讀 02-日常運作/待辦追蹤/系統待拍板.md。「一、要你決定」與「二、要你動手」兩段裡，
  以 `N. **標題**` 或 `- **標題**` 開頭的條目就是在等你（不靠「待你」字樣），
  依 `(更新 MM-DD)` 由舊到新排，印出一行可直接取代 TASKS 指標行的文字。沒有日期的排最前面並標「無日期」。
  若 10-操作手冊/lint_streak.json 存在（由 scripts/lint_streak.py 寫），
  再補一句「庫檢查沒過 2 週以上 N 項」。
  知識庫根目錄＝本腳本的上一層；要指到別處，設環境變數 ENGRAM_VAULT。
exit 0＝有印出指標行；exit 2＝找不到系統待拍板檔。
"""
import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

VAULT = Path(os.environ["ENGRAM_VAULT"]).resolve() if os.environ.get("ENGRAM_VAULT") else Path(__file__).resolve().parent.parent
SRC = VAULT / "02-日常運作" / "待辦追蹤" / "系統待拍板.md"
STREAK = VAULT / "10-操作手冊" / "lint_streak.json"
ITEM = re.compile(r"^(?:\d+\.|-) \*\*(.+?)\*\*")
UPD = re.compile(r"\(更新 (\d{1,2})-(\d{1,2})\)")
WAIT_SECS = ("## 一、", "## 二、")


def item_date(line, today):
    # 取第一個：條目慣例把 (更新 MM-DD) 放在標題後，內文提到的未來日期不算
    m = UPD.search(line)
    if not m:
        return None
    mo, d = int(m.group(1)), int(m.group(2))
    try:
        dt = date(today.year, mo, d)
    except ValueError:
        return None
    # 跨年：比今天晚 60 天以上才當成去年
    return dt if (dt - today).days < 60 else date(today.year - 1, mo, d)


def main():
    ap = argparse.ArgumentParser(description="印出 TASKS 指標行：系統待拍板最舊的幾條待你，加上庫檢查連續沒過的項目數")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--today", type=date.fromisoformat, default=date.today())
    a = ap.parse_args()
    if not SRC.is_file():
        print(f"找不到 {SRC}")
        return 2
    lines, waiting, sec = [], [], ""
    for l in SRC.read_text(encoding="utf-8").splitlines():
        if l.startswith("## "):
            sec = l
        if not ITEM.match(l):
            continue
        lines.append(l)
        if sec.startswith(WAIT_SECS):
            waiting.append((item_date(l, a.today), ITEM.match(l).group(1)))
    waiting.sort(key=lambda x: x[0] or date.min)
    parts = []
    for d, title in waiting[: a.top]:
        title = title if len(title) <= 24 else title[:24] + "…"
        parts.append(f"{title}（無日期）" if d is None else f"{title}（{d:%m-%d}，{(a.today - d).days} 天）")
    tail = "；最舊的待你：" + "、".join(parts) if parts else "；目前沒有待你"
    if STREAK.is_file():
        try:
            st = json.loads(STREAK.read_text(encoding="utf-8"))
            old = [d for d in st.values() if (a.today - date.fromisoformat(d)).days >= 7]
        except (ValueError, AttributeError):
            old = []
            tail += "；lint_streak.json 讀不懂，庫檢查連續沒過的項目數未列"
        if old:
            tail += f"；庫檢查沒過 2 週以上 {len(old)} 項（最早 {min(old)[5:]}）"
    print(f"- 已搬到 [[02-日常運作/待辦追蹤/系統待拍板]]（{len(lines)} 條，{len(waiting)} 條待你{tail}）"
          f"(更新 {a.today:%m-%d})")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
