"""PreToolUse guard for vault CHANGELOG.md and TASKS.md (mirrors vault-guards mod)."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from agy_common import log_hook_error, read_payload, write_output
try:
    import redline_rules
except Exception as exc:
    redline_rules = None
    log_hook_error("vault_guards_redline_import", exc)


VAULT_LOG = re.compile(r"(?:^|[\\/])engram[\\/](CHANGELOG|TASKS)\.md$", re.I)
VAULT_DIR = re.compile(r"engram", re.I)
SHELL_WRITE = re.compile(
    r"(?:[^>]|^)>(?!>)\s*[\"']?[^\s\"'|;&]*(?:CHANGELOG|TASKS)\.md"
    r"|(?:Set-Content|Out-File)[^|;\n]*(?:CHANGELOG|TASKS)\.md"
    r"|open\([^)]*(?:CHANGELOG|TASKS)\.md[^)]*['\"]w"
    r"|(?:CHANGELOG|TASKS)\.md['\"]?\)?\.write_text",
    re.I,
)
LINE_MAX = 500


def _nl(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _win_path(path_str: str) -> str:
    return re.sub(
        r"^/([a-zA-Z])/",
        lambda m: f"{m.group(1).upper()}:/",
        path_str,
    )


def _resolve_target(raw_path: str, cwd: str) -> str:
    norm = _win_path(raw_path.strip())
    if not norm:
        return ""
    p = Path(norm)
    if not p.is_absolute() and cwd:
        p = Path(_win_path(cwd)) / p
    return str(p)


def _long_lines(text: str) -> list[str]:
    body = _nl(text)
    stop = body.find("停讀邊界")
    if stop >= 0:
        body = body[:stop]
    if body.startswith("---\n"):
        end = body.find("\n---", 4)
        if end >= 0:
            body = body[end + 4:]
    return [line for line in body.split("\n") if len(line) > LINE_MAX]


def _new_long_line(old: str, nxt: str) -> str | None:
    before = set(_long_lines(old))
    for line in _long_lines(nxt):
        if line not in before:
            return line
    return None


def _write_msg(name: str) -> str:
    return (
        f"vault-guards：{name}.md 不能整檔覆寫成較少內容（09-30 事故）。"
        "請改用 edit_file 在檔頭插入一行；整檔 write_file 時必須保留原文全部內容。"
    )


def _long_msg(line: str) -> str:
    return (
        f"vault-guards：TASKS 停讀邊界以上這行有 {len(line)} 字（上限 {LINE_MAX}）："
        f"「{line[:30]}…」。這行只留「標題｜下一步｜期限｜連結」；"
        "歷程與做完的子項寫進該條連結的會議記錄，或 02-日常運作/待辦追蹤/TASKS明細/ 的明細檔"
        "（沒有就新建），再重寫這行。不要把字壓成縮寫。"
    )


def _read_existing(path_str: str) -> str | None:
    try:
        return _nl(Path(path_str).read_text(encoding="utf-8"))
    except OSError:
        return None


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    tc = payload.get("toolCall")
    if not isinstance(tc, dict):
        return {"decision": "allow"}
    tool_name = str(tc.get("name") or "")
    args = tc.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}
    cwd = str(payload.get("cwd") or "")

    if redline_rules is not None:
        # Antigravity：外掛工具是 call_mcp_tool（或 mcp_ 開頭），讀網頁是 read_url_content（Url）
        if (((tool_name.startswith("mcp_") or tool_name == "call_mcp_tool") and redline_rules.mcp_cloud(args))
                or (tool_name in ("WebFetch", "read_url_content")
                    and redline_rules.cloud(str(args.get("Url") or args.get("url") or "")))):
            return {"decision": "deny", "reason": redline_rules.DOMAIN_REASON}
        if tool_name == "run_command":
            if redline_rules.shell_cloud(str(args.get("CommandLine") or "")):
                return {"decision": "deny", "reason": redline_rules.DOMAIN_REASON}
            if redline_rules.shell_memory(str(args.get("CommandLine") or ""), cwd):
                return {"decision": "deny", "reason": redline_rules.MEMORY_REASON}
            if redline_rules.shell_governance(str(args.get("CommandLine") or ""), cwd):
                return {"decision": "ask", "reason": redline_rules.GOV_REASON}
        if tool_name in ("write_file", "edit_file"):
            path = str(args.get("Path") or "")
            if redline_rules.memory(path, cwd):
                return {"decision": "deny", "reason": redline_rules.MEMORY_REASON}
            if redline_rules.governance(path, cwd):
                return {"decision": "ask", "reason": redline_rules.GOV_REASON}

    if tool_name == "write_file":
        target_path = _resolve_target(str(args.get("Path") or ""), cwd)
        m = VAULT_LOG.search(target_path)
        if not m:
            return {"decision": "allow"}
        old = _read_existing(target_path)
        if old is None:
            return {"decision": "allow"}
        body = _nl(str(args.get("Content") or ""))
        name = m.group(1).upper()
        if name == "CHANGELOG" and old not in body:
            return {"decision": "deny", "reason": _write_msg("CHANGELOG")}
        if name == "TASKS" and len(body) < len(old) * 0.7:
            return {"decision": "deny", "reason": _write_msg("TASKS")}
        if name == "TASKS":
            long_line = _new_long_line(old, body)
            if long_line:
                return {"decision": "deny", "reason": _long_msg(long_line)}
        return {"decision": "allow"}

    if tool_name == "edit_file":
        target_path = _resolve_target(str(args.get("Path") or ""), cwd)
        m = VAULT_LOG.search(target_path)
        if not m or m.group(1).upper() != "TASKS":
            return {"decision": "allow"}
        old = _read_existing(target_path)
        if old is None:
            return {"decision": "allow"}
        from_str = _nl(str(args.get("Target") or ""))
        to_str = _nl(str(args.get("Replacement") or ""))
        if not from_str or from_str not in old:
            return {"decision": "allow"}
        after = old.replace(from_str, to_str)
        long_line = _new_long_line(old, after)
        if long_line:
            return {"decision": "deny", "reason": _long_msg(long_line)}
        return {"decision": "allow"}

    if tool_name == "run_command":
        cmd_line = str(args.get("CommandLine") or "")
        in_vault = bool(VAULT_DIR.search(cmd_line) or VAULT_DIR.search(cwd))
        if in_vault and SHELL_WRITE.search(cmd_line):
            return {
                "decision": "deny",
                "reason": (
                    "vault-guards：不要用重導向、Set-Content 或腳本整檔覆寫 CHANGELOG／TASKS。"
                    "請用 edit_file 在檔頭插入；要追加請用 >> 或 Add-Content。"
                ),
            }
        return {"decision": "allow"}

    return {"decision": "allow"}


def main() -> None:
    try:
        payload = read_payload()
        write_output(evaluate(payload))
    except Exception as exc:
        log_hook_error("vault_guards", exc)
        write_output({"decision": "allow"})


if __name__ == "__main__":
    main()
