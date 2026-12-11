"""PreToolUse hook: Antigravity 2.0 adapter reusing dispatch_eval_gate.py rules."""

from __future__ import annotations

import re
import sys
from typing import Any

from agy_common import (
    PAYLOAD_HOOKS,
    log_hook_error,
    read_agy_entries,
    read_payload,
    state_dir,
    unwrap_arg,
    write_output,
)


if str(PAYLOAD_HOOKS) not in sys.path:
    sys.path.insert(0, str(PAYLOAD_HOOKS))

import dispatch_eval_gate as deg  # noqa: E402


def _read_agy_turn_entries(transcript_path: str) -> tuple[str, list[dict[str, Any]]] | None:
    entries = read_agy_entries(transcript_path, tail_bytes=deg.TAIL_BYTES)
    if not entries:
        return None
    turn_start = -1
    turn_key = ""
    for i in range(len(entries) - 1, -1, -1):
        e = entries[i]
        if e.get("type") == "USER_INPUT" and e.get("source") == "USER_EXPLICIT":
            turn_start = i
            turn_key = f"step:{e.get('step_index', i)}"
            break
    if turn_start < 0:
        return None
    return turn_key, entries[turn_start + 1 :]


def _last_eval_line(text: Any) -> str | None:
    if isinstance(text, str):
        for line in reversed(text.splitlines()):
            if "外派評估" in line or "派工：" in line:
                return line
    return None


def _find_eval_line(entries: list[dict[str, Any]]) -> str | None:
    for e in reversed(entries):
        if e.get("type") != "PLANNER_RESPONSE" or e.get("source") != "MODEL":
            continue
        # Treat step updates in the same response as later than its text.
        tcs = e.get("tool_calls")
        if isinstance(tcs, list):
            for tc in reversed(tcs):
                if not isinstance(tc, dict) or tc.get("name") != "update_steps":
                    continue
                raw_args = tc.get("args")
                if not isinstance(raw_args, dict):
                    continue
                steps = unwrap_arg(raw_args.get("steps"))
                if isinstance(steps, list):
                    for item in reversed(steps):
                        if isinstance(item, dict):
                            line = _last_eval_line(item.get("title"))
                            if line is not None:
                                return line
        line = _last_eval_line(e.get("content"))
        if line is not None:
            return line
    return None


_SELF_EXEC_RE = re.compile(r"自做|自己做|不外派|不派")
_DELEGATION_RE = re.compile(
    r"(?<!不)(?:外派給|外派\s*(?:GPT|Qwen|Claude|子代理))|(?<!不)(?<!不外)派給"
    r"|(?<!不用 )(?<!不使用 )(?<!不走 )(?<!不用)(?<!不使用)(?<!不走)(?:gpt_delegate|qwen_delegate|claude_delegate|agy_delegate)",
    re.IGNORECASE,
)
_WHITELIST_REASON_RE = re.compile(
    r"現場|真實環境|實機|真機|硬體|串流|即時操作|伺服器|本機操作|本機音檔|互動除錯"
    r"|對上|簡報|上級|老闆|高階報告|月會"
    r"|人事|政治|組織|動機|敏感"
    r"|一兩個指令|一兩行|十幾行|只改.{0,4}行|小修|單行|幾行|極小|微調"
    r"|額度不夠|額度不足|沒額度|配額不足|無額度"
    r"|三次|3\s*次|重試用完|外派失敗|連續失敗|逾時接手"
)


def _check_self_exec_reason(line: str) -> str | None:
    if "全自做" not in line and (not _SELF_EXEC_RE.search(line) or _DELEGATION_RE.search(line)):
        return None
    if _WHITELIST_REASON_RE.search(line):
        return None
    return (
        f"外派評估閘：不接受以「比較快／省來回／順手」或非白名單理由全自做（本次：{line}）。"
        "依 CLAUDE.md Dispatch gate，全自做僅限六類理由：現場環境／實機、對上稿件、人事政治判斷、"
        "一兩個指令或十幾行小修、額度不夠、外派三次用完。"
        "規格清楚可獨立驗收的程式請改派 gpt_delegate 或 qwen_delegate。"
    )


_QUOTA_LINE = re.compile(r"GPT 額度[^\n]*?[:：]\s*(不夠|夠|未知)(?=$|[\s（(。])")


def _gpt_quota_explicitly_low(entries: list[dict[str, Any]]) -> bool:
    """Read the latest explicit non-model quota verdict for this turn."""
    for entry in reversed(entries):
        if entry.get("type") in ("PLANNER_RESPONSE", "USER_INPUT") or entry.get("source") in ("MODEL", "USER_EXPLICIT"):
            continue
        content = unwrap_arg(entry.get("content"))
        if isinstance(content, dict):
            verdict = content.get("verdict")
            if verdict in ("不夠", "夠", "未知"):
                return verdict == "不夠"
            content = content.get("summary")
        if isinstance(content, str):
            for line in reversed(content.splitlines()):
                match = _QUOTA_LINE.search(line.rstrip())
                if match:
                    return match[1] == "不夠"
    return False


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    tc = payload.get("toolCall")
    if not isinstance(tc, dict):
        return {"decision": "allow"}
    if str(tc.get("name") or "") not in ("write_file", "edit_file"):
        return {"decision": "allow"}

    args = tc.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}
    file_path = args.get("Path")
    if not isinstance(file_path, str) or not file_path:
        return {"decision": "allow"}

    norm_path = file_path.replace("\\", "/")
    if not deg.EXT.search(norm_path) or deg.EXCLUDED.search(norm_path):
        return {"decision": "allow"}

    turn_data = _read_agy_turn_entries(str(payload.get("transcriptPath") or ""))
    if not turn_data:
        return {"decision": "allow"}
    turn_key, entries = turn_data
    if _gpt_quota_explicitly_low(entries):
        return {"decision": "allow"}

    deg.GATE_DIR = state_dir() / "gate-log"
    conv_id = str(payload.get("conversationId") or "unknown")
    full_turn = f"{conv_id}:{turn_key}"
    name = norm_path.rsplit("/", 1)[-1]

    matched = _find_eval_line(entries)
    if matched is not None:
        deny_reason = _check_self_exec_reason(matched)
        if deny_reason:
            deg.log_event("eval-deny", full_turn, name)
            return {"decision": "deny", "reason": deny_reason}
        deg.log_event("eval", full_turn, name, matched)
        return {"decision": "allow"}

    deg.log_event("eval-deny", full_turn, name)
    return {
        "decision": "deny",
        "reason": (
            f"外派評估閘：你要改程式檔 {name}，這一輪還沒寫外派評估。"
            "先在回覆文字寫一句『外派評估：派／不派，因為…』（或在 update_steps 加『派工：…』項），再重送。"
            "規格清楚、自成一體、能離線驗收的整包 → 改走 gpt_delegate；"
            "要現場脈絡、邊做邊決定 → 寫明理由後自己做。"
        ),
    }


def main() -> None:
    try:
        payload = read_payload()
        write_output(evaluate(payload))
    except Exception as exc:
        log_hook_error("dispatch_eval_gate", exc)
        write_output({"decision": "allow"})


if __name__ == "__main__":
    main()
