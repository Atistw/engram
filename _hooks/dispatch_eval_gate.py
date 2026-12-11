#!/usr/bin/env python3
"""PreToolUse hook（Edit|Write）：GPT 額度夠時，主 session 改程式檔前，本輪要先寫一句外派評估。

2026-11-17 <使用者> 核可（vault 10-操作手冊/2026-11-13_agy派工_交接.md「待查十項」A1 提案 2）：
- 只查本輪有沒有 assistant 文字或 update_plan 項目含「外派評估」「派工：」，判斷不了理由對不對；
  命中的那句每輪記一次到 ~/.claude/gate-log（ev=eval），擋下記 ev=eval-deny，給 code_gate_report.py 週五看。
- thinking 不算；子代理、非程式檔、暫存／GPT 工作區不管；額度行不是「夠」不管。
- 任何例外一律放行，記 ~/.claude/mod-errors/dispatch_eval_gate_<日期>.txt。
- 初版由 GPT terra（gpt_delegate tools=code）依 brief 撰寫，主 session 讀過並改了整份重讀的效能問題。
"""
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

LOG_DIR = Path(os.environ.get('ENGRAM_MOD_ERRORS') or Path.home() / '.claude' / 'mod-errors')
GATE_DIR = Path(os.environ.get('ENGRAM_GATE_LOG') or Path.home() / '.claude' / 'gate-log')
TAIL_BYTES = 400_000
EXT = re.compile(r'\.(py|ts|tsx|js|jsx|mjs|cjs|ps1|sh|bat|cmd|go|rs|java|cs|sql)$', re.I)
EXCLUDED = re.compile(r'(^|/)(\.?tmp|temp|\.?scratchpad|scratch|gpt-work)(/|$)', re.I)


def note(kind, detail):
    """放行時記錄例外；記錄失敗不影響工作。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / f'dispatch_eval_gate_{datetime.now():%Y-%m-%d}.txt').open('a', encoding='utf-8') as f:
            f.write(f'{datetime.now().isoformat(timespec="seconds")}\t{kind}\t{detail}\n')
    except OSError:
        pass


def parse(raw, first_line=1):
    entries = []
    for number, line in enumerate(raw.decode('utf-8', errors='replace').splitlines(), first_line):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and not entry.get('isSidechain'):
            entries.append((number, entry))
    return entries


def is_start(entry):
    if entry.get('type') != 'user' or not isinstance(entry.get('message'), dict):
        return False
    content = entry['message'].get('content')
    if isinstance(content, str):
        return True
    if not isinstance(content, list):
        return False
    types = [block.get('type') for block in content if isinstance(block, dict)]
    return 'text' in types and 'tool_result' not in types


def read_turn(path):
    with open(path, 'rb') as f:
        f.seek(0, 2)
        start = max(0, f.tell() - TAIL_BYTES)
        f.seek(start)
        tail = f.read()
        discarded = False
        if start:
            # 僅在從行中間開始時捨棄不完整的第一行。
            f.seek(start - 1)
            if f.read(1) != b'\n':
                end = tail.find(b'\n')
                tail = tail[end + 1:] if end >= 0 else b''
                discarded = True
        entries = parse(tail)
        starts = [i for i, (_, e) in enumerate(entries) if is_start(e)]
        if not starts and start:
            f.seek(0)
            entries = parse(f.read())
            starts = [i for i, (_, e) in enumerate(entries) if is_start(e)]
        elif starts and start and not entries[starts[-1]][1].get('uuid'):
            # 無 uuid 時才需要原檔行號；只計數前綴，不重新解析它（有 uuid 就不整份讀，免得每次 Edit 都讀幾 MB）。
            f.seek(0)
            prefix = f.read(start)
            offset = prefix.count(b'\n') + int(discarded)
            entries = [(n + offset, e) for n, e in entries]
        if not starts:
            return None
        i = starts[-1]
        number, entry = entries[i]
        return entry.get('uuid') or number, [e for _, e in entries[i + 1:]]


def matched_line(text):
    if isinstance(text, str):
        for line in text.splitlines():
            if '外派評估' in line or '派工：' in line:
                return line[:200]
    return None


def evaluation(entry):
    if entry.get('type') != 'assistant' or not isinstance(entry.get('message'), dict):
        return None
    blocks = entry['message'].get('content')
    if not isinstance(blocks, list):
        return None
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get('type') == 'text':
            result = matched_line(block.get('text'))
            if result is not None:
                return result
        if block.get('type') == 'tool_use' and isinstance(block.get('name'), str) and block['name'].endswith('update_plan'):
            inp = block.get('input')
            items = inp.get('items') if isinstance(inp, dict) else None
            if isinstance(items, list):
                for item in items:
                    result = matched_line(item.get('content')) if isinstance(item, dict) else None
                    if result is not None:
                        return result
    return None


def log_event(ev, turn, file, text=None):
    """寫入台灣日期的紀錄；寫入失敗一律忽略。"""
    try:
        now = datetime.now(timezone.utc)
        date = now.astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d')
        GATE_DIR.mkdir(parents=True, exist_ok=True)
        path = GATE_DIR / f'code-gate_{date}.jsonl'
        if ev == 'eval' and path.exists():
            with path.open(encoding='utf-8') as f:
                for line in f:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and row.get('ev') == 'eval' and row.get('turn') == turn:
                        return
        row = {'t': now.isoformat(), 'ev': ev, 'turn': turn, 'file': file}
        if ev == 'eval':
            row['text'] = text
        with path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    except Exception:
        pass


def decide(data):
    """回傳擋下的理由；任何例外均記錄並放行。"""
    try:
        if data.get('tool_name') not in ('Edit', 'Write') or data.get('agent_id') or data.get('agent_type'):
            return None
        file = (data.get('tool_input') or {}).get('file_path')
        if not isinstance(file, str):
            return None
        path = file.replace('\\', '/')
        if not EXT.search(path) or EXCLUDED.search(path):
            return None
        turn_data = read_turn(data.get('transcript_path'))
        if not turn_data:
            return None
        turn, entries = turn_data
        quota = None
        for entry in entries:
            att = entry.get('attachment')
            if entry.get('type') != 'attachment' or not isinstance(att, dict) or att.get('type') != 'hook_additional_context':
                continue
            content = att.get('content')
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, str) and 'GPT 額度' in item:
                        quota = item
        if quota is None or '：夠' not in quota:
            return None
        name = path.rsplit('/', 1)[-1]
        for entry in entries:
            text = evaluation(entry)
            if text is not None:
                log_event('eval', turn, name, text)
                return None
        log_event('eval-deny', turn, name)
        return (f'外派評估閘：GPT 額度夠，而你要改程式檔 {name}，這一輪還沒寫外派評估。'
                '先在回覆文字寫一句『外派評估：派／不派，因為…』（或在任務清單加『派工：…』項），再重送。'
                '規格清楚、自成一體、能離線驗收的整包 → 改走 gpt_delegate 或 agy_delegate；'
                '要現場脈絡、邊做邊決定 → 寫明理由後自己做。')
    except Exception as e:
        note('例外，放行', f'{type(e).__name__}: {e}'[:200])
        return None


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8', errors='replace'))
        reason = decide(data)
        if reason:
            out = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                          'permissionDecisionReason': reason}}
            sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode('utf-8'))
    except Exception as e:
        note('例外，放行', f'{type(e).__name__}: {e}'[:200])


if __name__ == '__main__':
    main()
