"""PreInvocation hook: idle_guard + model_tier_nudge adapter for Antigravity 2.0."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import sys
import time
from typing import Any

from agy_common import (
    PAYLOAD_HOOKS,
    extract_user_request,
    inject_system_message,
    log_hook_error,
    read_agy_entries,
    read_payload,
    state_dir,
    write_output,
)


if str(PAYLOAD_HOOKS) not in sys.path:
    sys.path.insert(0, str(PAYLOAD_HOOKS))

import idle_guard  # noqa: E402
import model_tier_nudge  # noqa: E402


def _load_idle_cfg(conv_id: str) -> dict[str, Any]:
    cfg: dict[str, Any] = dict(idle_guard.DEFAULTS)
    candidates = [
        Path.home() / ".claude" / "idle-guard.json",
        state_dir() / "idle-guard.json",
    ]
    for p in candidates:
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except (OSError, ValueError):
            pass
    for prefix, ov in (cfg.get("overrides") or {}).items():
        if prefix and conv_id.startswith(prefix) and isinstance(ov, dict):
            cfg.update(ov)
    return cfg


def _last_agy_planner(transcript_path: str) -> tuple[str, float, int] | None:
    entries = read_agy_entries(transcript_path, tail_bytes=idle_guard.TAIL_BYTES)
    found: tuple[str, float, int] | None = None
    for entry in entries:
        if entry.get("type") != "PLANNER_RESPONSE":
            continue
        ts_str = entry.get("created_at")
        if not isinstance(ts_str, str) or not ts_str:
            continue
        ctx = int(entry.get("input_tokens") or 0) + int(entry.get("cache_read_tokens") or 0)
        if ctx <= 0:
            continue
        try:
            ts = idle_guard.parse_ts(ts_str)
        except ValueError:
            continue
        found = (ts_str, ts, ctx)
    return found


def _load_idle_state() -> dict[str, Any]:
    path = state_dir() / "idle-guard-state.json"
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_idle_state(state: dict[str, Any]) -> None:
    path = state_dir() / "idle-guard-state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = dict(sorted(state.items(), key=lambda kv: kv[1].get("at", 0) if isinstance(kv[1], dict) else 0)[-50:])
    path.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")


def _append_idle_log(conv_id: str, gap: float, ctx: int) -> None:
    path = state_dir() / "idle-guard.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "at": datetime.datetime.now().isoformat(timespec="seconds"),
        "session": conv_id[:8],
        "action": "block",
        "gap_min": round(gap),
        "ctx": ctx,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _collect_user_texts(transcript_path: str) -> list[str]:
    entries = read_agy_entries(transcript_path, tail_bytes=model_tier_nudge.TAIL_BYTES)
    texts: list[str] = []
    for entry in entries:
        if entry.get("type") != "USER_INPUT":
            continue
        raw = entry.get("content")
        if not isinstance(raw, str):
            continue
        req = extract_user_request(raw)
        if req and not req.lstrip().startswith("<"):
            texts.append(req)
    return texts


def handle(payload: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    if (payload.get("invocationNum") or 0) != 0:
        return {}

    current = str(payload.get("lastUserInput") or "")
    conv_id = str(payload.get("conversationId") or "")
    transcript_path = str(payload.get("transcriptPath") or "")
    cur_now = time.time() if now is None else now

    # 1. idle_guard
    cfg = _load_idle_cfg(conv_id)
    last = _last_agy_planner(transcript_path)
    state = _load_idle_state()
    seen_ts = (state.get(conv_id) or {}).get("last_ts") if isinstance(state.get(conv_id), dict) else None
    action, gap, ctx = idle_guard.decide(last, current, cur_now, seen_ts, cfg)
    if action == "block" and last is not None:
        state[conv_id] = {"last_ts": last[0], "at": cur_now}
        _save_idle_state(state)
        _append_idle_log(conv_id, gap, ctx)
        return {
            "injectSteps": [
                {
                    "errorMessage": {
                        "userMessage": idle_guard.build_reason(gap, ctx),
                    }
                }
            ],
            "terminationBehavior": "terminate",
        }

    # 2. model_tier_nudge
    if not current.strip():
        return {}
    texts = _collect_user_texts(transcript_path)
    prior = [t for t in texts if t != current]
    reason = model_tier_nudge.classify(prior + [current])
    model = str(payload.get("modelName") or "")
    low = model.lower()
    high = any(tag in low for tag in ("neon", "carbon", "opus", "fable"))
    if not reason:
        if high and model_tier_nudge.is_basic(current):
            return inject_system_message(
                f"🪙 降檔提醒：本輪是機械活，目前主模型 {model}。"
                '基礎整理、計數或改字請優先派 Model: "flash"／"flash_lite" 子代理或 '
                'gpt_delegate（luna／terra），一兩個指令就做完的小事直接做。'
            )
        return {}

    if not high:
        return inject_system_message(
            f"🧭 檔位攔截：本輪或前兩輪命中「{reason}」，目前主模型 {model or '未知'}。"
            "先不要用低檔模型作答，請建議 <使用者> 切到 Neon / Opus 高檔，或改以高檔子代理處理；"
            "組織事實不在庫內時先問，不用側寫外推。"
        )
    if "neon" in low or "carbon" in low:
        return inject_system_message(
            f"🧭 高判斷題提醒（{reason}）：目前以 {model} 主控。"
            "組織事實不在庫內時先問，不用側寫外推；若牽涉憲法第四章或人事／接班定論，請引用條款、不代拍板。"
        )
    return {}


def main() -> None:
    try:
        payload = read_payload()
        write_output(handle(payload))
    except Exception as exc:
        log_hook_error("tier_idle_guard", exc)
        write_output({})


if __name__ == "__main__":
    main()
