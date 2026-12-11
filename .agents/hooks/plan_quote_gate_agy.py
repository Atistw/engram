"""PreToolUse hook: Antigravity 2.0 adapter reusing plan_quote_gate.py rules."""

from __future__ import annotations

import hashlib
import sys
from typing import Any

from agy_common import (
    PAYLOAD_HOOKS,
    extract_user_request,
    log_hook_error,
    read_agy_entries,
    read_payload,
    state_dir,
    write_output,
)


if str(PAYLOAD_HOOKS) not in sys.path:
    sys.path.insert(0, str(PAYLOAD_HOOKS))

import plan_quote_gate as pqg  # noqa: E402


def _last_human_turn(payload: dict[str, Any]) -> tuple[str, str]:
    """Return (turn_key, normalized_human_text) from transcript or lastUserInput."""
    transcript_path = str(payload.get("transcriptPath") or "")
    entries = read_agy_entries(transcript_path, tail_bytes=512 * 1024)
    for idx in range(len(entries) - 1, -1, -1):
        entry = entries[idx]
        if entry.get("type") == "USER_INPUT" and entry.get("source") == "USER_EXPLICIT":
            text = extract_user_request(str(entry.get("content") or ""))
            norm = pqg.normalize(text)
            if norm:
                step_idx = entry.get("step_index", idx)
                digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
                return f"step:{step_idx}:{digest}", norm

    fallback = extract_user_request(str(payload.get("lastUserInput") or ""))
    norm = pqg.normalize(fallback)
    if not norm:
        raise LookupError("no human prompt")
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
    return f"input:{digest}", norm


def _is_progress_only_update(steps: list[Any]) -> bool:
    """Allow subsequent status updates once step 0 is already completed/skipped."""
    if not steps or not isinstance(steps[0], dict):
        return False
    status = str(steps[0].get("status") or "")
    return status in ("done", "skipped")


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    tc = payload.get("toolCall")
    if not isinstance(tc, dict) or tc.get("name") != "update_steps":
        return {"decision": "allow"}

    args = tc.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}
    steps = args.get("steps")
    if not isinstance(steps, list) or not steps:
        return {"decision": "allow"}
    if _is_progress_only_update(steps):
        return {"decision": "allow"}

    key, human = _last_human_turn(payload)
    first = steps[0]
    title = first.get("title") if isinstance(first, dict) else None
    if isinstance(title, str):
        for quote in pqg.QUOTE.findall(title):
            text = pqg.normalize(quote)
            if len(text) >= 2 and text in human:
                return {"decision": "allow"}

    conv_id = str(payload.get("conversationId") or "").strip()
    if not conv_id:
        raise ValueError("missing conversationId")

    path = state_dir() / "plan_quote_gate.json"
    state = pqg.load_state(path)
    denied = state.setdefault(conv_id, [])
    if not isinstance(denied, list) or not all(isinstance(i, str) for i in denied):
        raise ValueError("invalid deny history")
    if key in denied:
        return {"decision": "allow"}

    denied.append(key)
    pqg.save_state(path, state)
    return {"decision": "deny", "reason": pqg.REASON}


def main() -> None:
    try:
        payload = read_payload()
        write_output(evaluate(payload))
    except Exception as exc:
        log_hook_error("plan_quote_gate", exc)
        write_output({"decision": "allow"})


if __name__ == "__main__":
    main()
