#!/usr/bin/env python3
"""PostToolUse hook（matcher：Read|Edit|Write）：碰到修正log 檔時才注入一行「本輪模型／檔位」，供寫末欄時直接抄，不用猜。

只在工具輸入的 file_path 含「修正log」時輸出，其他檔一律不輸出（不佔上下文）。
寫修正log 前一定會先 Read，所以時間點夠早；Edit／Write 後再附一次，填錯可當場改。

模型：從 transcript 最近一則 assistant 訊息的 model 欄位取。
檔位：~/.claude/effort-tier-trace.mods.json 最近一筆的 to；附事件時間，讓讀的人看得出新舊。
查不到就寫「未知」，不編；沒裝 effort-tier（沒有追蹤檔）時檔位一律「未知」，腳本照常結束。
只讀檔，不寫檔、不連網。
"""
import json
import os
import sys
from datetime import datetime, timezone

TAIL_BYTES = 400_000


def last_model(path):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            raw = f.read().decode("utf-8", errors="ignore")
    except OSError:
        return ""
    model = ""
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        m = (e.get("message") or {}).get("model")
        if e.get("type") == "assistant" and m:
            model = m
    return model


def effort(session_id):
    p = os.path.expanduser("~/.claude/effort-tier-trace.mods.json")
    try:
        with open(p, encoding="utf-8") as f:
            line = [l for l in f.read().splitlines() if l.strip()][-1]
        d = json.loads(line)
        if not session_id or d.get("sessionId") != session_id:
            return "未知（追蹤檔不是本 session 寫的）"
        if d.get("agentId"):
            return "未知（追蹤檔最後一筆是子代理）"
        at = datetime.fromisoformat(d["at"].replace("Z", "+00:00"))
        mins = int((datetime.now(timezone.utc) - at).total_seconds() // 60)
        return f"{d.get('to') or '未知'}（追蹤檔事件距今 {mins} 分鐘）"
    except Exception:
        return "未知"


def main():
    # Windows 預設主控台編碼（cp950、cp1252）印不出 emoji 與部分中文，hook 會當掉；一律改用 UTF-8 輸出
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        # stdin 也要指定 UTF-8：Windows 預設 cp950，中文路徑會解析失敗而當成空輸入
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    tool_input = data.get("tool_input")
    path = str((tool_input if isinstance(tool_input, dict) else {}).get("file_path", ""))
    if "修正log" not in path.replace("\\", "/"):
        return
    model = last_model(str(data.get("transcript_path", ""))) or "未知（新 session 尚無 assistant 訊息）"
    msg = f"🏷️ 修正log 末欄可抄：{model}／effort {effort(data.get('session_id'))}。子代理犯錯記子代理的模型。"
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
