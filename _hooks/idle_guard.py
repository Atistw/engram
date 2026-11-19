#!/usr/bin/env python3
"""UserPromptSubmit hook：閒置過久且上下文很大時，擋一次，避免續用時整段重新寫入快取。

訂閱主對話的快取 TTL 是 1 小時；閒置超過它再送訊息，整段上下文都要重新讀、重新寫入。
上下文大時（實測近 31 天：21 次久別回來平均重寫約 37.5 萬 token），開新 session 便宜得多。
只擋「這一次」：同一個閒置事件裡，使用者再送一次就放行。

matcher：無。做什麼：閒置過久且上下文大時擋一次。
為什麼：避免不必要的快取重建；怎麼關：移除註冊或設 enabled=false。
設定檔 ENGRAM_HOOK_STATE/idle-guard.json（可省略）：
  {"enabled": true, "gap_min": 60, "ctx_min": 150000}
全程 fail-open：任何讀檔、解析、寫檔錯誤都放行，不影響正常使用。
"""
import json
import os
import re
import sys
import time
from datetime import datetime

# 狀態集中於使用者指定目錄；預設使用目前工作目錄。
HOME = os.environ.get("ENGRAM_HOOK_STATE", os.getcwd())
CFG_PATH = os.path.join(HOME, "idle-guard.json")
STATE_PATH = os.path.join(HOME, "idle-guard-state.json")
LOG_PATH = os.path.join(HOME, "idle-guard.log")
PING_PATH = os.path.join(HOME, "keepalive-ping.json")
DEFAULTS = {"enabled": True, "gap_min": 60, "ctx_min": 150000}
TAIL_BYTES = 800_000
FRESH_SESSION_TOKENS = 83_000  # 近 31 天新 session 第一回合結束時的上下文中位數

# 非人類輸入（subagent 回報、其他 session 訊息、排程、plugin 送出）：擋下會讓訊息直接遺失，一律放行
NOISE = re.compile(
    r"Another Claude session sent a message|<agent-message|SYSTEM NOTIFICATION|<task-notification|"
    r"Subagent hand-back|cross-session-message|plugin sent a message|session-scoped scheduled"
)


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def last_assistant(transcript_path):
    """回傳 (最後一個主對話回應的時間戳字串, 時間秒, 上下文 token)；找不到回 None。"""
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            raw = f.read().decode("utf-8", errors="ignore")
    except OSError:
        return None
    found = None
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") != "assistant" or e.get("isSidechain"):
            continue
        u = (e.get("message") or {}).get("usage") or {}
        ctx = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
        ts = e.get("timestamp")
        if not ts or not ctx:
            continue
        try:
            found = (ts, parse_ts(ts), ctx)
        except ValueError:
            continue
    return found


def with_keepalive(last, session, ping_path=PING_PATH):
    """保活時間比對話紀錄最後一則回應晚，就以保活時間算閒置；上下文大小沿用對話紀錄。讀不到就原樣回傳。"""
    if last is None or not session:
        return last
    try:
        with open(ping_path, encoding="utf-8") as f:
            ms = json.load(f).get(session)
        ping = float(ms) / 1000
    except (OSError, ValueError, TypeError, AttributeError):
        return last
    if ping <= last[1]:
        return last
    return (datetime.fromtimestamp(ping).astimezone().isoformat(timespec="seconds"), ping, last[2])


def decide(last, prompt, now, seen_ts, cfg):
    """純函式。回傳 (動作, 閒置分鐘, 上下文 token)；動作為 'block' 或 'allow'。
    seen_ts：這個 session 上一次已擋過的「最後回應時間戳」。"""
    if not cfg.get("enabled", True) or last is None:
        return "allow", 0, 0
    head = (prompt or "")[:300]
    if NOISE.search(head) or head.lstrip().startswith("/"):
        return "allow", 0, 0
    ts_str, ts, ctx = last
    gap = (now - ts) / 60
    if gap < cfg["gap_min"] or ctx < cfg["ctx_min"]:
        return "allow", gap, ctx
    if seen_ts == ts_str:  # 同一個閒置事件已擋過一次，這次放行
        return "allow", gap, ctx
    return "block", gap, ctx


def build_reason(gap, ctx):
    ctx_k = round(ctx / 1000)
    hrs = f"{gap / 60:.1f} 小時" if gap >= 120 else f"{round(gap)} 分鐘"
    return (
        f"⏸ 這個 session 已閒置 {hrs}，快取已過期，上下文約 {ctx_k}k token。"
        f"直接續用，這一則會把整段重讀一次（約 {ctx_k}k）；開新 session 約 {FRESH_SESSION_TOKENS // 1000}k。"
        "建議：開新 session，第一句寫要接續的 TASKS 項目（狀態都在 TASKS／CHANGELOG）。"
        "仍要續用：把同一則訊息再送一次即可放行（只擋這一次）。"
    )


def _load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(state):
    try:
        keep = dict(sorted(state.items(), key=lambda kv: kv[1].get("at", 0))[-50:])
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(keep, f)
    except OSError as error:
        print(f"idle_guard: 無法儲存狀態：{error}", file=sys.stderr)
        raise


def _log(session, action, gap, ctx):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:  # 不記 prompt 內容
            f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "session": (session or "")[:8],
                                "action": action, "gap_min": round(gap), "ctx": ctx}) + "\n")
    except OSError:
        pass


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
        cfg = load_cfg()
        session = data.get("session_id") or ""
        last = with_keepalive(last_assistant(data.get("transcript_path") or ""), session)
        for prefix, ov in (cfg.get("overrides") or {}).items():  # 只對指定 session 覆寫門檻（驗收用）
            if prefix and session.startswith(prefix):
                cfg.update(ov)
        state = _load_state()
        seen = (state.get(session) or {}).get("last_ts")
        action, gap, ctx = decide(last, data.get("prompt") or "", time.time(), seen, cfg)
        if action != "block":
            return
        state[session] = {"last_ts": last[0], "at": time.time()}
        _save_state(state)
        _log(session, "block", gap, ctx)
        out = {"decision": "block", "reason": build_reason(gap, ctx)}
        sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
    except Exception as error:  # fail-open
        print(f"idle_guard: {error}", file=sys.stderr)
        return


if __name__ == "__main__":
    main()
