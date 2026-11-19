"""Stop hook；matcher：無。檢查回答開頭及依據，降低閱讀與查證負擔。
關閉：從 settings.json 移除此 hook；錯誤時放行。"""

import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys


TAIL_BYTES = 3 * 1024 * 1024
BUILTIN_ALLOW = set("API KPI AI Agent Claude GPT Gemini Opus Sonnet Haiku PDF HTML Excel "
                    "PPT Word OK OKR BMC CRM ERP IT ISV SaaS email Email".lower().split())
DETAIL = re.compile(r"詳細|完整|全文|原文|列出來|逐行|逐條")
USER_HELP = re.compile(r"看不懂|不懂|不理解|沒理解|白話|抽象|太玄|難懂|難讀|講人話|語意不明|AI ?味")
WORDS = re.compile(r"[A-Za-z][A-Za-z0-9_\-.]{1,}")
NEGATIVE = re.compile(r"做不到|不可行|沒辦法|無法做到|不存在|沒有現成|自己寫|不支援|行不通|不建議")
# 2026-11-18 主 session：「不建議」常用在庫內判斷，只觸發依據行，不要求一定上網
INFEASIBLE = re.compile(r"做不到|不可行|沒辦法|無法做到|不存在|沒有現成|自己寫|不支援|行不通")
SEARCHED = re.compile(r"搜尋?((?:\s*「[^」]*」[、，,\s]*)+)")
UNCHECKED = re.compile(r"憑記憶|沒查|未查|沒有查")


def home_dir():
    override = os.environ.get("ENGRAM_READABILITY_HOME")
    return Path(override) if override else Path.home()


def state_path(home):
    return home / ".claude/state/readability_gate.jsonl"


def user_text(row):
    """None means this row is not a human-turn boundary (including tool results)."""
    if row.get("type") != "user":
        return None
    content = row.get("message", {}).get("content", "")
    if isinstance(content, list):
        if any(isinstance(block, dict) and block.get("type") == "tool_result"
               for block in content):
            return None
        text = "\n".join(block.get("text", "") for block in content
                         if isinstance(block, dict) and block.get("type") == "text")
    elif isinstance(content, str):
        text = content
    else:
        return None
    return re.sub(r"<system-reminder\b[^>]*>.*?</system-reminder>", "", text,
                  flags=re.DOTALL).strip()


def read_turn(path, tools=None):
    """Read the last turn, optionally collecting tools in chronological order.

    Read at most the final 3 MiB; discard an incomplete leading JSONL row.
    The two-value return remains compatible with existing callers.
    """
    with open(path, "rb") as stream:
        stream.seek(0, 2)
        start = max(0, stream.tell() - TAIL_BYTES)
        stream.seek(start)
        data = stream.read(TAIL_BYTES)
    if start:
        data = data.partition(b"\n")[2]
    reply = ""
    found_assistant = False
    for line in reversed(data.splitlines()):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("isSidechain") is True:
            continue
        question = user_text(row)
        if question is not None:
            return reply, question
        if tools is not None and row.get("type") == "assistant":
            content = row.get("message", {}).get("content", [])
            if isinstance(content, list):
                blocks = [block for block in content if isinstance(block, dict)
                          and block.get("type") == "tool_use"]
                tools[0:0] = blocks
        if not found_assistant and row.get("type") == "assistant":
            # 逐區塊寫入時最後一行可能是 thinking 或 tool_use，往回找到第一個有文字的
            content = row.get("message", {}).get("content", [])
            if isinstance(content, list):
                for block in reversed(content):
                    if isinstance(block, dict) and block.get("type") == "text":
                        reply = block.get("text", "")
                        found_assistant = True
                        break
    return reply, ""


def tool_summary(tools):
    queries, urls, counts = [], [], {}
    for block in tools:
        name = block.get("name")
        if not isinstance(name, str):
            continue
        inputs = block.get("input", {})
        if not isinstance(inputs, dict):
            inputs = {}
        if name == "WebSearch":
            if isinstance(inputs.get("query"), str):
                queries.append(inputs["query"])
        elif name == "WebFetch" or (name.startswith("mcp__Claude_Browser__")
                                    and isinstance(inputs.get("url"), str)):
            if isinstance(inputs.get("url"), str):
                urls.append(inputs["url"])
        else:
            counts[name] = counts.get(name, 0) + 1
    return queries, urls, counts


def normalized(text):
    return re.sub(r"\s+", "", text.lower())


def unquoted(text):
    return re.sub(r"「[^」\n]*」|『[^』\n]*』", "", text)


