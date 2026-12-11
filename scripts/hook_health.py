#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hook 健康掃描：找出對話紀錄裡 hook 報錯的腳本。

來源：<使用者> 2026-10-28 核可（[[10-操作手冊/修正提案/2026-10-28_工具宣稱上線的防漏]] ②）；
起因是 correction_stamp.py 10-22 上線後在 Windows 每次都當掉，CHANGELOG 仍寫「已上線」。

用法：
  python -I -X utf8 scripts/hook_health.py [--days 7] [--since YYYY-MM-DD --until YYYY-MM-DD]

做法（純讀取，不改任何檔）：
  掃 ~/.claude/projects/*/*.jsonl，取 attachment.type 含 hook 且含 error 的紀錄，
  依「hook 事件＋腳本名」彙總筆數、首次與最後日期（台北時間）、幾個 session。
  stderr 抓不到腳本名時，用 stderr 前 60 字當名稱。
  另讀 ~/.claude/mod-errors/<mod>_<YYYY-MM-DD>.txt（mod 的 .catch 自己寫的錯誤檔，第一行是當天累計次數）。
  mod 出錯時引擎只寫 debug 日誌、不進對話紀錄（2026-10-28 用 fail-probe 實測），所以 mod 要自己寫這個檔才看得到。
  另讀 ~/.claude/settings.json 掛的 hook 清單，逐支列「成功收據 N、報錯 M」（成功收據＝對話紀錄裡 hook_success 的 command 對到這支腳本）。
  2026-11-10（治理審查 Astra F2，<使用者> 核可）：零樣本不算健康。整段期間一筆 hook 紀錄都沒讀到 → exit 3「未知」。
限制：只抓會報錯的故障；不報錯但沒效果的抓不到。mod 沒寫錯誤檔的 hook 抓不到。
  沒有輸出的 hook（例如沒命中就不說話的）成功時不留紀錄，所以「成功收據 0」只代表沒看到，不代表壞了。
2026-12-03（<使用者>「直接動工」）：加跑 claude_env.py verify，本機與庫內正本不一致也算 exit 1。
exit 0＝有樣本且沒有報錯；exit 1＝有報錯（列在輸出）；exit 2＝參數錯；exit 3＝零樣本，結果未知。
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

TPE = timezone(timedelta(hours=8))
SCRIPT = re.compile(r"[\w.-]+\.(?:py|sh|ps1|mjs|js|tsx?)\b")


def long_path(p: Path) -> str:
    # Windows 路徑超過 260 字時要加 \\?\ 前綴才打得開
    s = str(p.resolve())
    if os.name == "nt" and len(s) >= 240 and not s.startswith("\\\\?\\"):
        return "\\\\?\\" + s
    return s


def configured_hooks(settings: Path):
    """回傳 [(事件, 腳本檔名)]；讀不到設定回空清單。"""
    try:
        d = json.loads(settings.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for ev, groups in (d.get("hooks") or {}).items():
        for g in groups:
            for h in g.get("hooks", []):
                m = SCRIPT.search(h.get("command") or "")
                if m:
                    out.append((ev, m.group(0)))
    return out


def configured_agy_hooks(hooks_json: Path):
    """回傳啟用的 [(群組, 事件, 腳本檔名)]。"""
    try:
        config = json.loads(hooks_json.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    out = []
    if not isinstance(config, dict):
        return out
    for group_name, group in config.items():
        if not isinstance(group, dict) or not group.get("enabled", True):
            continue
        for event, matchers in group.items():
            if not isinstance(matchers, list):
                continue
            for matcher in matchers:
                for hook in matcher.get("hooks", []):
                    m = SCRIPT.search(hook.get("command") or "")
                    if m:
                        out.append((group_name, event, m.group(0)))
    return out


def scan(root: Path, since: datetime, until: datetime, receipts=None):
    stats = defaultdict(lambda: {"n": 0, "first": None, "last": None, "sessions": set()})
    ok = 0
    receipts = receipts if receipts is not None else defaultdict(int)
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
                t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if not (since <= t < until):
                    continue
                if "error" not in ty:
                    ok += 1
                    m = SCRIPT.search(a.get("command") or "")
                    if m:
                        receipts[m.group(0)] += 1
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
            d = datetime.fromisoformat(day).replace(tzinfo=TPE)
            lines = f.read_text(encoding="utf-8").splitlines()
        except (ValueError, OSError):
            continue
        if not (since - timedelta(days=1) < d < until):
            continue
        counted = bool(lines and lines[0].strip().isdigit())
        err_lines = [ln for ln in (lines[1:] if counted else lines) if ln.strip()]
        n = int(lines[0]) if counted else len(err_lines)
        r = out.setdefault(mod, [0, day, day, ""])
        r[0] += n
        r[1] = min(r[1], day)
        r[2] = max(r[2], day)
        if err_lines:
            last = err_lines[-1]
            if "\t" in last:
                detail = "｜".join(last.split("\t")[1:]).strip()
            else:
                fields = last.split(maxsplit=1)
                detail = fields[1] if len(fields) == 2 else last.strip()
            r[3] = (detail or last.strip())[:120]
    return out


def env_drift(cmd, timeout=180):
    """跑 claude_env.py verify，回傳「[失敗]」各行。本機 ~/.claude 與庫內正本不一致時，hook 會默默跑舊版（2026-12-03：安裝比同步早一分鐘，redline_guard 沒裝上）。"""
    import subprocess
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return [f"[失敗] 跑不起 verify：{type(e).__name__}"]
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("[失敗]")]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--root", default=str(Path.home() / ".claude" / "projects"))
    ap.add_argument("--mod-errors", default=str(Path.home() / ".claude" / "mod-errors"))
    ap.add_argument("--settings", default=str(Path.home() / ".claude" / "settings.json"))
    ap.add_argument("--agy-errors", default=str(Path.home() / ".gemini" / "engram-state" / "hook-errors"))
    ap.add_argument("--agy-hooks", default=str(Path(__file__).resolve().parents[2] / ".agents" / "hooks.json"))
    ap.add_argument("--skip-env", action="store_true", help="不跑 claude_env.py verify（測試用）")
    a = ap.parse_args()
    now = datetime.now(TPE)
    try:
        until = datetime.fromisoformat(a.until).replace(tzinfo=TPE) + timedelta(days=1) if a.until else now
        since = datetime.fromisoformat(a.since).replace(tzinfo=TPE) if a.since else until - timedelta(days=a.days)
    except ValueError as e:
        print(f"日期格式錯：{e}", file=sys.stderr)
        return 2

    receipts = defaultdict(int)
    stats, ok, skipped = scan(Path(a.root), since, until, receipts)
    total = sum(s["n"] for s in stats.values())
    print(f"hook 健康掃描 {since:%Y-%m-%d}～{(until - timedelta(seconds=1)):%Y-%m-%d}：報錯 {total} 筆、正常 {ok} 筆")
    for (ev, name), s in sorted(stats.items(), key=lambda kv: -kv[1]["n"]):
        print(f"- {name}｜{ev}｜{s['n']} 筆｜{s['first'].astimezone(TPE):%m-%d}～{s['last'].astimezone(TPE):%m-%d}｜{len(s['sessions'])} 個 session")
    if skipped:
        print(f"讀不到 {len(skipped)} 個檔：{', '.join(skipped[:5])}")
    hooks = configured_hooks(Path(a.settings))
    if hooks:
        errs = defaultdict(int)
        for (_, name), s in stats.items():
            errs[name] += s["n"]
        print("已掛的 hook（成功收據／報錯；沒輸出的 hook 成功時不留紀錄，收據 0 只代表沒看到）：")
        for ev, name in hooks:
            print(f"- {name}｜{ev}｜收據 {receipts.get(name, 0)}｜報錯 {errs.get(name, 0)}")

    agy_config = Path(a.agy_hooks)
    if agy_config.is_file() and agy_config.stat().st_size:
        print("Antigravity 已掛載 hook：")
        for group, ev, name in configured_agy_hooks(agy_config):
            print(f"- {name}｜{ev}｜{group}")

    def report_errors(label, folder):
        errors = scan_mods(Path(folder), since, until)
        count = sum(r[0] for r in errors.values())
        print(f"{label} 錯誤檔：報錯 {count} 筆")
        for name, (n, d0, d1, last) in sorted(errors.items(), key=lambda kv: -kv[1][0]):
            print(f"- {name}｜{n} 筆｜{d0[5:]}～{d1[5:]}｜最近：{last}")
        return count

    mod_total = report_errors("mod", a.mod_errors)
    agy_total = report_errors("Antigravity hook", a.agy_errors)
    env_cmd = [sys.executable, "-X", "utf8", str(Path(__file__).resolve().parents[1] / "claude-env" / "claude_env.py"), "verify"]
    drift = [] if a.skip_env else env_drift(env_cmd)
    print(f"本機環境與庫內正本（claude_env.py verify）：不一致 {len(drift)} 項" + ("，修法：python scripts/claude-env/claude_env.py install" if drift else ""))
    for ln in drift:
        print(f"- {ln}")
    if total or mod_total or agy_total or drift:
        return 1
    if ok == 0:
        print("⚠️ 零樣本：這段期間沒讀到任何 hook 紀錄，結果是「未知」，不是「健康」")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
