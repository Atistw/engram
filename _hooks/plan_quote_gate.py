#!/usr/bin/env python3
"""PreToolUse：新任務清單第一項缺少這輪原話時，同一輪只擋一次。"""
import json
import os
import re
import string
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from hook_text import human_text

TOOL = "mcp__ccd_turn__update_plan"
QUOTE = re.compile(r"『([^『』]*)』")
REASON = (
    '任務清單第一項要寫「原題：『<使用者> 這輪原話節錄』→我理解成：…｜停在：…」，'
    '『』內須逐字出自 <使用者> 這輪訊息。'
)


def note(error):
    """不把 prompt 或檔案路徑抄進錯誤紀錄；寫不進去仍放行。"""
    try:
        log_dir = Path(os.environ.get("ENGRAM_MOD_ERRORS") or Path.home() / ".claude" / "mod-errors")
        log_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now().astimezone()
        with (log_dir / f"plan_quote_gate_{now:%Y-%m-%d}.txt").open("a", encoding="utf-8") as f:
            f.write(f"{now.isoformat(timespec='seconds')}\t例外，放行\t{type(error).__name__}\n")
    except Exception:
        pass


def normalize(text):
    return "".join(c for c in text if not (c.isspace() or c in string.punctuation
                                           or unicodedata.category(c).startswith("P")))


def last_human(path):
    last = None
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry.get("type") != "user" or entry.get("isMeta"):
                continue
            message = entry.get("message") or {}
            content = message.get("content")
            if isinstance(content, list):
                blocks = [block for block in content if isinstance(block, dict)]
                if any(block.get("type") == "tool_result" for block in blocks):
                    continue
                content = "".join(block["text"] for block in blocks
                                  if block.get("type") == "text" and isinstance(block.get("text"), str))
            text = human_text(content) if isinstance(content, str) else ""
            if not text:
                continue
            uuid = entry.get("uuid")
            key = f"uuid:{uuid}" if isinstance(uuid, str) and uuid else f"line:{number}"
            last = (key, normalize(text))
    if last is None:
        raise LookupError("no human prompt")
    return last


def load_state(path):
    try:
        with path.open(encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict):
        raise ValueError("invalid state")
    return state


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
            tmp = Path(f.name)
            json.dump(state, f, ensure_ascii=False)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def decide(data):
    if data.get("hook_event_name") != "PreToolUse" or data.get("tool_name") != TOOL:
        return None
    tool_input = data.get("tool_input") or {}
    items = tool_input.get("items")
    if tool_input.get("action") in ("advance", "done", "start") or not isinstance(items, list):
        return None
    key, human = last_human(data.get("transcript_path"))
    first = items[0] if items else None
    content = first.get("content") if isinstance(first, dict) else None
    if isinstance(content, str):
        for quote in QUOTE.findall(content):
            text = normalize(quote)
            if len(text) >= 2 and text in human:
                return None

    session = data.get("session_id")
    if not isinstance(session, str) or not session:
        raise ValueError("missing session_id")
    path = Path(os.environ.get("ENGRAM_HOOK_STATE_DIR") or Path.home() / ".claude" / "state") / "plan_quote_gate.json"
    state = load_state(path)
    denied = state.setdefault(session, [])
    if not isinstance(denied, list) or not all(isinstance(i, str) for i in denied):
        raise ValueError("invalid deny history")
    if key in denied:
        return None
    denied.append(key)
    save_state(path, state)
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": REASON}}


def main():
    try:
        output = decide(json.loads(sys.stdin.buffer.read().decode("utf-8")))
        if output is not None:
            sys.stdout.buffer.write((json.dumps(output, ensure_ascii=False) + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
    except Exception as error:
        note(error)


if __name__ == "__main__":
    main()
