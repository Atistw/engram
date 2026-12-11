"""Two-stage PostToolUse + PostInvocation hook mirroring correction_stamp.py."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from agy_common import (
    inject_system_message,
    log_hook_error,
    read_payload,
    state_dir,
    write_output,
)


def _notice_path(conv_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", conv_id.strip()) or "default"
    return state_dir() / "pending_notices" / f"{safe[:96]}_correction_stamp.txt"


def _extract_path(args: dict[str, Any]) -> str:
    for key in ("Path", "AbsolutePath", "file_path"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    event = str(payload.get("hookEventName") or "")
    conv_id = str(payload.get("conversationId") or "default")
    notice_file = _notice_path(conv_id)

    if event == "PostToolUse":
        tc = payload.get("toolCall")
        if not isinstance(tc, dict):
            return {}
        tool_name = str(tc.get("name") or "")
        if tool_name not in ("read_file", "view_file", "edit_file", "write_file"):
            return {}
        args = tc.get("args")
        if not isinstance(args, dict):
            return {}
        path_str = _extract_path(args).replace("\\", "/")
        if "修正log" not in path_str:
            return {}

        model = str(payload.get("modelName") or "").strip() or "未知"
        msg = f"🏷️ 修正log 末欄可抄：{model}（Antigravity 主控）。子代理犯錯記子代理的模型。"
        notice_file.parent.mkdir(parents=True, exist_ok=True)
        notice_file.write_text(msg, encoding="utf-8")
        return {}

    if event == "PostInvocation":
        if not notice_file.is_file():
            return {}
        msg = notice_file.read_text(encoding="utf-8").strip()
        notice_file.unlink(missing_ok=True)
        if not msg:
            return {}
        return inject_system_message(msg)

    return {}


def main() -> None:
    try:
        payload = read_payload()
        write_output(evaluate(payload))
    except Exception as exc:
        log_hook_error("correction_stamp", exc)
        write_output({})


if __name__ == "__main__":
    main()
