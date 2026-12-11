"""量 Claude Code 對話紀錄裡的「舊習慣」次數，回驗開發環境舊改新對照卡有沒有效。

2026-11-26 <使用者>「搬進知識庫，要寫文件讓agy也知道存這喔」。說明：[[10-操作手冊/IDE更新偵測與舊習慣回量]]。
對照卡：99-memory/ide_capabilities_delta.md 的 Claude Desktop 區段（每一條對應下面一個指標）。

只讀 ~/.claude/projects/**/*.jsonl（Claude Code 的對話紀錄，含子代理），不連網、不寫檔。
Antigravity 的對話紀錄不在這裡，本腳本不量 Antigravity。

用法：
  python -X utf8 scripts/ide_habit_count.py                          # 預設：11-11～11-26 基準 vs 11-27 起
  python -X utf8 scripts/ide_habit_count.py --periods 2026-11-11:2026-11-26 2026-11-27:2026-12-03
  python -X utf8 scripts/ide_habit_count.py --json

指標（每千則 assistant 訊息另算比率，因為各期對話量不同）：
  notread      Edit／Write 被拒「File has not been read yet」（只算 is_error 的工具結果）
  fg_sleep     前景 Bash 的 `sleep N`（不含 run_in_background）
  ps_sleep     PowerShell 的 Start-Sleep
  advisor      advisor 呼叫次數；另列「有 advisor 可用的 session 數」當分母
  ps_getcontent PowerShell 指令裡出現 Get-Content（讀檔該用 Read）
  webfetch_blocked 派工模型閘擋下 web-fetch 子代理（2026-11-26 起應為 0）
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import re
import sys

ROOT = Path.home() / ".claude" / "projects"
DEFAULT_PERIODS = ["2026-11-11:2026-11-26", "2026-11-27:2099-12-31"]
SLEEP_RE = re.compile(r"(?:^|[;&|\n]\s*)sleep\s+\d")
KEYS = ["notread", "fg_sleep", "ps_sleep", "advisor", "ps_getcontent", "webfetch_blocked"]


def parse_periods(raw: list[str]) -> list[tuple[str, str, str]]:
    out = []
    for r in raw:
        a, b = r.split(":")
        dt.date.fromisoformat(a)
        dt.date.fromisoformat(b)
        out.append((r, a, b))
    return out


def period_of(ts: str, periods) -> str | None:
    d = ts[:10]
    for name, a, b in periods:
        if a <= d <= b:
            return name
    return None


def new_bucket() -> dict:
    return {"files": set(), "assistant_msgs": 0, "advisor_sessions": set(), **{k: 0 for k in KEYS}}


def scan(periods) -> tuple[dict, int, int]:
    earliest = min(a for _, a, _ in periods)
    cut = dt.datetime.fromisoformat(earliest).timestamp()
    B = {name: new_bucket() for name, _, _ in periods}
    scanned = skipped = 0
    for f in ROOT.rglob("*.jsonl"):
        try:
            if f.stat().st_mtime < cut:
                continue
            fh = open(f, encoding="utf-8", errors="replace")
        except OSError:
            skipped += 1
            continue
        scanned += 1
        agent_type_by_id: dict[str, str] = {}
        with fh:
            for line in fh:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                ts = e.get("timestamp") or ""
                p = period_of(ts, periods) if ts else None
                if not p:
                    continue
                b = B[p]
                b["files"].add(str(f))
                att = e.get("attachment")
                if isinstance(att, dict) and att.get("type") == "advisor_tool" and att.get("available"):
                    b["advisor_sessions"].add(str(f))
                m = e.get("message")
                if not isinstance(m, dict):
                    continue
                if e.get("type") == "assistant":
                    b["assistant_msgs"] += 1
                content = m.get("content")
                if not isinstance(content, list):
                    continue
                for it in content:
                    if not isinstance(it, dict):
                        continue
                    kind = it.get("type")
                    if kind in ("tool_use", "server_tool_use"):
                        name = it.get("name") or ""
                        inp = it.get("input") or {}
                        if name == "advisor":
                            b["advisor"] += 1
                        if name == "Bash" and not inp.get("run_in_background"):
                            if SLEEP_RE.search(inp.get("command") or ""):
                                b["fg_sleep"] += 1
                        if name == "PowerShell":
                            cmd = inp.get("command") or ""
                            if re.search(r"\bStart-Sleep\b", cmd, re.I):
                                b["ps_sleep"] += 1
                            if re.search(r"\bGet-Content\b", cmd, re.I):
                                b["ps_getcontent"] += 1
                        if name in ("Agent", "Task") and it.get("id"):
                            agent_type_by_id[it["id"]] = inp.get("subagent_type") or ""
                    elif kind == "tool_result" and it.get("is_error"):
                        text = json.dumps(it.get("content"), ensure_ascii=False)
                        if "File has not been read yet" in text:
                            b["notread"] += 1
                        if "派工模型閘" in text and agent_type_by_id.get(it.get("tool_use_id")) == "web-fetch":
                            b["webfetch_blocked"] += 1
    return B, scanned, skipped


def report(B, scanned, skipped, as_json: bool) -> str:
    rows = {}
    for name, b in B.items():
        msgs = b["assistant_msgs"]
        rows[name] = {
            "sessions": len(b["files"]),
            "assistant_msgs": msgs,
            "advisor_available_sessions": len(b["advisor_sessions"]),
            **{k: b[k] for k in KEYS},
            **{f"{k}_per1k": round(b[k] * 1000 / msgs, 2) if msgs else None for k in KEYS},
        }
    if as_json:
        return json.dumps({"scanned_files": scanned, "skipped_files": skipped, "periods": rows},
                          ensure_ascii=False, indent=2)
    names = list(rows)
    lines = [f"掃描 {scanned} 份對話紀錄（略過 {skipped} 份讀不到的）；來源 {ROOT}",
             "| 指標 | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for k in ["sessions", "assistant_msgs", "advisor_available_sessions"]:
        lines.append(f"| {k} | " + " | ".join(str(rows[n][k]) for n in names) + " |")
    for k in KEYS:
        lines.append(f"| {k}（每千則） | " + " | ".join(
            f"{rows[n][k]}（{rows[n][k + '_per1k']}）" for n in names) + " |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--periods", nargs="+", default=DEFAULT_PERIODS, help="YYYY-MM-DD:YYYY-MM-DD，可多段")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    periods = parse_periods(args.periods)
    B, scanned, skipped = scan(periods)
    print(report(B, scanned, skipped, args.json))
    return 0


if __name__ == "__main__":
    sys.exit(main())
