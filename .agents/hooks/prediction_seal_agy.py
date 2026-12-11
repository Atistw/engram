"""PreInvocation / Stop hook: Antigravity 2.0 adapter reusing _hooks/prediction_seal/prediction_seal.py."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

from agy_common import (
    VAULT_ROOT,
    extract_user_request,
    log_hook_error,
    read_agy_entries,
    read_payload,
    state_dir,
    write_output,
)


SCRIPTS_DIR = VAULT_ROOT / "_hooks" / "prediction_seal"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _load_pseal():
    os.environ.setdefault("ENGRAM_VAULT", str(VAULT_ROOT))
    os.environ.setdefault("PSEAL_ERRDIR", str(state_dir() / "hook-errors"))
    import prediction_seal as ps  # noqa: E402

    ps.ERRDIR = Path(os.environ.get("PSEAL_ERRDIR") or state_dir() / "hook-errors")
    ps.SHOWN = ps.ERRDIR / "prediction_seal_shown.txt"
    ps.BADSEEN = ps.ERRDIR / "prediction_seal_badlines.txt"
    if os.environ.get("PSEAL_STORE"):
        ps.STORE = Path(os.environ["PSEAL_STORE"])
    if os.environ.get("PSEAL_CONFIG"):
        ps.CONFIG = Path(os.environ["PSEAL_CONFIG"])
    return ps


def _seen_path() -> Path:
    return state_dir() / "pseal_seen_turns.json"


def _already_processed_turn(conv_id: str, sig: str) -> bool:
    p = _seen_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    if data.get(conv_id) == sig:
        return True
    data[conv_id] = sig
    # Keep file compact
    if len(data) > 200:
        keys = list(data.keys())[-100:]
        data = {k: data[k] for k in keys}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return False


def _last_agy_reply(transcript_path: str) -> str:
    entries = read_agy_entries(transcript_path, tail_bytes=2 * 1024 * 1024)
    if not entries:
        return ""
    turn_start = 0
    for i in range(len(entries) - 1, -1, -1):
        e = entries[i]
        if e.get("type") == "USER_INPUT" and e.get("source") == "USER_EXPLICIT":
            turn_start = i + 1
            break
    reply = ""
    for e in entries[turn_start:]:
        if e.get("type") == "PLANNER_RESPONSE" and e.get("source") == "MODEL":
            c = e.get("content")
            if isinstance(c, str) and c.strip():
                reply = c
    return reply


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    event = str(payload.get("hookEventName") or "")
    conv_id = str(payload.get("conversationId") or "").strip()
    if not conv_id:
        return {}

    ps = _load_pseal()

    if event == "PreInvocation":
        inv_num = payload.get("invocationNum")
        if inv_num is not None and int(inv_num) > 1:
            return {}
        prompt = extract_user_request(str(payload.get("lastUserInput") or "")).strip()
        if not prompt:
            return {}
        init_steps = payload.get("initialNumSteps", "")
        sig = hashlib.sha256(f"{init_steps}:{prompt}".encode("utf-8")).hexdigest()[:16]
        if _already_processed_turn(conv_id, sig):
            return {}
        ps.hook_prompt({"session_id": conv_id, "prompt": prompt})
        return {}

    if event == "Stop":
        if payload.get("continuationActive"):
            return {}
        text = _last_agy_reply(str(payload.get("transcriptPath") or ""))
        if not text:
            return {}
        for step in (ps.stop_seal_text, ps.stop_guess, ps.stop_probs, ps.stop_lint):
            try:
                step(text, conv_id)
            except Exception as exc:
                ps.log_err(f"stop.{step.__name__}", f"{type(exc).__name__}: {exc}")
        return {}

    return {}


def main() -> None:
    try:
        payload = read_payload()
        write_output(evaluate(payload))
    except Exception as exc:
        log_hook_error("prediction_seal", exc)
        write_output({})


if __name__ == "__main__":
    main()
