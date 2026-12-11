"""PreInvocation / PostToolUse / PostInvocation adapter reusing circuit_breaker.py."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from agy_common import (
    PAYLOAD_HOOKS,
    delegate_name,
    extract_user_request,
    inject_system_message,
    is_nonhuman_notice,
    log_hook_error,
    read_agy_entries,
    read_payload,
    state_dir,
    write_output,
)


if str(PAYLOAD_HOOKS) not in sys.path:
    sys.path.insert(0, str(PAYLOAD_HOOKS))

import circuit_breaker as cb  # noqa: E402
from hook_text import human_text  # noqa: E402


def _safe_session_id(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", raw.strip())
    if not cleaned or cb.WINDOWS_DEVICE.fullmatch(cleaned):
        return "default"
    return cleaned[:96]


def _state_path(conv_id: str) -> Path:
    return state_dir() / "breaker" / f"{_safe_session_id(conv_id)}.json"


def _load(path: Path) -> dict[str, Any]:
    state = cb.load_state(path)
    state.setdefault("pendingNotice", False)
    state.setdefault("lastPromptSig", "")
    return state


def _extract_tool_output(payload: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    err = payload.get("error")
    if isinstance(err, str) and err.strip():
        texts.append(err)
    resp = payload.get("toolResponse") or payload.get("tool_response")
    if resp is not None:
        texts.extend(cb.strings(resp))
        if not isinstance(resp, str):
            texts.append(json.dumps(resp, ensure_ascii=False))

    transcript_path = str(payload.get("transcriptPath") or "")
    step_idx = payload.get("stepIdx")
    if transcript_path:
        entries = read_agy_entries(transcript_path, tail_bytes=256 * 1024)
        for entry in reversed(entries):
            if step_idx is not None and entry.get("step_index") == step_idx:
                c = entry.get("content")
                if isinstance(c, str) and c.strip():
                    texts.append(c)
                break
        else:
            # Fallback: inspect last non-user non-model tool output entry if present
            for entry in reversed(entries[-5:]):
                if entry.get("type") not in ("USER_INPUT", "PLANNER_RESPONSE"):
                    c = entry.get("content")
                    if isinstance(c, str) and c.strip():
                        texts.append(c)
                    break
    return texts


def _record_rejection(state: dict[str, Any], hit: bool) -> bool:
    state["rejections"] = state["rejections"] + 1 if hit else 0
    if state["rejections"] < 2:
        return False
    state["triggers"].append({
        "時間": datetime.now().astimezone().isoformat(timespec="seconds"),
        "原因": "擋回",
    })
    state["rejections"] = state["refutations"] = 0
    return True


def _user_turn_marker(payload: dict[str, Any]) -> Any:
    entries = read_agy_entries(str(payload.get("transcriptPath") or ""))
    users = [entry for entry in entries if entry.get("source") == "USER_EXPLICIT"]
    if not users:
        return None
    step = users[-1].get("step_index")
    return ("count", len(users)) if step is None else ("step", step)


def _handle_pre_invocation(payload: dict[str, Any], path: Path) -> dict[str, Any]:
    state = _load(path)
    trigger = False
    dirty = False

    if state.get("pendingNotice"):
        state["pendingNotice"] = False
        trigger = True
        dirty = True

    raw_last = str(payload.get("lastUserInput") or "")
    inv_num = payload.get("invocationNum")
    if is_nonhuman_notice(raw_last):
        rejected = bool(cb.REJECTED.search(raw_last))
        if rejected or cb.CONFIRMED.search(raw_last):
            digest = hashlib.sha256(raw_last.encode("utf-8")).hexdigest()
            seen = state.get("noticeSigs") or []
            if digest not in seen:
                state["noticeSigs"] = [*seen, digest][-128:]
                trigger = _record_rejection(state, rejected) or trigger
                dirty = True
    elif inv_num is None or int(inv_num) <= 1:
        raw_input = extract_user_request(raw_last)
        text = human_text(raw_input) if raw_input else ""
        if text:
            init_steps = payload.get("initialNumSteps", "")
            marker = _user_turn_marker(payload)
            sig = hashlib.sha256(f"{init_steps}:{marker}:{text}".encode("utf-8")).hexdigest()[:16]
            if sig != state.get("lastPromptSig"):
                state["lastPromptSig"] = sig
                hit = any(word in text for word in cb.REFUTATION_WORDS)
                state["refutations"] = state["refutations"] + 1 if hit else 0
                dirty = True
                if state["refutations"] >= 2:
                    state["triggers"].append(
                        {
                            "時間": datetime.now().astimezone().isoformat(timespec="seconds"),
                            "原因": "推翻",
                        }
                    )
                    state["refutations"] = 0
                    state["rejections"] = 0
                    trigger = True

    if dirty:
        cb.save_state(path, state)
    return inject_system_message(cb.CONTEXT) if trigger else {}


def _handle_post_tool_use(payload: dict[str, Any], path: Path) -> dict[str, Any]:
    tc = payload.get("toolCall")
    if not isinstance(tc, dict):
        return {}
    tool_name = str(tc.get("name") or "")
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    if tool_name not in ("invoke_subagent", "call_mcp_tool", "swarm") and not delegate_name(tool_name, args):
        return {}

    texts = _extract_tool_output(payload)
    if not texts:
        return {}

    hit: bool | None = None
    if any(cb.REJECTED.search(t) for t in texts):
        hit = True
    elif any(cb.CONFIRMED.search(t) for t in texts):
        hit = False
    if hit is None:
        return {}

    state = _load(path)
    if _record_rejection(state, hit):
        state["pendingNotice"] = True
    cb.save_state(path, state)
    return {}


def _handle_post_invocation(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    state = _load(path)
    if not state.get("pendingNotice"):
        return {}
    state["pendingNotice"] = False
    cb.save_state(path, state)
    return inject_system_message(cb.CONTEXT)


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    event = str(payload.get("hookEventName") or "")
    conv_id = str(payload.get("conversationId") or "default")
    path = _state_path(conv_id)

    if event == "PreInvocation":
        return _handle_pre_invocation(payload, path)
    if event == "PostToolUse":
        return _handle_post_tool_use(payload, path)
    if event == "PostInvocation":
        return _handle_post_invocation(path)
    return {}


def main() -> None:
    try:
        payload = read_payload()
        write_output(evaluate(payload))
    except Exception as exc:
        log_hook_error("circuit_breaker", exc)
        write_output({})


if __name__ == "__main__":
    main()
