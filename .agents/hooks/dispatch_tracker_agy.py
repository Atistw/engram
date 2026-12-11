"""Cross-session dispatch tracker hook for Antigravity 2.0 dispatch_board MCP App."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Any

from agy_common import (
    delegate_name,
    extract_user_request,
    is_nonhuman_notice,
    log_hook_error,
    read_agy_entries,
    read_payload,
    state_dir,
    write_output,
)


_TAIPEI_TZ = datetime.timezone(datetime.timedelta(hours=8))
_MAX_SESSIONS = 30
_MAX_DISPATCHES = 12
_ORIG_TOPIC_RE = re.compile(r"原題：『([^『』]{1,80})』")


def _now_iso() -> str:
    return datetime.datetime.now(_TAIPEI_TZ).isoformat(timespec="seconds")


def _board_path() -> Path:
    return state_dir() / "dispatch-board" / "sessions.json"


def _load_board(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "updatedAt": _now_iso(), "sessions": {}}


def _save_board(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sessions = data.get("sessions") or {}
    if len(sessions) > _MAX_SESSIONS:
        ordered = sorted(
            sessions.items(),
            key=lambda kv: str((kv[1] or {}).get("updatedAt") or ""),
            reverse=True,
        )[:_MAX_SESSIONS]
        data["sessions"] = dict(ordered)
    data["updatedAt"] = _now_iso()
    tmp: Path | None = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
            tmp = Path(f.name)
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _short_cwd(cwd: str) -> str:
    norm = cwd.replace("\\", "/").rstrip("/")
    return norm.rsplit("/", 1)[-1] if norm else ""


def _one_line(text: str, limit: int = 80) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1] + "…"


def _ensure_session(board: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    conv_id = str(payload.get("conversationId") or "unknown").strip() or "unknown"
    sessions = board.setdefault("sessions", {})
    now = _now_iso()
    sess = sessions.get(conv_id)
    if not isinstance(sess, dict):
        sess = {
            "id": conv_id,
            "title": "",
            "lastPrompt": "",
            "status": "working",
            "model": "",
            "cwd": "",
            "steps": [],
            "dispatches": [],
            "lastSummary": "",
            "startedAt": now,
            "updatedAt": now,
        }
        sessions[conv_id] = sess

    model = str(payload.get("modelName") or "").strip()
    if model:
        sess["model"] = model
    cwd = _short_cwd(str(payload.get("cwd") or ""))
    if cwd:
        sess["cwd"] = cwd
    sess["updatedAt"] = now
    return sess


def _describe_dispatch(tool_name: str, args: dict[str, Any]) -> tuple[str, str]:
    if tool_name == "invoke_subagent":
        role = str(args.get("Role") or args.get("TypeName") or "subagent").strip()
        model = str(args.get("Model") or "inherit").strip()
        return f"子代理：{role}", model
    if tool_name == "swarm":
        action = str(args.get("action") or "").strip()
        name = str(args.get("name") or "").strip()
        model = str(args.get("model") or "inherit").strip()
        return f"Swarm {action}：{name or '成員'}", model
    tname = delegate_name(tool_name, args)
    if tname:
        inner = args.get("Arguments") if tool_name == "call_mcp_tool" else args
        if not isinstance(inner, dict):
            inner = {}
        if tname == "gpt_delegate":
            tier = str(inner.get("tier") or "gpt")
            tools = str(inner.get("tools") or "none")
            return f"GPT 外派（{tier}/{tools}）", tier
        if tname == "claude_delegate":
            model = str(inner.get("model") or "claude")
            tools = str(inner.get("tools") or "none")
            return f"Claude 外派（{model}/{tools}）", model
        if tname == "qwen_delegate":
            target = str(inner.get("target") or "code").strip() or "code"
            mode = "dry-run" if inner.get("dry_run") is True else target
            return f"Qwen 外派（{mode}）", "qwen3.8-27b"
    return tool_name, ""


def _is_async(dispatch: dict[str, Any]) -> bool:
    return str(dispatch.get("label") or "").startswith(("子代理：", "Swarm "))


def _finish(dispatch: dict[str, Any], status: str = "done") -> None:
    dispatch["status"] = status
    dispatch["finishedAt"] = _now_iso()


def _running_dispatches(sess: dict[str, Any]) -> list[dict[str, Any]]:
    return [d for d in sess.get("dispatches") or [] if isinstance(d, dict) and d.get("status") == "running"]


def _finish_reported(sess: dict[str, Any], notice: str) -> None:
    running = [d for d in _running_dispatches(sess) if _is_async(d)]
    senders = {next(part for part in match.groups() if part is not None) for match in
               re.finditer(r'''\bsender\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s\]>]+))''', notice)}
    if not senders and len(running) == 1:
        _finish(running[0])
        return
    for dispatch in running:
        label = str(dispatch.get("label") or "")
        if senders.intersection((str(dispatch.get("id") or ""), label.partition("：")[2])):
            _finish(dispatch)


def _last_reply_summary(transcript_path: str) -> str:
    if not transcript_path:
        return ""
    entries = read_agy_entries(transcript_path, tail_bytes=512 * 1024)
    for e in reversed(entries):
        if e.get("type") == "PLANNER_RESPONSE" and e.get("source") == "MODEL":
            content = str(e.get("content") or "").strip()
            if content:
                first_line = next((l.strip() for l in content.splitlines() if l.strip()), "")
                return _one_line(first_line, 90)
    return ""


def _infer_stop_status(sess: dict[str, Any], payload: dict[str, Any]) -> str:
    reason = str(payload.get("terminationReason") or "")
    if reason == "ERROR" or payload.get("error"):
        return "error"
    if reason == "USER_CANCELED":
        return "canceled"
    steps = sess.get("steps") or []
    if steps:
        statuses = {str(s.get("status") or "") for s in steps if isinstance(s, dict)}
        if "in_progress" in statuses or "pending" in statuses:
            return "waiting"
        if statuses and statuses <= {"done", "skipped"}:
            return "done"
    summary = str(sess.get("lastSummary") or "")
    if "？" in summary or "?" in summary or "請決定" in summary or "請選擇" in summary:
        return "waiting"
    return "done"


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    event = str(payload.get("hookEventName") or "")
    if event not in ("PreInvocation", "PreToolUse", "PostToolUse", "Stop"):
        return {"decision": "allow"} if event == "PreToolUse" else {}

    path = _board_path()
    board = _load_board(path)
    sess = _ensure_session(board, payload)

    if event == "PreInvocation":
        previous_status = sess.get("status")
        sess["status"] = "working"
        raw = str(payload.get("lastUserInput") or "")
        if "<SYSTEM_MESSAGE>" in raw and "[Message]" in raw:
            _finish_reported(sess, raw)
        elif not is_nonhuman_notice(raw):
            prompt = extract_user_request(raw)
            if prompt:
                short = _one_line(prompt, 70)
                if (not payload.get("continuationActive") and payload.get("invocationNum") in (None, 0, 1)
                        and (short != sess.get("lastPrompt") or previous_status != "working")):
                    for dispatch in _running_dispatches(sess):
                        if _is_async(dispatch):
                            _finish(dispatch)
                sess["lastPrompt"] = short
                if not sess.get("title"):
                    sess["title"] = _one_line(prompt, 44)
        _save_board(path, board)
        return {}

    if event == "PreToolUse":
        tc = payload.get("toolCall")
        if isinstance(tc, dict):
            tool_name = str(tc.get("name") or "")
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            if tool_name == "update_steps":
                raw_steps = args.get("steps")
                if isinstance(raw_steps, list):
                    cleaned = []
                    for item in raw_steps:
                        if isinstance(item, dict) and item.get("title"):
                            cleaned.append(
                                {
                                    "title": _one_line(str(item["title"]), 90),
                                    "status": str(item.get("status") or "pending"),
                                }
                            )
                    sess["steps"] = cleaned
                    if cleaned:
                        m = _ORIG_TOPIC_RE.search(cleaned[0]["title"])
                        if m:
                            sess["title"] = _one_line(m.group(1), 44)
                sess["status"] = "working"
                _save_board(path, board)
            elif tool_name in ("invoke_subagent", "swarm") or delegate_name(tool_name, args):
                label, model = _describe_dispatch(tool_name, args)
                dispatches = sess.setdefault("dispatches", [])
                call_id = str(tc.get("id") or f"call-{len(dispatches) + 1}")
                dispatches = [d for d in dispatches if d.get("id") != call_id]
                dispatches.insert(
                    0,
                    {
                        "id": call_id,
                        "label": label,
                        "model": model,
                        "status": "running",
                        "startedAt": _now_iso(),
                        "finishedAt": "",
                    },
                )
                sess["dispatches"] = dispatches[:_MAX_DISPATCHES]
                sess["status"] = "working"
                _save_board(path, board)
        return {"decision": "allow"}

    if event == "PostToolUse":
        tc = payload.get("toolCall")
        if isinstance(tc, dict):
            call_id = str(tc.get("id") or "")
            if call_id and isinstance(sess.get("dispatches"), list):
                changed = False
                for d in sess["dispatches"]:
                    if isinstance(d, dict) and d.get("id") == call_id and d.get("status") == "running":
                        if payload.get("error") or not _is_async(d):
                            _finish(d, "error" if payload.get("error") else "done")
                            changed = True
                        break
                if changed:
                    _save_board(path, board)
        return {}

    if event == "Stop":
        abnormal = payload.get("terminationReason") in ("ERROR", "USER_CANCELED") or bool(payload.get("error"))
        if payload.get("continuationActive") and not abnormal:
            return {}
        summary = _last_reply_summary(str(payload.get("transcriptPath") or ""))
        if summary:
            sess["lastSummary"] = summary
        for dispatch in _running_dispatches(sess):
            if abnormal or not _is_async(dispatch):
                _finish(dispatch)
        sess["status"] = _infer_stop_status(sess, payload)
        _save_board(path, board)
        return {}

    return {}


def main() -> None:
    event = ""
    try:
        payload = read_payload()
        event = str(payload.get("hookEventName") or "")
        write_output(evaluate(payload))
    except Exception as exc:
        log_hook_error("dispatch_tracker", exc)
        write_output({"decision": "allow"} if event == "PreToolUse" else {})


if __name__ == "__main__":
    main()
