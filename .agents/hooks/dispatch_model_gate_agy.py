"""PreToolUse hook: Antigravity 2.0 adapter reusing dispatch_model_gate.py rules."""

from __future__ import annotations

import re
import sys
from typing import Any

from agy_common import (
    PAYLOAD_HOOKS,
    delegate_name,
    log_hook_error,
    read_agy_entries,
    read_payload,
    write_output,
)


if str(PAYLOAD_HOOKS) not in sys.path:
    sys.path.insert(0, str(PAYLOAD_HOOKS))

import dispatch_model_gate as dmg  # noqa: E402


AGY_EXPENSIVE = re.compile(r"opus|fable|mythos|\bpro\b|argon|neon|carbon", re.I)
AGY_CHEAP = re.compile(r"sonnet|haiku|flash|hydrogen", re.I)
AGY_REASON = re.compile(
    r"選\s?(?:Opus|Fable|Pro|Argon|Neon|Carbon|Astra)\s?(?:是)?因為|需要\s?(?:Opus|Fable|Pro|Argon|Neon|Carbon|Astra)\s?(?:是)?因為",
    re.I,
)
GPT_FORCE_REASON = re.compile(
    r"(?:強制派工|略過額度|選\s?force|需要\s?force)\s?(?:是)?因為",
    re.I,
)
CODE_DOCS_EXEMPT = re.compile(
    r"免查文件\s?(?:是)?因為|純標準庫|不涉外部框架|已查文件|已附官方文件",
    re.I,
)
BUILTIN_EXEMPT = {"browser", "image-generator"}


def _is_exempt(name: str, role: str = "", chosen: str = "") -> bool:
    n = name.strip().lower()
    r = role.strip().lower()
    if n in BUILTIN_EXEMPT:
        return (not chosen or chosen.lower() == "inherit" or bool(AGY_CHEAP.search(chosen))
                or not AGY_EXPENSIVE.search(chosen))
    if n in dmg.EXEMPT:
        return True
    return any(ex in r for ex in dmg.EXEMPT)


def _has_reason(text: str) -> bool:
    return bool(dmg.REASON.search(text) or AGY_REASON.search(text))


def _check_invoke_subagent(args: dict[str, Any], main_model: str) -> str | None:
    agent_type = str(args.get("TypeName") or "self")
    role = str(args.get("Role") or "")
    prompt = str(args.get("Prompt") or "")
    chosen = str(args.get("Model") or "").strip()
    if _is_exempt(agent_type, role, chosen) or _has_reason(f"{role}\n{prompt}"):
        return None

    if chosen and chosen.lower() != "inherit":
        runs_on = chosen
    else:
        runs_on = main_model

    if not runs_on or AGY_CHEAP.search(runs_on) or not AGY_EXPENSIVE.search(runs_on):
        return None

    return (
        f"派工模型閘：主模型 {main_model or '未知'}，這個 {agent_type}（{role or '未命名'}）子代理會用 {runs_on} 跑。"
        "基礎活（搜尋、整理、批次改檔、計數、照規格實作）請改指定 Model: \"flash\" 或 \"flash_lite\" 再送。"
        "真的需要高判斷力（人事、政治、架構取捨、根因），在 Prompt 寫「選 Pro 因為…」或「選 Opus 因為…」一句再送。"
    )


def _check_swarm_add(args: dict[str, Any], main_model: str) -> str | None:
    if str(args.get("action") or "") != "add":
        return None
    name = str(args.get("name") or "")
    brief = str(args.get("brief") or "")
    chosen = str(args.get("model") or "").strip()
    if _is_exempt(name, chosen=chosen) or _has_reason(brief):
        return None

    runs_on = chosen if chosen and chosen.lower() != "inherit" else main_model
    if not runs_on or AGY_CHEAP.search(runs_on) or not AGY_EXPENSIVE.search(runs_on):
        return None

    return (
        f"派工模型閘：swarm 成員 {name or '未命名'} 會用貴模型 {runs_on} 跑。"
        "基礎活請指定較輕量模型；真的需要高判斷力，在 brief 寫「選 Pro 因為…」或「選 Opus 因為…」一句再送。"
    )


