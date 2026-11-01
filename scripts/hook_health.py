#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hook 健康掃描：找出對話紀錄裡 hook 報錯的腳本，以及 mod 自己寫下的錯誤檔。

為什麼要有它：hook 或 mod 壞了，Claude Code 不會停下來告訴你，對話照常進行；
你以為「已上線」的機制其實每次都當掉。這支腳本把這類靜默故障撈出來。

用法：
  python -I -X utf8 scripts/hook_health.py [--days 7] [--since YYYY-MM-DD --until YYYY-MM-DD]
                                          [--root <projects 資料夾>] [--mod-errors <mod-errors 資料夾>]

做法（純讀取，不改任何檔）：
  1. 掃 ~/.claude/projects/*/*.jsonl，取 attachment.type 含 hook 且含 error 的紀錄，
     依「hook 事件＋腳本名」彙總筆數、首次與最後日期（本機時區）、幾個 session。
     stderr 抓不到腳本名時，用 stderr 前 60 字當名稱。
  2. 讀 ~/.claude/mod-errors/<mod>_<YYYY-MM-DD>.txt（_mods 裡的 mod 出錯時自己寫的檔，
     第一行是當天累計次數）。mod 出錯時引擎只寫 debug 日誌、不進對話紀錄，所以 mod 要自己寫才看得到。

限制：
  - 只抓會報錯的故障；不報錯但沒效果的抓不到。
  - 沒寫錯誤檔的 mod 抓不到（_mods 內的 effort-tier、todo-pane、choice-mode 有寫）。
  - 對話紀錄的欄位名稱（attachment.type、stderr、hookEvent、timestamp）是依 Claude Code 目前的格式；
    官方改格式時這支腳本會漏報，第一次跑建議用 --days 30 看有沒有抓到東西，再決定信不信「0 筆」。

exit 0＝沒有報錯；exit 1＝有報錯（列在輸出）；exit 2＝參數錯。
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOCAL = datetime.now().astimezone().tzinfo
SCRIPT = re.compile(r"[\w.-]+\.(?:py|sh|ps1|mjs|js|tsx?)\b")


def long_path(p: Path) -> str:
    # Windows 路徑超過 260 字時要加 \\?\ 前綴才打得開
    s = str(p.resolve())
    if os.name == "nt" and len(s) >= 240 and not s.startswith("\\\\?\\"):
        return "\\\\?\\" + s
    return s


def scan(root: Path, since: datetime, until: datetime):
    stats = defaultdict(lambda: {"n": 0, "first": None, "last": None, "sessions": set()})
    ok = 0
    skipped = []
    for f in root.glob("*/*.jsonl"):
        try:
            if datetime.fromtimestamp(os.path.getmtime(long_path(f)), timezone.utc) < since:
                continue
            fh = open(long_path(f), encoding="utf-8", errors="replace")
        except OSError:
            skipped.append(f.name)
            continue
        with fh:
            for line in fh:
                if '"attachment"' not in line or "hook" not in line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                a = o.get("attachment") or {}
                ty = a.get("type", "")
                ts = o.get("timestamp")
                if "hook" not in ty or not ts:
                    continue
                try:
                    t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                except ValueError:
                    continue
                if not (since <= t < until):
                    continue
                if "error" not in ty:
                    ok += 1
                    continue
                err = a.get("stderr") or json.dumps(a, ensure_ascii=False)
                m = SCRIPT.search(err)
                name = m.group(0) if m else re.sub(r"\s+", " ", err)[:60]
                s = stats[(a.get("hookEvent", "?"), name)]
                s["n"] += 1
                s["first"] = min(s["first"] or t, t)
                s["last"] = max(s["last"] or t, t)
                s["sessions"].add(f.stem)
    return stats, ok, skipped


def scan_mods(mod_dir: Path, since: datetime, until: datetime):
    """回傳 {mod: [次數, 首日, 末日, 最近一筆]}，依檔名日期篩。"""
    out = {}
    if not mod_dir.is_dir():
        return out
    for f in sorted(mod_dir.glob("*_????-??-??.txt")):
        mod, day = f.stem.rsplit("_", 1)
        try:
            d = datetime.fromisoformat(day).replace(tzinfo=LOCAL)
            lines = f.read_text(encoding="utf-8").splitlines()
        except (ValueError, OSError):
            continue
        if not (since - timedelta(days=1) < d < until):
            continue
        n = int(lines[0]) if lines and lines[0].strip().isdigit() else len(lines)
        last = lines[-1].split("\t") if len(lines) > 1 else []
        r = out.setdefault(mod, [0, day, day, ""])
        r[0] += n
        r[1] = min(r[1], day)
        r[2] = max(r[2], day)
        if last:
            r[3] = "｜".join(last[1:])[:120]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="掃描 hook 與 mod 的報錯紀錄（純讀取）")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--root", default=str(Path.home() / ".claude" / "projects"))
    ap.add_argument("--mod-errors", default=str(Path.home() / ".claude" / "mod-errors"))
    a = ap.parse_args()
    now = datetime.now(LOCAL)
    try:
        until = datetime.fromisoformat(a.until).replace(tzinfo=LOCAL) + timedelta(days=1) if a.until else now
        since = datetime.fromisoformat(a.since).replace(tzinfo=LOCAL) if a.since else until - timedelta(days=a.days)
    except ValueError as e:
        print(f"日期格式錯：{e}", file=sys.stderr)
        return 2

    root = Path(a.root)
    if not root.is_dir():
        print(f"註：找不到對話紀錄資料夾 {root}，只掃 mod 錯誤檔。")
    stats, ok, skipped = scan(root, since, until)
    total = sum(s["n"] for s in stats.values())
    print(f"hook 健康掃描 {since:%Y-%m-%d}～{(until - timedelta(seconds=1)):%Y-%m-%d}：報錯 {total} 筆、正常 {ok} 筆")
    for (ev, name), s in sorted(stats.items(), key=lambda kv: -kv[1]["n"]):
        print(f"- {name}｜{ev}｜{s['n']} 筆｜{s['first'].astimezone(LOCAL):%m-%d}～{s['last'].astimezone(LOCAL):%m-%d}｜{len(s['sessions'])} 個 session")
    if skipped:
        print(f"讀不到 {len(skipped)} 個檔：{', '.join(skipped[:5])}")

    mods = scan_mods(Path(a.mod_errors), since, until)
    mod_total = sum(r[0] for r in mods.values())
    print(f"mod 錯誤檔：報錯 {mod_total} 筆")
    for mod, (n, d0, d1, last) in sorted(mods.items(), key=lambda kv: -kv[1][0]):
        print(f"- {mod}｜{n} 筆｜{d0[5:]}～{d1[5:]}｜最近：{last}")
    return 1 if total or mod_total else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
