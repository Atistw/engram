#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""庫檢查連續沒過：跑 vault-check，記每個 FAIL 項目第一次出現的日期，連續兩週以上就標出來。

為什麼要有它：週五庫管家的規則是「FAIL 列入回報，不自行修改」，但回報只是一段文字，
同一個 FAIL 可以連報很多週都沒人處理。這支腳本讓「連兩週還沒過」的項目變成看得見的升級標記。

用法：
  python -I -X utf8 scripts/lint_streak.py [--today YYYY-MM-DD] [--dry-run]

做法：
  跑 `bash 10-操作手冊/vault-check.sh`，把每個 FAIL 底下的項目（檢查名＋項目）跟
  10-操作手冊/lint_streak.json 比對：新項目記今天為首次出現；已修好的從檔案移除並列「已解」。
  只有這個檔會被寫入（--dry-run 不寫）。週數＝(今天－首次出現) 天數 ÷ 7 取整數＋1。
  scripts/pending_oldest.py 會讀同一個檔，把「距首次 7 天以上」的項目數放進 TASKS 指標行。
  知識庫根目錄＝本腳本的上一層；要指到別處，設環境變數 ENGRAM_VAULT。
  需要 bash 與 GNU awk（vault-check.sh 的要求）；Windows 請裝 Git for Windows。

限制：
  - 項目以「檢查名＋項目文字」當鍵；檔案改名或項目文字變了，會被當成新項目重新計週數。
  - 「第幾週」是距首次出現的日曆週數，不保證中間每週都有跑；中斷幾週沒跑，數字照樣往上加。

exit 0＝vault-check 全過；exit 1＝有 FAIL（列在輸出）；exit 2＝vault-check 跑不起來或輸出看不懂。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

VAULT = Path(os.environ["ENGRAM_VAULT"]).resolve() if os.environ.get("ENGRAM_VAULT") else Path(__file__).resolve().parent.parent
STATE = VAULT / "10-操作手冊" / "lint_streak.json"
CHECK = VAULT / "10-操作手冊" / "vault-check.sh"
FAIL = re.compile(r"^\s*\[FAIL\]\s*(.+?)\s*$")
ITEM = re.compile(r"^\s+-\s+(.+?)\s*$")
# 括號裡的數字會變（如「落後或被改了 1 行」），不當成項目的一部分
NOTE = re.compile(r"（[^）]*）$")
ESCALATE_WEEKS = 2


def find_bash():
    # Windows 直接叫 "bash" 可能先找到 System32 的 WSL bash，要指名 Git Bash
    if sys.platform != "win32":
        return "bash"
    cands = [shutil.which("bash"), r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"]
    for c in cands:
        if c and "system32" not in c.lower() and Path(c).is_file():
            return c
    return "bash"


def run_check():
    if not CHECK.is_file():
        return None, f"找不到 {CHECK}"
    try:
        r = subprocess.run([find_bash(), str(CHECK)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        return None, f"跑不起來：{e}"
    if "== vault-check" not in r.stdout:
        return None, r.stdout + r.stderr
    items, cur = [], None
    for line in r.stdout.splitlines():
        m = FAIL.match(line)
        if m:
            cur = m.group(1)
            continue
        if line.lstrip().startswith("[PASS]") or line.startswith("=="):
            cur = None
            continue
        m = ITEM.match(line)
        if cur and m:
            items.append(f"{cur}｜{NOTE.sub('', m.group(1)).strip()}")
    return items, r.stdout


def weeks(first, today):
    return (today - date.fromisoformat(first)).days // 7 + 1


def main():
    ap = argparse.ArgumentParser(description="記錄 vault-check 的 FAIL 項目首次出現日，標出連續兩週以上沒過的")
    ap.add_argument("--today", type=date.fromisoformat, default=date.today())
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    items, raw = run_check()
    if items is None:
        print("vault-check 跑不起來或輸出看不懂：\n" + raw[-500:])
        return 2
    try:
        state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.is_file() else {}
    except ValueError:
        print(f"{STATE} 不是合法 JSON，請修好或刪掉後再跑（刪掉＝所有項目從今天重算）")
        return 2
    resolved = sorted(k for k in state if k not in items)
    for k in resolved:
        del state[k]
    for k in items:
        state.setdefault(k, a.today.isoformat())
    if not a.dry_run:
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    for k in sorted(items, key=lambda k: state[k]):
        w = weeks(state[k], a.today)
        mark = "⚠️ 升級" if w >= ESCALATE_WEEKS else "新"
        # 寫「距首次」不寫「連續」：中間可能有幾週沒跑
        print(f"  {mark}｜距首次第 {w} 週（{state[k]}）｜{k}")
    for k in resolved:
        print(f"  已解｜{k}")
    esc = sum(1 for k in items if weeks(state[k], a.today) >= ESCALATE_WEEKS)
    print(f"小計：FAIL 項目 {len(items)}，連 {ESCALATE_WEEKS} 週以上 {esc}，本次已解 {len(resolved)}"
          + ("（預覽，未寫入）" if a.dry_run else ""))
    return 1 if items else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
