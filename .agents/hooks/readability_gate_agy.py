"""Stop hook: Antigravity 2.0 adapter reusing readability_gate.py rules."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any

from agy_common import (
    PAYLOAD_HOOKS,
    extract_user_request,
    log_hook_error,
    read_agy_entries,
    read_payload,
    state_dir,
    unwrap_arg,
    write_output,
)


if str(PAYLOAD_HOOKS) not in sys.path:
    sys.path.insert(0, str(PAYLOAD_HOOKS))

import readability_gate as rg  # noqa: E402


def _convert_tool_call(tc: dict[str, Any]) -> dict[str, Any] | None:
    name = tc.get("name")
    if not isinstance(name, str) or not name:
        return None
    raw_args = tc.get("args")
    args: dict[str, Any] = {}
    if isinstance(raw_args, dict):
        args = {str(k): unwrap_arg(v) for k, v in raw_args.items()}

    if name == "ask_question":
        questions = args.get("questions")
        if isinstance(questions, list) and questions:
            first = questions[0]
            if isinstance(first, dict):
                first = first.get("question") or first.get("Question") or first.get("text") or first.get("title")
            if isinstance(first, str) and first.strip():
                return {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up", "input": {"ask": first}}
    if name == "read_resource":
        return {"type": "tool_use", "name": "Read", "input": {"file_path": str(args.get("Uri") or args.get("uri") or "")}}
    if name == "call_mcp_tool" or name.startswith("mcp_"):
        inner = args.get("Arguments")
        params = {k: unwrap_arg(v) for k, v in inner.items()} if isinstance(inner, dict) else args
        for tool, field, keys in (
            ("WebSearch", "query", ("query",)),
            ("WebFetch", "url", ("url", "Url")),
            ("Read", "file_path", ("chunk_id", "path", "file_path", "uri")),
        ):
            for key in keys:
                value = params.get(key)
                if isinstance(value, str) and value.strip():
                    return {"type": "tool_use", "name": tool, "input": {field: value}}

    if name == "read_file":
        return {"type": "tool_use", "name": "Read", "input": {"file_path": str(args.get("Path") or "")}}
    if name == "view_file":
        return {"type": "tool_use", "name": "Read", "input": {"file_path": str(args.get("AbsolutePath") or args.get("Path") or "")}}
    if name == "search_web":
        return {"type": "tool_use", "name": "WebSearch", "input": {"query": str(args.get("query") or "")}}
    if name == "read_url_content":
        return {"type": "tool_use", "name": "WebFetch", "input": {"url": str(args.get("Url") or args.get("url") or "")}}
    if name == "run_command":
        return {"type": "tool_use", "name": "PowerShell", "input": {"command": str(args.get("CommandLine") or "")}}
    if name == "grep_search":
        return {
            "type": "tool_use",
            "name": "Grep",
            "input": {
                "pattern": str(args.get("Query") or args.get("Pattern") or ""),
                "path": str(args.get("SearchPath") or ""),
            },
        }
    if name == "find_by_name":
        return {
            "type": "tool_use",
            "name": "Glob",
            "input": {
                "pattern": str(args.get("Pattern") or ""),
                "path": str(args.get("SearchDirectory") or ""),
            },
        }
    return {"type": "tool_use", "name": name, "input": args}


def read_agy_turn(transcript_path: str) -> tuple[str, str, list[dict[str, Any]]]:
    entries = read_agy_entries(transcript_path, tail_bytes=rg.TAIL_BYTES)
    if not entries:
        return "", "", []

    turn_start = 0
    question = ""
    for i in range(len(entries) - 1, -1, -1):
        e = entries[i]
        if e.get("type") == "USER_INPUT" and e.get("source") == "USER_EXPLICIT":
            question = extract_user_request(str(e.get("content") or ""))
            turn_start = i + 1
            break

    path = Path(transcript_path)
    if path.name == "transcript.jsonl" and any(
        e.get("type") == "PLANNER_RESPONSE" and e.get("truncated_fields") for e in entries[turn_start:]
    ):
        full = path.with_name("transcript_full.jsonl")
        if full.is_file():
            return read_agy_turn(str(full))

    reply = ""
    tools: list[dict[str, Any]] = []
    for e in entries[turn_start:]:
        if e.get("type") != "PLANNER_RESPONSE" or e.get("source") != "MODEL":
            continue
        tcs = e.get("tool_calls")
        if isinstance(tcs, list):
            for tc in tcs:
                if isinstance(tc, dict):
                    converted = _convert_tool_call(tc)
                    if converted is not None:
                        tools.append(converted)
        content = e.get("content")
        if isinstance(content, str) and content.strip():
            reply = content
    return reply, question, tools


def _load_allowlist() -> set[str]:
    allowed = rg.BUILTIN_ALLOW.copy()
    candidates = [
        PAYLOAD_HOOKS / "readability_allow.txt",
        Path.home() / ".claude" / "hooks" / "readability_allow.txt",
    ]
    for path in candidates:
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                word = line.strip()
                if word and not word.startswith("#"):
                    allowed.add(word.lower())
        except OSError:
            pass
    return allowed


def _append_record(record: dict[str, Any]) -> None:
    path = state_dir() / "readability_gate.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _build_reason(
    failures: list[str],
    head: str,
    eng: list[str],
    plain_fail: bool,
    evidence_fail: list[str],
    evidence_reasons: list[str],
    counter_fail: list[str],
) -> str:
    reason = ""
    if evidence_fail:
        reason = (
            "依據檢查沒過（"
            + "／".join(evidence_reasons)
            + "）。請先補查證：要推薦或說做不到，就實際搜尋（包括搜「有沒有現成做法」"
            "這類反方向的關鍵字），再在下面補一段結論，結尾一行"
            "「依據：搜尋「關鍵字1」「關鍵字2」；讀了哪些檔」。"
            "查完仍不確定就寫「依據：憑記憶，沒查」並拿掉推薦。"
        )
        if plain_fail:
            reason += "補的那段開頭也要白話：三句內、不用代號與英文縮寫。"
    elif plain_fail:
        reasons = []
        if "len" in failures:
            reasons.append(f"開頭 {len(head)} 字超過 150")
        if "code" in failures:
            reasons.append("夾了程式碼標記")
        if "eng" in failures:
            reasons.append("沒解釋的英文詞：" + "、".join(eng))
        reason = (
            "開頭沒過白話檢查（"
            + "／".join(reasons)
            + "）。請在下面補一段，最多三句、150 字內：結論、對 <使用者> 有什麼差別、"
            "要他做什麼（沒有就不寫這句）。不要重複上面的內容，不用代號、檔名、"
            "英文縮寫。補完就結束，不要再做別的事。"
        )
    if counter_fail:
        if reason:
            reason += "\n"
        reason += (
            "選項反證檢查沒過（"
            + "／".join(counter_fail)
            + "）。每個選項下面要一行「反證：」，寫本輪讀到、最不利這個選項的一件事並附出處（檔名、搜尋詞）；"
            "真的沒有就寫「反證：本輪沒讀到」。請在下面補寫，不要重寫整則。"
        )
    return reason


def handle(payload: dict[str, Any]) -> dict[str, Any]:
    active = payload.get("continuationActive") is True
    transcript_path = str(payload.get("transcriptPath") or "")
    reply, question, tools = ("", "", [])
    if transcript_path:
        reply, question, tools = read_agy_turn(transcript_path)

    head = rg.opening(reply)
    allowed = _load_allowlist()
    eng = list(
        dict.fromkeys(
            word.rstrip(".")
            for word in rg.WORDS.findall(head)
            if word.rstrip(".").lower() not in allowed
        )
    )
    backticks = head.count("`")
    failures: list[str] = []
    if len(head) > 150:
        failures.append("len")
    if backticks:
        failures.append("code")
    if len(eng) > 2:
        failures.append("eng")

    skip: str | None = None
    if active:
        skip = "stop_hook_active"
    elif len(reply) < 80:
        skip = "short_reply"
    elif rg.DETAIL.search(question):
        skip = "detail_requested"
    elif question.startswith("<"):
        skip = "nonhuman_notification"

    queries, urls, tool_counts = rg.tool_summary(tools)
    evidence = "n/a"
    evidence_fail: list[str] = []
    evidence_reasons: list[str] = []
    neg_pass_by: str | None = None
    plain_reply = rg.unquoted(reply)
    if skip in (None, "detail_requested") and (
        "推薦" in plain_reply or rg.NEGATIVE.search(plain_reply)
    ):
        files, patterns = rg.local_sources(tools)
        evidence_fail, evidence_reasons = rg.check_evidence(
            reply, queries, urls, files, patterns
        )
        if not evidence_fail:
            neg_pass_by = rg.negative_source(reply, queries, urls, files, patterns)
        evidence = "fail" if evidence_fail else "pass"

    options, counter, counter_fail, counter_none = rg.check_counter(reply, tools, skip)
    plain_fail = bool(failures) and skip is None
    result = (
        "fail"
        if plain_fail or evidence_fail or counter_fail
        else "skip"
        if skip
        else "pass"
    )

    _append_record(
        {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "session": str(payload.get("conversationId") or ""),
            "result": result,
            "skip_reason": skip,
            "head_len": len(head),
            "backticks": backticks,
            "eng": eng,
            "fail": failures,
            "evidence": evidence,
            "evidence_fail": evidence_fail,
            "options": options,
            "counter": counter,
            "counter_fail": counter_fail,
            "counter_none": counter_none,
            "web": len(queries) + len(urls),
            "queries": queries,
            "tool_counts": tool_counts,
            "neg_pass_by": neg_pass_by,
            "user_help": (not active) and bool(rg.USER_HELP.search(question)),
        }
    )

    if result == "fail":
        reason = _build_reason(
            failures, head, eng, plain_fail, evidence_fail, evidence_reasons, counter_fail
        )
        return {"decision": "continue", "reason": reason}
    return {}


def main() -> None:
    try:
        payload = read_payload()
        write_output(handle(payload))
    except Exception as exc:
        log_hook_error("readability_gate_agy", exc)
        write_output({})


if __name__ == "__main__":
    main()
