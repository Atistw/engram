"""PreInvocation hook: resident style_nudge + modes two-slot switcher."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from agy_common import (
    PAYLOAD_HOOKS,
    inject_system_message,
    log_hook_error,
    read_payload,
    state_dir,
    write_output,
)


_DEFAULT_HELP = r"看不懂|不懂|不理解|沒理解|白話|抽象|太玄|蛤[？?]?|頭(?:都)?暈|難懂|難讀|講人話|舉個例|舉例"


def _load_modes():
    try:
        rules = json.loads((PAYLOAD_HOOKS / "modes_rules.json").read_text(encoding="utf-8"))
        tables = [rules[key] for key in ("talk", "work")]
        for table in tables:
            if not isinstance(table, list):
                raise ValueError("Invalid mode table")
            for mode in table:
                if (not all(isinstance(mode[key], str) for key in ("id", "rule", "desc"))
                        or not isinstance(mode["names"], list)
                        or not all(isinstance(name, str) for name in mode["names"])):
                    raise ValueError("Invalid mode")
        if not isinstance(rules["escalate"], str):
            raise ValueError("Invalid escalation")
        return *tables, rules["escalate"], re.compile(rules["help_pattern"])
    except (OSError, ValueError, TypeError, KeyError, re.error) as exc:
        log_hook_error("style_modes_rules", exc)
        return [], [], "", re.compile(_DEFAULT_HELP)


TALK_MODES, WORK_MODES, ESCALATE, HELP_RE = _load_modes()

SLOT_NAME = {"talk": "talk", "溝通": "talk", "work": "work", "工作": "work"}
SWITCH_RE = re.compile(r"^/?(talk|work|溝通|工作)\s*[:：\s]\s*(\S+)$", re.I)
OFF_RE = re.compile(r"^(off|關|關閉|清除|無)$", re.I)
OPEN_RE = re.compile(r"^/?(模式|modes?)$", re.I)
SKIP_NOISE_RE = re.compile(
    r"Another Claude session sent a message|<agent-message|SYSTEM NOTIFICATION|<task-notification|"
    r"Subagent hand-back|cross-session-message|plugin sent a message|session-scoped scheduled"
)
PASTED_RE = re.compile(r"<pasted_content\b.*?</pasted_content[^>]*>", re.S)
ECHO_LINE_RE = re.compile(r'^\s*echo\s+"(.*)"\s*$')
HEAD_LIMIT = 120


def _table_of(slot: str) -> list[dict[str, Any]]:
    return TALK_MODES if slot == "talk" else WORK_MODES


def _slot_label(slot: str) -> str:
    return "溝通" if slot == "talk" else "工作"


def _find_mode(slot: str, name: str) -> dict[str, Any] | None:
    low = name.lower()
    for m in _table_of(slot):
        if m["id"] == name or any(x.lower() == low for x in m["names"]):
            return m
    return None


def _parse_switch(text: str) -> tuple[str, str] | None:
    m = SWITCH_RE.match(text.strip())
    if not m:
        return None
    slot = SLOT_NAME.get(m.group(1).lower()) or SLOT_NAME.get(m.group(1))
    if not slot:
        return None
    val = m.group(2)
    if OFF_RE.match(val):
        return (slot, "")
    mode = _find_mode(slot, val)
    return (slot, mode["id"]) if mode else None


def _load_style_nudge_lines() -> list[str]:
    path = PAYLOAD_HOOKS / "style_nudge.sh"
    if not path.is_file():
        return []
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        m = ECHO_LINE_RE.match(raw)
        if m:
            txt = m.group(1).replace('\\"', '"').replace("\\\\", "\\")
            lines.append(txt)
    return lines


def _modes_state_path():
    return state_dir() / "engram_modes.json"


def _load_state() -> dict[str, Any]:
    path = _modes_state_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            talk = data.get("talk") if isinstance(data.get("talk"), str) else ""
            work = data.get("work") if isinstance(data.get("work"), dict) else {}
            return {"talk": talk, "work": work}
    except (OSError, ValueError):
        pass
    return {"talk": "", "work": {}}


def _save_state(state: dict[str, Any]) -> None:
    work = state.get("work", {})
    if isinstance(work, dict) and len(work) > 50:
        def _at(item: tuple[str, Any]) -> float:
            v = item[1]
            return float(v.get("at", 0)) if isinstance(v, dict) else 0.0
        kept = dict(sorted(work.items(), key=_at)[-50:])
        state["work"] = kept
    path = _modes_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _get_sel(state: dict[str, Any], conv_id: str) -> dict[str, str]:
    talk = state.get("talk", "")
    if talk and not _find_mode("talk", talk):
        talk = ""
    raw_work = state.get("work", {}).get(conv_id)
    if isinstance(raw_work, dict):
        work = str(raw_work.get("id") or "")
    elif isinstance(raw_work, str):
        work = raw_work
    else:
        work = ""
    if work and not _find_mode("work", work):
        work = ""
    return {"talk": talk, "work": work}


def _set_slot(state: dict[str, Any], conv_id: str, slot: str, mode_id: str) -> None:
    if slot == "talk":
        state["talk"] = mode_id
    else:
        work_map = state.setdefault("work", {})
        if not mode_id:
            work_map.pop(conv_id, None)
        else:
            work_map[conv_id] = {"id": mode_id, "at": time.time()}


def _summary(sel: dict[str, str]) -> str:
    return f"溝通：{sel['talk'] or '無'}　工作：{sel['work'] or '無'}"


def _build_mode_parts(sel: dict[str, str], text: str) -> list[str]:
    parts: list[str] = []
    if sel["talk"]:
        m = _find_mode("talk", sel["talk"])
        if m:
            parts.append(m["rule"])
    if sel["work"]:
        m = _find_mode("work", sel["work"])
        if m:
            parts.append(m["rule"])
    head = PASTED_RE.sub("\n", text).split("<pasted_content", 1)[0][:HEAD_LIMIT]
    if HELP_RE.search(head):
        parts.append(ESCALATE)
    return parts


def handle(payload: dict[str, Any]) -> dict[str, Any]:
    if (payload.get("invocationNum") or 0) != 0:
        return {}
    raw_input = str(payload.get("lastUserInput") or "")
    text = raw_input.strip()
    if not text or SKIP_NOISE_RE.search(text[:200]):
        return {}

    conv_id = str(payload.get("conversationId") or "default")
    state = _load_state()

    if OPEN_RE.match(text):
        sel = _get_sel(state, conv_id)
        return inject_system_message(
            f"【modes 查詢】目前 {_summary(sel)}。\n"
            "可切換：\n"
            "- 溝通（跨視窗記住）：選擇題、先提案、關\n"
            "- 工作流（僅本視窗）：借鏡、對上文件、收尾交接、潤稿、關\n"
            "請只簡短一句向 <使用者> 回報上述目前狀態與可切換名稱，不要執行其他動作或工具。"
        )

    sw_single = _parse_switch(text)
    if sw_single:
        slot, mode_id = sw_single
        _set_slot(state, conv_id, slot, mode_id)
        _save_state(state)
        sel = _get_sel(state, conv_id)
        what = f"{_slot_label(slot)}已切到「{mode_id}」" if mode_id else f"{_slot_label(slot)}已關閉"
        return inject_system_message(
            f"【modes 模式切換】{what}。目前 {_summary(sel)}。\n"
            "請只簡短一句向 <使用者> 確認上述切換結果，不要執行其他動作或工具。"
        )

    rest = raw_input
    switched_notes: list[str] = []
    while True:
        m = re.search(r"\r?\n", rest)
        if not m or m.start() <= 0:
            break
        lead = _parse_switch(rest[:m.start()])
        remainder = rest[m.end():].lstrip()
        if not lead or not remainder:
            break
        slot, mode_id = lead
        _set_slot(state, conv_id, slot, mode_id)
        switched_notes.append(f"{_slot_label(slot)}→{mode_id or '關'}")
        rest = remainder

    if switched_notes:
        _save_state(state)

    sel = _get_sel(state, conv_id)
    chunks = _load_style_nudge_lines()
    if switched_notes:
        chunks.append(f"【modes 已於本輪切換：{', '.join(switched_notes)}｜目前 {_summary(sel)}】")
    chunks.extend(_build_mode_parts(sel, rest))

    if not chunks:
        return {}
    return inject_system_message("\n".join(chunks))


def main() -> None:
    try:
        payload = read_payload()
        write_output(handle(payload))
    except Exception as exc:
        log_hook_error("style_modes", exc)
        write_output({})


if __name__ == "__main__":
    main()