def check_evidence(reply, queries, urls):
    """Return failure codes and human-readable details for a triggered reply."""
    lines = []
    for line in reply.splitlines():
        line = re.sub(r"^(?:\s+|[-*] |\*\*)+", "", line)
        line = line.replace("**", "")
        if re.match(r"依據[:：]", line):
            lines.append(line)
    failures, reasons = [], []
    if not lines:
        failures.append("missing")
        reasons.append("缺少「依據：」行")
    evidence = lines[-1] if lines else ""
    # 2026-11-18 首擋誤判：解釋規則時引用「沒查證」「做不到」被當成主張；「」裡的字一律不算
    plain = unquoted(reply)
    unchecked = bool(UNCHECKED.search(unquoted(evidence)))
    # 2026-11-18 主 session：內文自承沒查證（Threads 那次「沒查證，不下判斷」）又推薦，也擋
    body_unchecked = bool(re.search(r"沒查證|未查證|沒有查證|只看到名字|只看了搜尋摘要|只看到搜尋摘要", plain))
    if (unchecked or body_unchecked) and "推薦" in plain:
        failures.append("unchecked_reco")
        reasons.append("寫了沒查卻推薦")
    normalized_queries = [normalized(query) for query in queries]
    sources = normalized_queries + [normalized(url) for url in urls]
    # 只認「搜尋」後面的引號；讀了「某檔」不算搜尋關鍵字。逐詞比對：每個詞都出現在同一筆查詢或網址就算
    keywords = [k for seg in SEARCHED.findall(evidence) for k in re.findall(r"「([^」]*)」", seg)]
    for keyword in keywords:
        key = normalized(keyword)
        tokens = [normalized(t) for t in keyword.split() if t.strip()]
        if not key or not (any(key in source for source in sources)
                           or any(query and query in key for query in normalized_queries)
                           or any(tokens and all(t in source for t in tokens) for source in sources)):
            if "fake_query" not in failures:
                failures.append("fake_query")
            reasons.append(f"依據列的「{keyword}」本輪沒搜過")
    if INFEASIBLE.search(plain) and not queries and not urls and not unchecked:
        failures.append("no_search_negative")
        reasons.append("說做不到但本輪沒上網查")
    return failures, reasons


def opening(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"```[^\n]*\n.*?```|```.*?```", "", text, flags=re.DOTALL)
    paragraphs = [part.strip() for part in re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", text)
                  if part.strip()]
    if paragraphs and "\n" not in paragraphs[0] and paragraphs[0].startswith("#"):
        paragraphs.pop(0)
    head = paragraphs[0] if paragraphs else ""
    head = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", head)
    head = head.replace("**", "").replace("__", "")
    return re.sub(r"^[ \t]*[-*>] ", "", head, flags=re.MULTILINE).strip()


def allowlist(home):
    allowed = BUILTIN_ALLOW.copy()
    path = home / ".claude/hooks/readability_allow.txt"
    if not path.exists():
        path = Path(__file__).with_name("readability_allow.txt")
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                word = line.strip()
                if word and not word.startswith("#"):
                    allowed.add(word.lower())
    except FileNotFoundError:
        pass
    return allowed


