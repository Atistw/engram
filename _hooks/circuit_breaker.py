#!/usr/bin/env python3
"""UserPromptSubmit／PostToolUse：同一種訊號連兩次時注入熔斷提醒。"""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from hook_text import human_text

REFUTATION_WORDS = ("等等", "不是這個", "你還記得", "初衷", "一開始要", "怎麼變成", "重做", "還是不對")
TOOLS = re.compile(r"Agent|Task|mcp__usage-band__.*")
REJECTED = re.compile(r'\bREFUTED\b|"status"\s*:\s*"blocked"')
CONFIRMED = re.compile(r"\bCONFIRMED\b")
CONTEXT = (
    "⛔ 熔斷：已連 2 次被推翻／擋回。這輪只做三件事：①原題（引 <使用者> 原話）"
    "②試過什麼、各自為何不行 ③卡在哪、要 <使用者> 決定什麼。不出新版、不再外派。"
)
COUNTERS = ("refutations", "rejections")
WINDOWS_DEVICE = re.compile(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", re.IGNORECASE)


def note(error):
    """不記 prompt／工具回覆。寫不進去仍放行。"""
    try:
        log_dir = Path(os.environ.get("ENGRAM_MOD_ERRORS") or Path.home() / ".claude" / "mod-errors")
        log_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now().astimezone()
        with (log_dir / f"circuit_breaker_{now:%Y-%m-%d}.txt").open("a", encoding="utf-8") as f:
            f.write(f"{now.isoformat(timespec='seconds')}\t例外，放行\t{type(error).__name__}\n")
    except Exception:
        pass


def load_state(path):
    try:
        with path.open(encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        return {"refutations": 0, "rejections": 0, "triggers": []}
    if not isinstance(state["triggers"], list) or any(
        type(state[key]) is not int or state[key] < 0 for key in COUNTERS
    ):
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


def strings(value):
    """工具結果包在文字欄位時，也檢查 JSON 逸出之前的原始文字。"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        children = value.values() if isinstance(value, dict) else value
        for child in children:
            yield from strings(child)


def signal(data, event):
    """回傳 (計數欄位, 是否命中)；無關的事件不讀寫狀態。"""
    if event == "UserPromptSubmit":
        text = human_text(data["prompt"])
        if text:
            return "refutations", any(word in text for word in REFUTATION_WORDS)
    elif event == "PostToolUse" and TOOLS.fullmatch(data.get("tool_name", "")):
        response = data.get("tool_response")
        text = json.dumps(response, ensure_ascii=False) if not isinstance(response, str) else response
        if REJECTED.search(text) or any(REJECTED.search(s) for s in strings(response)):
            return "rejections", True
        if CONFIRMED.search(text) or any(CONFIRMED.search(s) for s in strings(response)):
            return "rejections", False
    return None


def handle(data):
    event = data.get("hook_event_name")
    change = signal(data, event)
    if change is None:
        return None
    session = data.get("session_id")
    if (not isinstance(session, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", session)
            or WINDOWS_DEVICE.fullmatch(session)):
        raise ValueError("invalid session_id")
    directory = Path(os.environ.get("ENGRAM_HOOK_STATE_DIR") or Path.home() / ".claude" / "state")
    path = directory / "breaker" / f"{session}.json"
    state = load_state(path)
    key, hit = change
    state[key] = state[key] + 1 if hit else 0
    reached = [k for k in COUNTERS if state[k] >= 2]
    if reached:
        state["triggers"].append({"時間": datetime.now().astimezone().isoformat(timespec="seconds"),
                                  "原因": "／".join("推翻" if k == "refutations" else "擋回" for k in reached)})
        state.update(dict.fromkeys(COUNTERS, 0))
    save_state(path, state)
    if reached:
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": CONTEXT}}
    return None


def main():
    try:
        output = handle(json.loads(sys.stdin.buffer.read().decode("utf-8")))
        if output is not None:
            sys.stdout.buffer.write((json.dumps(output, ensure_ascii=False) + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
    except Exception as error:
        note(error)


if __name__ == "__main__":
    main()
