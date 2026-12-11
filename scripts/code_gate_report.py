#!/usr/bin/env python3
"""寫碼閘成效（2026-11-11 <使用者> 核可「A」，friday-lint 第 12 步）：被攔之後，有沒有真的改派 GPT。

資料：usage-band mod 寫的 ~/.claude/gate-log/code-gate_<日期>.jsonl，每行一筆：
  fire     主 session 要自己新建 ≥60 行程式檔，被攔了一次
  pass     同一輪被攔後原樣重送、放行（＝選擇自己做）
  delegate 呼叫 gpt_delegate（含沒被攔的；sub=true 是子代理叫的；denied=true 是參數或額度被拒）
  agy-delegate 呼叫 agy_delegate（2026-11-15 起記；欄位同上）
  loop-nudge 除錯迴圈提醒：主 session 同一輪 Edit＋Bash（11-17 起含 PowerShell）第 15 次（2026-11-15 起；只提醒不擋）
  eval      外派評估閘放行：本輪寫了「外派評估」或「派工：」，text 是那一句（2026-11-17 起，每輪一筆）
  eval-deny 外派評估閘擋下：額度夠、要改程式檔、本輪還沒寫評估

「改派」＝fire 之後，同一個 turn 有 delegate（沒被拒、非子代理），或 20 分鐘內有。
這個數字只說「閘門有沒有讓我改派」，不說改派得對不對、成品好不好。
拿來決定：改派率接近 0 兩週以上 → 閘門只多一次往返，該拆或改做法（見提案）。

用法：python scripts/vault_ops/code_gate_report.py [--days 7] [--until YYYY-MM-DD] [--dir 資料夾]
輸出第一行是給 CHANGELOG 用的一句；沒有紀錄也 exit 0（閘門剛上線或這週沒觸發）。
"""
import argparse
import glob
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

TPE = timezone(timedelta(hours=8))
WINDOW = timedelta(minutes=20)


def load(dir_, start, end, source="cc"):
    rows = []
    for p in sorted(glob.glob(os.path.join(dir_, "code-gate_*.jsonl"))):
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    t = datetime.fromisoformat(str(r["t"]).replace("Z", "+00:00"))
                except (ValueError, KeyError, TypeError):
                    continue
                if start <= t.astimezone(TPE) < end:
                    r["_t"] = t
                    r["_source"] = source
                    rows.append(r)
    rows.sort(key=lambda r: r["_t"])
    return rows


def analyse(rows):
    fires = [r for r in rows if r.get("ev") == "fire"]
    passes = [r for r in rows if r.get("ev") == "pass"]
    deleg = [r for r in rows if r.get("ev") == "delegate"]
    ok_deleg = [d for d in deleg if not d.get("denied") and not d.get("sub")]
    agy = [r for r in rows if r.get("ev") == "agy-delegate"]
    ok_agy = [d for d in agy if not d.get("denied") and not d.get("sub")]
    nudges = [r for r in rows if r.get("ev") == "loop-nudge"]
    any_ok = ok_deleg + ok_agy
    nudge_switched = sum(1 for n in nudges if any(
        (d.get("turn") == n.get("turn") and d["_t"] >= n["_t"]) or n["_t"] <= d["_t"] <= n["_t"] + WINDOW for d in any_ok))
    switched = 0
    for f in fires:
        if any(d.get("turn") == f.get("turn") and d["_t"] >= f["_t"] for d in ok_deleg) or \
                any(f["_t"] <= d["_t"] <= f["_t"] + WINDOW for d in ok_deleg):
            switched += 1
    return {"fires": len(fires), "passes": len(passes), "switched": switched,
            "delegates": len(ok_deleg), "delegate_denied": sum(1 for d in deleg if d.get("denied")),
            "agy": len(ok_agy), "agy_denied": sum(1 for d in agy if d.get("denied")),
            "nudges": len(nudges), "nudge_switched": nudge_switched,
            "evals": [r for r in rows if r.get("ev") == "eval"],
            "eval_denies": sum(1 for r in rows if r.get("ev") == "eval-deny")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--until", help="YYYY-MM-DD（含當日），預設今天")
    ap.add_argument("--dir", default=os.path.join(os.path.expanduser("~"), ".claude", "gate-log"))
    ap.add_argument("--agy-dir", default=os.path.join(os.path.expanduser("~"), ".gemini", "engram-state", "gate-log"))
    a = ap.parse_args()
    end_day = (datetime.strptime(a.until, "%Y-%m-%d").replace(tzinfo=TPE) if a.until
               else datetime.now(TPE).replace(hour=0, minute=0, second=0, microsecond=0))
    end = end_day + timedelta(days=1)
    start = end - timedelta(days=a.days)
    rows = load(a.dir, start, end, "cc")
    if a.agy_dir and os.path.isdir(a.agy_dir):
        rows.extend(load(a.agy_dir, start, end, "agy"))
        rows.sort(key=lambda r: r["_t"])
    s = analyse(rows)
    span = f"{start:%m-%d}～{(end - timedelta(days=1)):%m-%d}"
    if not rows:
        print(f"寫碼閘（{span}）：無紀錄（閘門剛上線、這週沒新建大程式檔，或額度不夠沒觸發）")
        return 0
    rate = f"{s['switched']}/{s['fires']}" + (f"（{s['switched'] * 100 // s['fires']}%）" if s["fires"] else "")
    print(f"寫碼閘（{span}）：攔 {s['fires']} 次、被攔後改派 GPT {rate}、被攔後自己做 {s['passes']}、GPT 外派共 {s['delegates']}")
    print(f"- 外派被拒 {s['delegate_denied']} 次（參數或額度）")
    print(f"- agy 外派 {s['agy']} 次、被拒 {s['agy_denied']} 次；除錯迴圈提醒 {s['nudges']} 次、提醒後同輪或 20 分鐘內改派 {s['nudge_switched']} 次")
    counts = Counter((r["_source"], r.get("ev")) for r in rows if r.get("ev") in ("eval", "eval-deny"))
    breakdown = "；".join(f"{src.upper()} 擋 {counts[src, 'eval-deny']}／評估 {counts[src, 'eval']}" for src in ("cc", "agy"))
    print(f"- 外派評估閘：擋 {s['eval_denies']} 次、寫了評估的輪數 {len(s['evals'])}（理由對不對要人看，下列原句）（{breakdown}）")
    for r in s["evals"]:
        print(f"  - {r['_t'].astimezone(TPE):%m-%d %H:%M} {r.get('file')}：{r.get('text')}")
    for r in rows:
        if r.get("ev") in ("fire", "pass"):
            print(f"- {r['_t'].astimezone(TPE):%m-%d %H:%M} {r['ev']:<4} {r.get('file')}（{r.get('lines')} 行）")
    print("- 這個數字只說閘門有沒有讓我改派，不說改派得對不對；改派率接近 0 兩週以上＝閘門無效，該拆或改做法。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
