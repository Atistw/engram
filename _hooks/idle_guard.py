#!/usr/bin/env python3
"""UserPromptSubmit hook：閒置過久且上下文很大時，擋一次，避免續用時整段重新寫入快取。

訂閱主對話的快取 TTL 是 1 小時；閒置超過它再送訊息，整段上下文都要重新讀、重新寫入。
上下文大時（實測近 31 天：21 次久別回來平均重寫約 37.5 萬 token），開新 session 便宜得多。
只擋「這一次」：同一個閒置事件裡，使用者再送一次就放行。

設定檔 ~/.claude/idle-guard.json（可省略）：
  {"enabled": true, "gap_min": 60, "ctx_min": 150000}
全程 fail-open：任何讀檔、解析、寫檔錯誤都放行，不影響正常使用。
"""
import json
import os
import re
import sys
import time
from datetime import datetime

HOME = os.path.expanduser("~")
CFG_PATH = os.path.join(HOME, ".claude", "idle-guard.json")
STATE_PATH = os.path.join(HOME, ".claude", "idle-guard-state.json")
LOG_PATH = os.path.join(HOME, ".claude", "idle-guard.log")
# cache-keepalive mod 保活成功時寫的時間檔（{ session_id: 毫秒 }）。保活的 fork 不寫進對話紀錄，
# 只看對話紀錄會把「保活過、快取還在」當成閒置過久而誤擋（2026-10-30 <使用者> 核可）
PING_PATH = os.path.join(HOME, ".claude", "keepalive-ping.json")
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
    except OSError:
        pass


def _log(session, action, gap, ctx):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:  # 不記 prompt 內容
            f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "session": (session or "")[:8],
                                "action": action, "gap_min": round(gap), "ctx": ctx}) + "\n")
    except OSError:
        pass


def _log_error(exc, msg):
    try:
        now = datetime.now().astimezone()
        directory = os.environ.get("ENGRAM_MOD_ERRORS") or os.path.join(os.path.expanduser("~"), ".claude", "mod-errors")
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, f"idle_guard_{now:%Y-%m-%d}.txt"), "a", encoding="utf-8") as f:
            f.write(f'{now.isoformat(timespec="seconds")}\t例外，放行\t{type(exc).__name__}: {msg}\n')
    except Exception:
        pass  # 留痕失敗也必須放行


def main():
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        if not raw.strip():
            return
        data = json.loads(raw)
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
    except json.JSONDecodeError as e:
        _log_error(e, e.msg)  # 不含 JSON 文件原文
    except Exception as e:
        _log_error(e, '處理 hook 輸入失敗（省略原始例外訊息）')


if __name__ == "__main__":
    main()
