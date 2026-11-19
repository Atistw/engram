#!/usr/bin/env python3
"""PreToolUse hook（Skill）：入庫 skill 啟動時，提醒 Sonnet high 以上可降 medium。

設計理由：入庫整理通常不需要高 effort。
- 只在 skill 名稱以 -intake 結尾（例 transcript-intake、你自建的 xxx-intake；含 plugin 前綴，如 my-plugin:transcript-intake），
  主模型是 Sonnet，且本 session 目前 effort 為 high／xhigh／max 時，才注入一行提醒；不擋工具。
- effort 來源：~/.claude/effort-tier-trace.mods.json（effort-tier mod 每一步覆寫的單筆紀錄）。
  只在 sessionId 對得上本 session、且不是子代理寫的才採用；對不上就不提醒，並寫一行 mod-errors，
  避免無聲失敗。
- 主模型不是 Sonnet（例如 Opus、Haiku）一律不提醒，不留紀錄（那是正常情況）。
- 任何例外一律放行，寫 ~/.claude/mod-errors/intake_effort_nudge_<日期>.txt。
- 主模型的讀法沿用 dispatch_model_gate.py（同資料夾）。
關閉：從 settings.json 刪除這支 hook 的註冊。
"""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

LOG_DIR = Path(os.environ.get("ENGRAM_MOD_ERRORS") or Path.home() / ".claude" / "mod-errors")
TRACE = os.environ.get("ENGRAM_EFFORT_TRACE") or os.path.expanduser("~/.claude/effort-tier-trace.mods.json")
INTAKE = re.compile(r"(?:^|:)[A-Za-z0-9_-]*-intake$")
HIGH = {"high", "xhigh", "max"}

MESSAGE = (
    "🪙 入庫降檔提醒：這輪是入庫（{skill}），目前主模型 {model}、effort {effort}。"
    "入庫以可核對的整理為主，可先 /effort medium，做完切回 high（同一模型改 effort 不重置快取）。"
    "診斷訊號那一步要判斷：輕量題用 high，複雜人事照升級規則用 Opus。"
)


def note(kind, detail):
    print(f"intake_effort_nudge: {kind}: {detail}", file=sys.stderr)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / f"intake_effort_nudge_{datetime.now():%Y-%m-%d}.txt").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')}\t{kind}\t{detail}\n")
    except OSError:
        pass


def current_effort(session_id):
    """回 (effort 或 None, 原因)。"""
    try:
        with open(TRACE, encoding="utf-8") as f:
            lines = [l for l in f.read().splitlines() if l.strip()]
        d = json.loads(lines[-1])
    except Exception as e:  # 檔不存在、空檔、壞 JSON
        return None, f"追蹤檔讀不到（{type(e).__name__}）"
    if not session_id or d.get("sessionId") != session_id:
        return None, "追蹤檔最後一筆不是本 session 寫的"
    if d.get("agentId"):
        return None, "追蹤檔最後一筆是子代理寫的"
    to = d.get("to")
    if not isinstance(to, str):
        return None, f"追蹤檔 to 欄不是字串（{to!r}）"
    return to, ""


def decide(data):
    """回要注入的提醒文字，或 None。"""
    if data.get("tool_name") != "Skill":
        return None
    if data.get("agent_id"):  # 子代理叫的 skill 不提醒
        return None
    skill = str((data.get("tool_input") or {}).get("skill") or "")
    if not INTAKE.search(skill.strip()):
        return None
    import dispatch_model_gate as g

    model = g.main_model(data.get("transcript_path"))
    if not model:
        note("讀不到主模型，不提醒", skill)
        return None
    if "sonnet" not in model.lower():
        return None
    effort, why = current_effort(data.get("session_id"))
    if effort is None:
        note("讀不到本 session effort，不提醒", f"{skill}｜{why}")
        return None
    if effort.lower() not in HIGH:
        return None
    return MESSAGE.format(skill=skill, model=model, effort=effort)


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
        msg = decide(data)
    except Exception as e:
        note("例外，放行", f"{type(e).__name__}: {e}"[:200])
        return
    if not msg:
        return
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": msg}}
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