def append_record(home, record):
    path = state_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_hook(home):
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    active = payload.get("stop_hook_active") is True
    # Active hooks must never block again, even if the transcript is unavailable.
    reply, question = ("", "")
    tools = []
    if not active or payload.get("transcript_path"):
        try:
            reply, question = read_turn(payload["transcript_path"], tools)
        except FileNotFoundError:
            if not active:
                raise
    head = opening(reply)
    allowed = allowlist(home)
    # 2026-11-18 同一個詞只算一次（真實首擋：LINE 出現兩次被算 2 個）
    eng = list(dict.fromkeys(word.rstrip(".") for word in WORDS.findall(head)
                             if word.rstrip(".").lower() not in allowed))
    backticks = head.count("`")
    failures = []
    if len(head) > 150:
        failures.append("len")
    if backticks:
        failures.append("code")
    if len(eng) > 2:
        failures.append("eng")
    skip = None
    if active:
        skip = "stop_hook_active"
    elif len(reply) < 80:
        skip = "short_reply"
    elif DETAIL.search(question):
        skip = "detail_requested"
    elif question.startswith("<"):
        skip = "nonhuman_notification"
    queries, urls, tool_counts = tool_summary(tools)
    evidence = "n/a"
    evidence_fail, evidence_reasons = [], []
    if skip in (None, "detail_requested") and ("推薦" in unquoted(reply) or NEGATIVE.search(unquoted(reply))):
        evidence_fail, evidence_reasons = check_evidence(reply, queries, urls)
        evidence = "fail" if evidence_fail else "pass"
    plain_fail = bool(failures) and skip is None
    result = ("fail" if plain_fail or evidence_fail else
              "skip" if skip else "pass")
    append_record(home, {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "session": payload.get("session_id", ""), "result": result,
        "skip_reason": skip, "head_len": len(head), "backticks": backticks,
        "eng": eng, "fail": failures,
        "evidence": evidence, "evidence_fail": evidence_fail,
        "web": len(queries) + len(urls), "queries": queries,
        "tool_counts": tool_counts,
        # 補寫那輪的「使用者訊息」是本 hook 的要求文字（含「白話」），不算 使用者 抱怨
        "user_help": (not active) and bool(USER_HELP.search(question)),
    })
    if result == "fail":
        if evidence_fail:
            reason = ("依據檢查沒過（" + "／".join(evidence_reasons) +
                      "）。請先補查證：要推薦或說做不到，就實際搜尋（包括搜「有沒有現成做法」"
                      "這類反方向的關鍵字），再在下面補一段結論，結尾一行"
                      "「依據：搜尋「關鍵字1」「關鍵字2」；讀了哪些檔」。"
                      "查完仍不確定就寫「依據：憑記憶，沒查」並拿掉推薦。")
            if plain_fail:
                reason += "補的那段開頭也要白話：三句內、不用代號與英文縮寫。"
            print(json.dumps({"decision": "block", "reason": reason}))
            return
        reasons = []
        if "len" in failures:
            reasons.append(f"開頭 {len(head)} 字超過 150")
        if "code" in failures:
            reasons.append("夾了程式碼標記")
        if "eng" in failures:
            reasons.append("沒解釋的英文詞：" + "、".join(eng))
        reason = ("開頭沒過白話檢查（" + "／".join(reasons) +
                  "）。請在下面補一段，最多三句、150 字內：結論、對 使用者 有什麼差別、"
                  "要他做什麼（沒有就不寫這句）。不要重複上面的內容，不用代號、檔名、"
                  "英文縮寫。補完就結束，不要再做別的事。")
        print(json.dumps({"decision": "block", "reason": reason}))


def report(home, days):
    today = datetime.now().astimezone().date()
    cutoff = today - timedelta(days=days - 1)
    daily = {}
    try:
        stream = state_path(home).open(encoding="utf-8")
    except FileNotFoundError:
        stream = []
    try:
        for line in stream:
            if not line.strip():
                continue
            record = json.loads(line)
            date = datetime.fromisoformat(record["ts"]).astimezone().date()
            if not cutoff <= date <= today:
                continue
            counts = daily.setdefault(date, [0, 0, 0, 0, 0, 0])
            counts[0] += 1
            counts[{"pass": 1, "fail": 2, "skip": 3}[record["result"]]] += 1
            counts[4] += bool(record.get("user_help"))
            counts[5] += record.get("evidence") == "fail"
    finally:
        if hasattr(stream, "close"):
            stream.close()
    lines = ["日期\t檢查數\t通過\t未通過\t略過\t通過率\t使用者求助次數\t依據未過"]
    total = [0] * 6
    for date, counts in sorted(daily.items()):
        lines.append(report_line(str(date), counts))
        total = [a + b for a, b in zip(total, counts)]
    lines.append(report_line("合計", total))
    print("\n".join(lines))


def report_line(label, counts):
    checked, passed, failed, skipped, helped, evidence_failed = counts
    rate = f"{passed / (passed + failed):.1%}" if passed + failed else "—"
    return f"{label}\t{checked}\t{passed}\t{failed}\t{skipped}\t{rate}\t{helped}\t{evidence_failed}"


def log_error(home, error):
    now = datetime.now().astimezone()
    path = home / ".claude/mod-errors" / f"readability_gate_{now.date()}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    message = str(error).replace("\r", "\\r").replace("\n", "\\n")
    with path.open("a", encoding="utf-8") as stream:
        stream.write(f"{now.isoformat(timespec='seconds')} {type(error).__name__}: {message}\n")


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    try:
        home = home_dir()
        args = list(sys.argv[1:] if argv is None else argv)
        if args:
            parser = QuietParser(exit_on_error=False, add_help=False)
            parser.add_argument("command", choices=["report"])
            parser.add_argument("--days", type=int, default=14)
            options = parser.parse_args(args)
            if options.days < 1:
                raise ValueError("--days must be positive")
            report(home, options.days)
        else:
            run_hook(home)
    except (Exception, SystemExit) as error:
        print(f"readability_gate: {error}", file=sys.stderr)
        try:
            log_error(home_dir(), error)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
