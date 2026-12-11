"""Shared helpers for Antigravity 2.0 thin governance hook adapters."""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import re
import sys
from typing import Any


VAULT_ROOT = Path(__file__).resolve().parents[2]
PAYLOAD_HOOKS = VAULT_ROOT / "_hooks"

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_META_TAIL_RE = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)\b.*",
    re.DOTALL,
)
_TAIPEI_TZ = datetime.timezone(datetime.timedelta(hours=8))


def state_dir() -> Path:
    override = os.environ.get("AGY_STATE_DIR", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".gemini" / "engram-state"


def read_payload() -> dict[str, Any]:
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def write_output(data: dict[str, Any]) -> None:
    encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def inject_system_message(text: str) -> dict[str, Any]:
    """Return a pure systemMessage step without metadata (metadata drops the payload on AGY 2.0)."""
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": text,
                }
            }
        ]
    }


def log_hook_error(hook_name: str, exc: BaseException) -> None:
    try:
        now = datetime.datetime.now(_TAIPEI_TZ)
        err_dir = state_dir() / "hook-errors"
        err_dir.mkdir(parents=True, exist_ok=True)
        path = err_dir / f"{hook_name}_{now.date().isoformat()}.txt"
        msg = str(exc).replace("\r", "\\r").replace("\n", "\\n")[:300]
        line = f"{now.isoformat(timespec='seconds')}\t{type(exc).__name__}\t{msg}\n"
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def unwrap_arg(val: Any) -> Any:
    """Decode Antigravity transcript tool_calls[].args double-encoded JSON strings."""
    if not isinstance(val, str):
        return val
    s = val.strip()
    if not s:
        return val
    looks_json = (
        (s.startswith('"') and s.endswith('"'))
        or (s.startswith("{") and s.endswith("}"))
        or (s.startswith("[") and s.endswith("]"))
        or s in ("true", "false", "null")
    )
    if not looks_json:
        return val
    try:
        return json.loads(s)
    except ValueError:
        return val


def delegate_name(tool_name: str, args: dict[str, Any]) -> str:
    if tool_name == "call_mcp_tool":
        name = args.get("ToolName")
        return name if name in ("gpt_delegate", "claude_delegate", "qwen_delegate") else ""
    if tool_name.startswith("mcp_"):
        for name in ("gpt_delegate", "claude_delegate", "qwen_delegate"):
            if tool_name.endswith("_" + name):
                return name
    return ""


def is_nonhuman_notice(text: str) -> bool:
    return any(marker in text for marker in ("<SYSTEM_MESSAGE>", "[Message]", "sender=", "<task-notification"))


def extract_user_request(content: str) -> str:
    if not isinstance(content, str):
        return ""
    m = _USER_REQ_RE.search(content)
    if m:
        return m.group(1).strip()
    cleaned = _META_TAIL_RE.sub("", content)
    return cleaned.strip()


def read_agy_entries(
    transcript_path: str,
    tail_bytes: int = 3 * 1024 * 1024,
) -> list[dict[str, Any]]:
    """Read tail of Antigravity transcript JSONL safely, returning parsed dicts in order."""
    if not transcript_path:
        return []
    path = Path(transcript_path)
    if not path.is_file():
        return []
    with path.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        start = max(0, size - tail_bytes)
        f.seek(start)
        raw = f.read()
    if start:
        raw = raw.partition(b"\n")[2]
    entries: list[dict[str, Any]] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if isinstance(obj, dict):
            entries.append(obj)
    return entries