def _check_claude_delegate(inner: Any) -> str | None:
    if not isinstance(inner, dict):
        return None
    chosen = str(inner.get("model") or "").strip()
    if not chosen or AGY_CHEAP.search(chosen) or not dmg.EXPENSIVE.search(chosen):
        return None
    task = str(inner.get("task") or "")
    if _has_reason(task):
        return None
    return (
        f"派工模型閘：claude_delegate 指定了貴模型 {chosen}。"
        "一般驗證或純文字請改用 model: \"sonnet\"；真的需要對上審稿或高判斷力，"
        "在 task 寫「選 Opus 因為…」或「選 Fable 因為…」一句再送。"
    )


def _check_gpt_delegate(inner: Any) -> str | None:
    if not isinstance(inner, dict):
        return None
    tier = str(inner.get("tier") or "").strip().lower()
    task = str(inner.get("task") or "")
    if tier == "astra" and not _has_reason(task):
        return (
            "派工模型閘：gpt_delegate 指定了高代價檔位 astra。"
            "一般機械核對、語意整理或第二視角請改用 luna、terra 或 sol；"
            "真的需要高代價盲測，在 task 寫「選 Astra 因為…」一句再送。"
        )
    if inner.get("force") is True and not GPT_FORCE_REASON.search(task):
        return (
            "派工模型閘：gpt_delegate 開啟了 force（略過額度閘）。"
            "請先以預設 force=false 派工；確定要強制略過額度閘，"
            "在 task 寫「強制派工因為…」或「略過額度因為…」一句再送。"
        )
    return None


def _has_context7_lookup(transcript_path: str) -> bool:
    for entry in read_agy_entries(transcript_path):
        if entry.get("type") != "PLANNER_RESPONSE":
            continue
        tcs = entry.get("tool_calls")
        if not isinstance(tcs, list):
            continue
        for tc in tcs:
            if not isinstance(tc, dict):
                continue
            name = str(tc.get("name") or "").lower()
            if "context7" in name:
                return True
            if name == "call_mcp_tool":
                raw_args = tc.get("args")
                if isinstance(raw_args, dict) and "context7" in str(raw_args.get("ServerName") or "").lower():
                    return True
    return False


def _check_code_delegate_docs(delegate: str, inner: Any, transcript_path: str) -> str | None:
    if not isinstance(inner, dict):
        return None
    if delegate == "qwen_delegate" and inner.get("dry_run") is True:
        return None
    if delegate == "gpt_delegate" and str(inner.get("tools") or "").strip().lower() != "code":
        return None
    task = str(inner.get("task") or "")
    if CODE_DOCS_EXEMPT.search(task):
        return None
    if transcript_path and _has_context7_lookup(transcript_path):
        return None
    return (
        f"寫碼外派文件閘：跨模型外派（{delegate}）無法直接使用 Antigravity 的 Context7 插件。"
        "若任務涉及外部框架、套件或 API，請先用 Context7 查最新官方文件並附進 inputs 或 task 再送；"
        "若純標準庫或不涉外部框架，在 task 寫「純標準庫」或「免查文件因為…」一句再送。"
    )


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    tc = payload.get("toolCall")
    if not isinstance(tc, dict):
        return {"decision": "allow"}
    tool_name = str(tc.get("name") or "")
    args = tc.get("args")
    if not isinstance(args, dict):
        return {"decision": "allow"}
    main_model = str(payload.get("modelName") or "")
    transcript_path = str(payload.get("transcriptPath") or "")

    reason: str | None = None
    if tool_name == "invoke_subagent":
        reason = _check_invoke_subagent(args, main_model)
    elif tool_name == "swarm":
        reason = _check_swarm_add(args, main_model)
    else:
        delegate = delegate_name(tool_name, args)
        inner = args.get("Arguments") if tool_name == "call_mcp_tool" else args
        if delegate == "claude_delegate":
            reason = _check_claude_delegate(inner)
        elif delegate == "gpt_delegate":
            reason = _check_gpt_delegate(inner) or _check_code_delegate_docs(delegate, inner, transcript_path)
        elif delegate == "qwen_delegate":
            reason = _check_code_delegate_docs(delegate, inner, transcript_path)

    if reason:
        return {"decision": "deny", "reason": reason}
    return {"decision": "allow"}


def main() -> None:
    try:
        payload = read_payload()
        write_output(evaluate(payload))
    except Exception as exc:
        log_hook_error("dispatch_model_gate", exc)
        write_output({"decision": "allow"})


if __name__ == "__main__":
    main()
