#!/usr/bin/env python3
"""PreToolUse hook（Agent|Task）：派工時檢查「選的模型」，別讓貴的模型做基礎活。

2026-11-10 <使用者> 核可（取代 usage-band 的「先寫估算行」閘）：
- 主模型是 Opus 或 Fable，而這個子代理會用 Opus／Fable 跑，就擋下來請它改指定 sonnet／haiku。
- 「會用 Opus／Fable 跑」＝ model 參數寫 opus／fable；或沒寫 model，且該類型的定義檔沒有 model: 行（會跟著主模型）。
- 真的需要判斷力：description 或 prompt 寫「選 Opus 因為…」（或「選 Fable 因為…」）就放行。
- verifier 與抗辯三方（skeptic、red-team、simplifier）豁免：各有規則指定要派。
- 任何例外、讀不到主模型，一律放行（fail open），不擋正常工作。
- 2026-11-10 <使用者> 核可（驗收發現新 session 第一輪沒擋）：放行要留紀錄。讀不到主模型或出例外時，
  寫一行到 ~/.claude/mod-errors/dispatch_model_gate_<日期>.txt，hook_health.py 會掃到。
  主模型先看最近一則主 session assistant；新 session 還沒有時，退回啟動時寫的 model 附件。
- 2026-11-26 <使用者> 核可（提案 10-操作手冊/修正提案/2026-11-26_派工閘放行讀網頁助手 選 A）：
  web-fetch 是讀網頁的唯一途徑，沒寫 model 會被擋時，改成放行並自動補 model: "sonnet"（updatedInput）。
"""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

LOG_DIR = Path(os.environ.get("ENGRAM_MOD_ERRORS") or Path.home() / ".claude" / "mod-errors")


def note(kind, detail):
    """放行留紀錄；寫不進去也不影響放行。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / f"dispatch_model_gate_{datetime.now():%Y-%m-%d}.txt").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')}\t{kind}\t{detail}\n")
    except OSError:
        pass

EXEMPT = {"verifier", "skeptic", "red-team", "simplifier"}
AUTO_SONNET = {"web-fetch"}  # 會被擋且沒寫 model 時，自動補 sonnet 放行
EXPENSIVE = re.compile(r"opus|fable|mythos", re.I)
CHEAP = re.compile(r"sonnet|haiku", re.I)
REASON = re.compile(r"選\s?(?:Opus|Fable|opus|fable)\s?(?:是)?因為|需要\s?(?:Opus|Fable|opus|fable)\s?(?:是)?因為")
TAIL_BYTES = 400_000


def main_model(transcript_path):
    """先讀尾段；尾段找不到（新 session 開頭的 API 請求紀錄很大，model 附件會落在尾段之外）再整份讀。"""
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, 2)
            start = max(0, f.tell() - TAIL_BYTES)
            f.seek(start)
            model = scan_model(f.read().decode("utf-8", errors="ignore"))
            if model or start == 0:
                return model
            f.seek(0)
            return scan_model(f.read().decode("utf-8", errors="ignore"))
    except (OSError, TypeError):
        return ""


def scan_model(raw):
    model = ""
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or e.get("isSidechain"):
            continue
        if e.get("type") == "assistant":
            m = (e.get("message") or {}).get("model")
        elif e.get("type") == "attachment" and (e.get("attachment") or {}).get("type") == "model":
            m = ((e.get("attachment") or {}).get("identity") or {}).get("modelId")
        else:
            continue
        if m and m != "<synthetic>":
            model = m
    return model


def defined_model(agent_type, cwd):
    """回傳定義檔裡的 model 值；沒有定義檔或沒有 model 行回 None。"""
    homes = [Path.home() / ".claude" / "agents"]
    if cwd:
        homes.insert(0, Path(cwd) / ".claude" / "agents")
    for d in homes:
        p = d / f"{agent_type}.md"
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        fm = text.split("---", 2)[1] if text.startswith("---") else ""
        m = re.search(r"^model:\s*(\S+)", fm, re.M)
        return m.group(1) if m else None
    return None


def decide(data):
    """回傳擋下的理由字串；放行回 None。"""
    if data.get("tool_name") not in ("Agent", "Task"):
        return None
    inp = data.get("tool_input") or {}
    agent_type = inp.get("subagent_type") or "general-purpose"
    if agent_type in EXEMPT:
        return None
    tp = data.get("transcript_path")
    main = main_model(tp)
    if not main:
        try:
            size = os.path.getsize(tp)
        except (OSError, TypeError):
            size = "無檔"
        note("讀不到主模型，放行", f"{agent_type}｜model={inp.get('model') or '-'}｜transcript {size} bytes")
        return None
    if not EXPENSIVE.search(main):
        return None
    text = f"{inp.get('description') or ''}\n{inp.get('prompt') or ''}"
    if REASON.search(text):
        return None
    chosen = inp.get("model") or ""
    if agent_type == "fork":
        runs_on = main
    elif chosen:
        runs_on = chosen
    else:
        runs_on = defined_model(agent_type, data.get("cwd")) or main
    if CHEAP.search(runs_on) or not EXPENSIVE.search(runs_on):
        return None
    tip = (
        "fork 一律用主模型；基礎活改派 general-purpose 並指定 model: \"sonnet\" 或 \"haiku\"。"
        if agent_type == "fork"
        else "基礎活（搜尋、整理、批次改檔、計數、照規格實作）請加 model: \"sonnet\" 或 \"haiku\" 再送。"
    )
    return (
        f"派工模型閘：主模型 {main}，這個 {agent_type} 子代理會用 {runs_on} 跑。{tip}"
        "真的需要判斷力（人事、政治、架構取捨、根因），在 description 寫「選 Opus 因為…」一句再送。"
    )


def auto_sonnet(data, reason):
    """會被擋的 web-fetch 且沒寫 model：回傳補上 sonnet 的新輸入；其他情況回 None。"""
    inp = data.get("tool_input") or {}
    if reason and inp.get("subagent_type") in AUTO_SONNET and not inp.get("model"):
        return {**inp, "model": "sonnet"}
    return None


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
        reason = decide(data)
        patched = auto_sonnet(data, reason)
    except Exception as e:
        note("例外，放行", f"{type(e).__name__}: {e}"[:200])
        return
    if not reason:
        return
    if patched:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                      "permissionDecisionReason": "派工模型閘：web-fetch 沒寫 model，自動補 sonnet",
                                      "updatedInput": patched}}
        sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
        return
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                  "permissionDecisionReason": reason}}
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
