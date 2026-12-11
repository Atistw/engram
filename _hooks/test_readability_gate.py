import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


PLAIN = "這次修改讓你更容易找到需要的資料，不必再逐頁查找。" * 4


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def assistant(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": text}]}}


class GateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.transcript = self.home / "transcript.jsonl"
        self.env = dict(os.environ, READABILITY_HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")

    def run_gate(self, text=PLAIN, question="請說明結果", rows=None, **extra):
        if rows is None:
            rows = [user(question), assistant(text)]
        self.transcript.write_text("\n".join(json.dumps(row, ensure_ascii=False)
                                              for row in rows) + "\n", encoding="utf-8")
        payload = {"session_id": "test-session", "transcript_path": str(self.transcript),
                   "stop_hook_active": False, "hook_event_name": "Stop"}
        payload.update(extra)
        result = subprocess.run([sys.executable, "readability_gate.py"],
                                input=json.dumps(payload), capture_output=True,
                                text=True, encoding="utf-8", env=self.env, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def records(self):
        path = self.home / ".claude/state/readability_gate.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def record(self):
        return self.records()[-1]

    def test_plain_head_pass(self):
        self.assertEqual(self.run_gate(), "")
        self.assertEqual(self.record()["result"], "pass")
        self.assertEqual(self.record()["session"], "test-session")
        self.assertEqual(self.record()["head_len"], len(PLAIN))

    def test_backticks_block_ascii(self):
        output = self.run_gate(PLAIN + " `資料`")
        self.assertTrue(output.isascii())
        self.assertEqual(len(output.splitlines()), 1)
        self.assertEqual(json.loads(output)["decision"], "block")
        self.assertIn("程式碼標記", json.loads(output)["reason"])
        self.assertEqual(self.record()["fail"], ["code"])
        self.assertEqual(self.record()["backticks"], 2)

    def test_long_head(self):
        self.run_gate("白" * 200)
        self.assertEqual(self.record()["fail"], ["len"])

    def test_three_unknown_words(self):
        output = self.run_gate(PLAIN + " Luna junction toolcalls")
        self.assertEqual(self.record()["fail"], ["eng"])
        for word in ["Luna", "junction", "toolcalls"]:
            self.assertIn(word, json.loads(output)["reason"])

    def test_builtin_allowlist(self):
        self.assertEqual(self.run_gate(PLAIN + " Claude GPT API Luna"), "")
        self.assertEqual(self.record()["eng"], ["Luna"])

    def test_custom_allowlist(self):
        allow = self.home / ".claude/hooks/readability_allow.txt"
        allow.parent.mkdir(parents=True)
        allow.write_text("# 備註\nlUnA\njunction\n\n", encoding="utf-8")
        self.assertEqual(self.run_gate(PLAIN + " Luna junction toolcalls"), "")
        self.assertEqual(self.record()["eng"], ["toolcalls"])

    def test_active_skip(self):
        self.assertEqual(self.run_gate("長" * 200, stop_hook_active=True), "")
        self.assertEqual(self.record()["result"], "skip")

    def test_detail_skip(self):
        for word in ["詳細", "完整", "全文", "原文", "列出來", "逐行", "逐條"]:
            with self.subTest(word=word):
                self.assertEqual(self.run_gate("長" * 200, question=word), "")
                self.assertEqual(self.record()["result"], "skip")

    def test_notification_without_human_boundary(self):
        self.assertEqual(json.loads(self.run_gate("長" * 200, question="  <task-notification>通知"))["decision"], "block")
        self.assertEqual(self.record()["result"], "fail")

    def test_noise_preserves_search(self):
        for noise in ("<task-notification>完成", "<agent-message>完成", "Stop hook feedback: retry"):
            with self.subTest(noise=noise):
                rows = [user("請說明"), tool("WebSearch", query="xyz"), user(noise),
                        assistant(PLAIN + "\n\n推薦。\n依據：搜尋「xyz」")]
                self.assertEqual(self.run_gate(rows=rows), "")
                self.assertEqual(self.record()["queries"], ["xyz"])

    def test_human_remains_boundary_after_noise(self):
        rows = [user("前輪"), tool("WebSearch", query="xyz"), user("<agent-message>完成"),
                user("新問題"), assistant(PLAIN + "\n\n推薦。\n依據：搜尋「xyz」")]
        self.run_gate(rows=rows)
        self.assertEqual(self.record()["evidence_fail"], ["fake_query"])

    def test_heading(self):
        self.assertEqual(self.run_gate("## 標題\n\n" + PLAIN), "")
        self.assertEqual(self.record()["head_len"], len(PLAIN))

    def test_code_fence(self):
        self.assertEqual(self.run_gate("```python\nLuna junction toolcalls\n```\n\n" + PLAIN), "")
        self.assertEqual(self.record()["head_len"], len(PLAIN))

    def test_multistep_last_text(self):
        rows = [user("請說明"), assistant("長" * 200),
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t"}]}},
                user([{"type": "tool_result", "content": "詳細"}]),
                {"type": "assistant", "message": {"content": [
                    {"type": "thinking", "thinking": "略"},
                    {"type": "text", "text": "長" * 200},
                    {"type": "tool_use", "id": "u"},
                    {"type": "text", "text": PLAIN}]}}]
        self.assertEqual(self.run_gate(rows=rows), "")
        self.assertEqual(self.record()["result"], "pass")
        self.assertEqual(self.record()["head_len"], len(PLAIN))

    def test_missing_transcript(self):
        self.assertEqual(self.run_gate(transcript_path=str(self.home / "missing")), "")
        errors = list((self.home / ".claude/mod-errors").glob("*.txt"))
        self.assertTrue(errors or self.records())

    def test_user_help(self):
        self.run_gate(question="我看不懂，請說明")
        self.assertTrue(self.record()["user_help"])

    def test_sidechain(self):
        rows = [user("請說明"), assistant(PLAIN),
                dict(assistant("長" * 200), isSidechain=True),
                dict(user("詳細"), isSidechain=True)]
        self.assertEqual(self.run_gate(rows=rows), "")
        self.assertEqual(self.record()["result"], "pass")

    def test_short_skip(self):
        self.assertEqual(self.run_gate("簡短結論"), "")
        self.assertEqual(self.record()["result"], "skip")

    def test_reminders_and_user_text_list(self):
        question = [{"type": "text", "text": "<system-reminder>詳細 AI味</system-reminder>"},
                    {"type": "text", "text": "請說明"}]
        self.assertEqual(self.run_gate(question=question), "")
        self.assertEqual(self.record()["result"], "pass")
        self.assertFalse(self.record()["user_help"])

    def test_no_old_turn_reply(self):
        self.assertEqual(self.run_gate(rows=[assistant("長" * 200), user("請說明")]), "")
        self.assertEqual(self.record()["result"], "skip")

    def test_last_assistant_without_text(self):
        rows = [user("請說明"), assistant(PLAIN),
                {"type": "assistant", "message": {"content": [{"type": "tool_use"}]}}]
        # 2026-11-18 主 session 改：最後一行沒文字時往回找本輪有文字的那則
        self.assertEqual(self.run_gate(rows=rows), "")
        self.assertEqual(self.record()["result"], "pass")

    def test_markdown_cleanup_and_only_head(self):
        text = "- **" + PLAIN + "** [說明](https://example.com)\n\n" + "長" * 200 + " `Luna junction toolcalls`"
        self.assertEqual(self.run_gate(text), "")
        self.assertEqual(self.record()["head_len"], len(PLAIN) + 3)
        self.assertEqual(self.record()["eng"], [])

    def test_boundaries_and_repeated_words(self):
        self.run_gate("白" * 150)
        self.assertEqual(self.record()["result"], "pass")
        self.run_gate("白" * 151)
        self.assertEqual(self.record()["fail"], ["len"])
        self.run_gate("白" * 80 + " Luna Luna Luna")
        # 2026-11-18 改：同一個詞只算一次
        self.assertEqual(self.record()["eng"], ["Luna"])
        self.assertEqual(self.record()["result"], "pass")
        self.run_gate("白" * 80 + " api. OK. x")
        self.assertEqual(self.record()["eng"], [])

    def test_report(self):
        self.run_gate()
        self.run_gate("長" * 200, question="看不懂")
        self.run_gate("短")
        result = subprocess.run([sys.executable, "readability_gate.py", "report", "--days", "14"],
                                capture_output=True, text=True, encoding="utf-8",
                                env=dict(self.env, PYTHONIOENCODING="utf-8"), timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertIn("通過率", result.stdout)
        self.assertIn("50.0%", result.stdout)
        self.assertIn("合計\t3\t1\t1\t1\t50.0%\t1", result.stdout)

    def test_invalid_json_error_log(self):
        result = subprocess.run([sys.executable, "readability_gate.py"], input="not json",
                                capture_output=True, text=True, env=self.env, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout + result.stderr, "")
        errors = list((self.home / ".claude/mod-errors").glob("*.txt"))
        self.assertEqual(len(errors), 1)
        self.assertIn("JSONDecodeError", errors[0].read_text(encoding="utf-8"))

    def test_tail_limit_and_partial_line(self):
        import readability_gate as gate
        rows = [user("請說明"), assistant(PLAIN)]
        tail = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)
        self.transcript.write_bytes(b'{"padding":"' + b'x' * (3 * 1024 * 1024 + 100)
                                    + b'"}\n' + tail.encode("utf-8"))
        with patch("builtins.open", wraps=open) as opened:
            reply, question = gate.read_turn(self.transcript)
        self.assertEqual((reply, question), (PLAIN, "請說明"))
        self.assertTrue(opened.called)

    def test_all_failures_and_reason_suffix(self):
        output = self.run_gate("白" * 151 + " `Luna junction toolcalls`")
        self.assertEqual(self.record()["fail"], ["len", "code", "eng"])
        self.assertTrue(json.loads(output)["reason"].endswith("補完就結束，不要再做別的事。"))

    def test_active_without_transcript(self):
        self.assertEqual(self.run_gate(stop_hook_active=True,
                                       transcript_path=str(self.home / "missing")), "")
        self.assertEqual(self.record()["skip_reason"], "stop_hook_active")

    def test_report_date_filter(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now().astimezone()
        path = self.home / ".claude/state/readability_gate.jsonl"
        path.parent.mkdir(parents=True)
        records = [
            {"ts": now.astimezone(timezone.utc).isoformat(), "result": "pass", "user_help": True},
            {"ts": (now - timedelta(days=2)).isoformat(), "result": "fail"},
            {"ts": (now + timedelta(days=2)).isoformat(), "result": "fail"},
        ]
        path.write_text("\n".join(json.dumps(row) for row in records), encoding="utf-8")
        result = subprocess.run([sys.executable, "readability_gate.py", "report", "--days", "1"],
                                capture_output=True, text=True, encoding="utf-8",
                                env=dict(self.env, PYTHONIOENCODING="utf-8"), timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertIn("合計\t1\t1\t0\t0\t100.0%\t1", result.stdout)

    def test_invalid_report_args_silent(self):
        for args in [["report", "--days", "0"], ["report", "--unknown"], ["other"]]:
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "readability_gate.py"] + args,
                                        capture_output=True, text=True, env=self.env, timeout=10)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout + result.stderr, "")

    def test_error_logging_failure_is_silent(self):
        import readability_gate as gate
        with patch.dict(os.environ, {"READABILITY_HOME": str(self.home)}), \
                patch.object(gate, "run_hook", side_effect=RuntimeError("測試")), \
                patch.object(gate, "log_error", side_effect=OSError("不可寫")), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(gate.main([]), 0)
        self.assertEqual(output.getvalue(), "")


def tool(name, **inputs):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": name, "input": inputs}]}}


class EvidenceTests(unittest.TestCase):
    # Share only fixture helpers; the original 29 tests remain unchanged.
    setUp = GateTests.setUp
    run_gate = GateTests.run_gate
    records = GateTests.records
    record = GateTests.record


def evidence_test(function):
    setattr(EvidenceTests, function.__name__, function)
    return function


@evidence_test
def test_evidence_missing(self):
    output = self.run_gate(PLAIN + "\n\n推薦這個方案。")
    self.assertIn("缺少", json.loads(output)["reason"])
    self.assertEqual(self.record()["evidence_fail"], ["missing"])


@evidence_test
def test_evidence_query_normalization(self):
    text = PLAIN + "\n\n推薦這個方案。\n依據：搜尋「LINE 現成程式」"
    rows = [user("請說明"), tool("WebSearch", query="line 現成程式 github"), assistant(text)]
    self.assertEqual(self.run_gate(rows=rows), "")
    self.assertEqual(self.record()["evidence"], "pass")
    self.assertEqual(self.record()["queries"], ["line 現成程式 github"])


@evidence_test
def test_evidence_noncontiguous_example(self):
    # 2026-11-18 主 session 改：逐詞比對，每個詞都在同一筆查詢裡就算搜過
    text = PLAIN + "\n\n推薦。\n依據：搜尋「LINE 現成程式」"
    rows = [user("請說明"), tool("WebSearch", query="LINE 非官方 現成程式 github"), assistant(text)]
    self.run_gate(rows=rows)
    self.assertEqual(self.record()["evidence"], "pass")


@evidence_test
def test_evidence_file_quotes_not_keywords(self):
    # 讀了「某檔」的引號不算搜尋關鍵字
    text = PLAIN + "\n\n推薦。\n依據：搜尋「LINE 現成程式」；讀了「CLAUDE.md」"
    rows = [user("請說明"), tool("WebSearch", query="LINE 現成程式"), assistant(text)]
    self.run_gate(rows=rows)
    self.assertEqual(self.record()["evidence"], "pass")


@evidence_test
def test_evidence_not_recommend_without_web_ok(self):
    # 「不建議」只觸發依據行，不要求上網
    self.run_gate(PLAIN + "\n\n這個改法不建議。\n依據：讀了 a.md")
    self.assertEqual(self.record()["evidence"], "pass")


@evidence_test
def test_evidence_body_unchecked_with_reco(self):
    # Threads 那次：內文寫沒查證、依據行只寫讀了貼文，仍推薦 → 擋
    self.run_gate(PLAIN + "\n\n這三個名詞我沒查證。推薦 A。\n依據：讀了貼文")
    self.assertEqual(self.record()["evidence_fail"], ["unchecked_reco"])


@evidence_test
def test_evidence_fake_query(self):
    self.run_gate(PLAIN + "\n\n推薦。\n依據：搜尋「OkLine」")
    self.assertEqual(self.record()["evidence_fail"], ["fake_query"])


@evidence_test
def test_evidence_unchecked_recommendation(self):
    for declaration in ["憑記憶", "沒查", "未查", "沒有查"]:
        with self.subTest(declaration=declaration):
            self.run_gate(PLAIN + "\n\n推薦。\n依據：" + declaration)
            self.assertEqual(self.record()["evidence_fail"], ["unchecked_reco"])


@evidence_test
def test_evidence_not_triggered(self):
    for suffix in ["", "\n依據：憑記憶，沒查"]:
        self.assertEqual(self.run_gate(PLAIN + suffix), "")
        self.assertEqual(self.record()["evidence"], "n/a")
        self.assertEqual(self.record()["evidence_fail"], [])


@evidence_test
def test_evidence_negative(self):
    self.run_gate(PLAIN + "\n\n這個做不到。\n依據：讀了 a.md")
    self.assertEqual(self.record()["evidence_fail"], ["no_search_negative"])
    self.assertEqual(self.run_gate(PLAIN + "\n\n這個做不到。\n依據：憑記憶，沒查"), "")
    self.assertEqual(self.record()["evidence"], "pass")


@evidence_test
def test_evidence_detail_still_checked(self):
    output = self.run_gate("長" * 200 + "推薦", question="詳細")
    self.assertTrue(json.loads(output)["reason"].startswith("依據檢查沒過"))
    self.assertNotIn("開頭也要白話", json.loads(output)["reason"])
    self.assertEqual(self.record()["result"], "fail")


@evidence_test
def test_evidence_combined_reason(self):
    output = self.run_gate("長" * 200 + "推薦")
    self.assertTrue(output.isascii())
    reason = json.loads(output)["reason"]
    self.assertTrue(reason.startswith("依據檢查沒過"))
    self.assertTrue(reason.endswith("補的那段開頭也要白話：三句內、不用代號與英文縮寫。"))


@evidence_test
def test_evidence_collect_all_tools(self):
    text = PLAIN + "\n\n推薦。\n依據：搜尋「first」「second」「EXAMPLE.com/a」「example.com/b」"
    rows = [user("請說明"), tool("WebSearch", query="first"),
            user([{"type": "tool_result", "content": "詳細"}]),
            tool("Read", path="a.md"), tool("Read", path="b.md"),
            tool("WebFetch", url="https://example.com/a"),
            tool("mcp__Claude_Browser__open", url="https://example.com/b"),
            tool("mcp__Claude_Browser__click"), tool("WebSearch", query="second"),
            dict(tool("WebSearch", query="ignored"), isSidechain=True), assistant(text)]
    self.assertEqual(self.run_gate(rows=rows), "")
    self.assertEqual(self.record()["web"], 4)
    self.assertEqual(self.record()["queries"], ["first", "second"])
    self.assertEqual(self.record()["tool_counts"], {"Read": 2, "mcp__Claude_Browser__click": 1})


@evidence_test
def test_evidence_markdown_last_line(self):
    for prefix in ["**依據**：", "- 依據：", "  * **依據:**", "依據:"]:
        with self.subTest(prefix=prefix):
            text = PLAIN + "\n\n推薦。\n依據：搜尋「fake」\n" + prefix + "搜尋「x」"
            self.assertEqual(self.run_gate(rows=[user("請說明"), tool("WebSearch", query="x"), assistant(text)]), "")


@evidence_test
def test_evidence_previous_turn_excluded(self):
    rows = [user("上輪"), tool("WebSearch", query="old"), user("本輪"),
            assistant(PLAIN + "\n\n推薦。\n依據：搜尋「old」")]
    self.run_gate(rows=rows)
    self.assertEqual(self.record()["web"], 0)
    self.assertEqual(self.record()["evidence_fail"], ["fake_query"])


@evidence_test
def test_evidence_skips(self):
    for text, options in [("推薦", {}), (PLAIN + "推薦", {"stop_hook_active": True}),
                          (PLAIN + "推薦", {"question": "<notification>"})]:
        self.assertEqual(self.run_gate(text, **options), "")
        self.assertEqual(self.record()["evidence"], "n/a")


@evidence_test
def test_evidence_query_reverse_and_url_direction(self):
    text = PLAIN + "\n\n推薦。\n依據：搜尋「long x query」"
    self.assertEqual(self.run_gate(rows=[user("請說明"), tool("WebSearch", query="x"), assistant(text)]), "")
    self.run_gate(rows=[user("請說明"), tool("WebFetch", url="x"), assistant(text)])
    self.assertEqual(self.record()["evidence_fail"], ["fake_query"])


@evidence_test
def test_evidence_report(self):
    self.run_gate(PLAIN + "推薦")
    result = subprocess.run([sys.executable, "readability_gate.py", "report"],
                            capture_output=True, text=True, encoding="utf-8",
                            env=dict(self.env, PYTHONIOENCODING="utf-8"), timeout=10)
    self.assertEqual(result.returncode, 0)
    self.assertEqual(result.stderr, "")
    self.assertIn("依據未過", result.stdout)
    self.assertIn("合計\t1\t0\t1\t0\t0.0%\t0\t1", result.stdout)


class QuotedMentionTests(unittest.TestCase):
    """2026-11-18 首擋誤判：解釋規則時引用「沒查證」「做不到」不算主張。"""

    def test_quoted_mentions_do_not_fail(self):
        import tempfile, subprocess, sys, json as _j
        from pathlib import Path as _P
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = _P(temp.name)
        text = ("規則說明，第一段夠短。\n\n寫了「沒查」，或內文寫「沒查證」卻推薦就擋；說「做不到、沒有現成」但沒上網也擋。"
                + "細" * 60 + "\n\n- A. 開場自動列（推薦）\n依據：讀了 session_brief.sh")
        rows = [{"type": "user", "message": {"role": "user", "content": "1.上依據行"}},
                {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}]
        t = home / "t.jsonl"
        t.write_text("\n".join(_j.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        p = subprocess.run([sys.executable, str(_P(__file__).with_name("readability_gate.py"))],
                           input=_j.dumps({"session_id": "q", "transcript_path": str(t), "stop_hook_active": False}).encode(),
                           capture_output=True, env={**__import__("os").environ, "READABILITY_HOME": str(home)})
        rec = _j.loads((home / ".claude/state/readability_gate.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(p.stdout.decode().strip(), "")
        self.assertEqual(rec["evidence"], "pass")


class LocalEvidenceTests(unittest.TestCase):
    setUp = GateTests.setUp
    run_gate = GateTests.run_gate
    records = GateTests.records
    record = GateTests.record

    def check_local(self, claim, evidence, tools=(), prefix=()):
        text = PLAIN + "\n\n" + claim + "。\n依據：" + evidence
        output = self.run_gate(rows=[*prefix, user("本輪"), *tools, assistant(text)])
        return output, self.record()

    def test_read_named_and_basename_boundary(self):
        for name in ("不支援", "不存在"):
            output, rec = self.check_local(name, "讀了「a.py」", [tool("Read", file_path="/dir/a.py")])
            self.assertEqual(output, "")
            self.assertEqual(rec["neg_pass_by"], "local_read")
        for evidence in ("讀了其他檔", "讀了 ba.py"):
            output, rec = self.check_local("不支援", evidence, [tool("Read", file_path="/dir/a.py")])
            self.assertIn("no_search_negative_local", rec["evidence_fail"])
            self.assertIn("依據行也沒點名", json.loads(output)["reason"])

    def test_grep_glob_positive_and_tokens(self):
        for name in ("Grep", "Glob"):
            output, rec = self.check_local("不支援", "搜尋「define rule」", [tool(name, pattern="define other rule")])
            self.assertEqual(output, "")
            self.assertEqual(rec["neg_pass_by"], "local_grep")
            self.assertEqual(rec["tool_counts"], {name: 1})

    def test_strict_seven_and_mixed(self):
        for claim in ("做不到", "不可行", "沒辦法", "無法做到", "沒有現成", "自己寫", "行不通", "不支援且沒有現成"):
            output, rec = self.check_local(claim, "讀了 a.py；搜尋「rule」", [tool("Read", file_path="a.py"), tool("Grep", pattern="rule")])
            self.assertIn("no_search_negative", rec["evidence_fail"])
            self.assertIn("說做不到但本輪沒上網查", json.loads(output)["reason"])

    def test_short_pattern_and_separate_patterns(self):
        for tools in ([tool("Grep", pattern="def")], [tool("Grep", pattern="define"), tool("Glob", pattern="rule")]):
            _, rec = self.check_local("不支援", "搜尋「define rule」", tools)
            self.assertIn("fake_query", rec["evidence_fail"])
            self.assertIn("no_search_negative_local", rec["evidence_fail"])

    def test_previous_and_sidechain_excluded(self):
        for t, evidence in ((tool("Read", file_path="a.py"), "讀了 a.py"), (tool("Grep", pattern="rule"), "搜尋「rule」")):
            for old, side in (([user("上輪"), t], []), ([], [dict(t, isSidechain=True)])):
                _, rec = self.check_local("不支援", evidence, side, old)
                self.assertIn("no_search_negative_local", rec["evidence_fail"])
                self.assertEqual(rec["tool_counts"], {})

    def test_invalid_local_fields_and_other_tools(self):
        for t in (tool("Grep"), tool("Grep", pattern=42), tool("Glob", pattern=""), tool("Read", file_path=42), tool("Read", file_path=""), tool("Bash", command="grep rule a.py"), tool("Edit", file_path="a.py"), tool("tokensave", task="rule")):
            _, rec = self.check_local("不支援", "讀了 a.py；搜尋「rule」", [t])
            self.assertIn("no_search_negative_local", rec["evidence_fail"])
            self.assertIn("fake_query", rec["evidence_fail"])
            self.assertEqual(sum(rec["tool_counts"].values()), 1)

    def test_last_evidence_line_only(self):
        _, rec = self.check_local("不支援", "讀了 a.py\n依據：讀了 b.py", [tool("Read", file_path="a.py")])
        self.assertIn("no_search_negative_local", rec["evidence_fail"])

    def test_neg_pass_by_values(self):
        cases = [("不支援", "搜尋「x」", [tool("WebSearch", query="x")], "web"),
                 ("不存在", "讀了 a.py", [tool("Read", file_path="a.py")], "local_read"),
                 ("不存在", "搜尋「x」", [tool("Grep", pattern="x")], "local_grep"),
                 ("做不到", "憑記憶，沒查", [], "unchecked"),
                 ("一般結論", "讀了 a.py", [], None)]
        for claim, evidence, tools, expected in cases:
            _, rec = self.check_local(claim, evidence, tools)
            self.assertEqual(rec["neg_pass_by"], expected)
        _, rec = self.check_local("不支援", "讀了 a.py", [])
        self.assertIsNone(rec["neg_pass_by"])

    def test_old_report_record(self):
        from datetime import datetime
        path = self.home / ".claude/state/readability_gate.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"ts": datetime.now().astimezone().isoformat(), "result": "pass"}) + "\n", encoding="utf-8")
        result = subprocess.run([sys.executable, "readability_gate.py", "report"], capture_output=True, text=True, encoding="utf-8", env=dict(self.env, PYTHONIOENCODING="utf-8"), timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertIn("合計\t1\t1", result.stdout)


class RegressionTests(unittest.TestCase):
    setUp = GateTests.setUp
    run_gate = GateTests.run_gate
    records = GateTests.records
    record = GateTests.record
    check_local = LocalEvidenceTests.check_local

    def test_unicode_filename_boundaries_and_case(self):
        for evidence in ("讀了守則.md2", "讀了守則.mdx", "讀了_守則.md"):
            with self.subTest(evidence=evidence):
                _, rec = self.check_local("不存在", evidence, [tool("Read", file_path="守則.md")])
                self.assertIn("no_search_negative_local", rec["evidence_fail"])
        _, rec = self.check_local("不存在", "讀了 A.PY", [tool("Read", file_path="a.py")])
        self.assertEqual(rec["neg_pass_by"], "local_read")

    def test_known_cjk_suffix(self):
        _, rec = self.check_local("不存在", "讀了外派執行者守則.md", [tool("Read", file_path="守則.md")])
        self.assertEqual(rec["neg_pass_by"], "local_read")

    def test_filename_ascii_boundaries(self):
        for filename, evidence in (("守則.md", "讀了守則.md"), ("a.py", "讀了a.py"),
                                   ("a.py", "讀了/a.py」"), ("a.py", "讀了\\a.py."),
                                   ("a.py", "讀了(a.py)")):
            with self.subTest(evidence=evidence):
                _, rec = self.check_local("不存在", evidence, [tool("Read", file_path=filename)])
                self.assertEqual(rec["neg_pass_by"], "local_read")
        for evidence in ("讀了my-a.py", "讀了foo.a.py", "讀了a.py.bak", "讀了a.py-old", "讀了a.py_foo"):
            with self.subTest(evidence=evidence):
                _, rec = self.check_local("不存在", evidence, [tool("Read", file_path="a.py")])
                self.assertIn("no_search_negative_local", rec["evidence_fail"])

    def test_filename_punctuation_and_suffixes(self):
        for evidence in ("讀了 a.py.", "讀了 a.py,", "讀了 a.py，", "（a.py）", "讀了 a.py)"):
            with self.subTest(evidence=evidence):
                _, rec = self.check_local("不存在", evidence, [tool("Read", file_path="a.py")])
                self.assertEqual(rec["neg_pass_by"], "local_read")
        for evidence in ("讀了 a.pyc", "讀了 a.py2"):
            _, rec = self.check_local("不存在", evidence, [tool("Read", file_path="a.py")])
            self.assertIn("no_search_negative_local", rec["evidence_fail"])

    def test_read_path_strip_windows_and_trailing_slash(self):
        for path in ("  folder/a.py  ", "folder\\\\a.py", "folder/a.py/", "folder\\\\a.py\\\\"):
            with self.subTest(path=path):
                _, rec = self.check_local("不存在", "讀了 a.py", [tool("Read", file_path=path)])
                self.assertEqual(rec["neg_pass_by"], "local_read")

    def test_neg_pass_by_null_for_all_evidence_failures(self):
        cases = [
            ("不存在", None, [tool("WebSearch", query="real")], "missing"),
            ("不存在", "搜尋「fake」", [tool("WebSearch", query="real")], "fake_query"),
            ("不存在且推薦", "沒查", [tool("WebSearch", query="real")], "unchecked_reco"),
            ("沒有現成", "讀了 a.py", [tool("Read", file_path="a.py")], "no_search_negative"),
            ("不存在", "讀了其他檔", [tool("Read", file_path="a.py")], "no_search_negative_local"),
        ]
        for claim, evidence, tools, failure in cases:
            with self.subTest(failure=failure):
                if evidence is None:
                    self.run_gate(rows=[user("本輪"), *tools, assistant(PLAIN + "\n\n" + claim)])
                    rec = self.record()
                else:
                    _, rec = self.check_local(claim, evidence, tools)
                self.assertIn(failure, rec["evidence_fail"])
                self.assertIsNone(rec["neg_pass_by"])

    def test_glob_previous_turn_and_sidechain_excluded(self):
        t = tool("Glob", pattern="rule")
        for old, side in (([user("上輪"), t], []), ([], [dict(t, isSidechain=True)])):
            _, rec = self.check_local("不存在", "搜尋「rule」", side, old)
            self.assertIn("no_search_negative_local", rec["evidence_fail"])
            self.assertIn("fake_query", rec["evidence_fail"])

    def test_missing_blank_and_nondict_inputs(self):
        invalid = [tool("Read"), tool("Glob"), tool("Read", file_path="  "),
                   tool("Glob", pattern="  "), tool("Grep", pattern="  ")]
        for name in ("Read", "Glob", "Grep"):
            row = tool(name)
            row["message"]["content"][0]["input"] = "invalid"
            invalid.append(row)
        for row in invalid:
            with self.subTest(row=row):
                _, rec = self.check_local("不存在", "讀了 a.py；搜尋「rule」", [row])
                self.assertIn("no_search_negative_local", rec["evidence_fail"])
                self.assertIn("fake_query", rec["evidence_fail"])

    def test_absent_unnamed_and_strict_mixed(self):
        _, rec = self.check_local("不存在", "讀了其他檔", [tool("Read", file_path="a.py")])
        self.assertIn("no_search_negative_local", rec["evidence_fail"])
        _, rec = self.check_local("不存在且沒有現成", "讀了 a.py", [tool("Read", file_path="a.py")])
        self.assertIn("no_search_negative", rec["evidence_fail"])

    def test_webfetch_and_unchecked_absent(self):
        _, rec = self.check_local("不存在", "查過網站", [tool("WebFetch", url="https://example.test")])
        self.assertEqual(rec["neg_pass_by"], "web")
        self.assertEqual(rec["web"], 1)
        _, rec = self.check_local("不存在", "沒查", [])
        self.assertEqual(rec["neg_pass_by"], "unchecked")
        self.assertEqual(rec["evidence"], "pass")

    def test_recommendation_local_grep_and_short_pattern(self):
        _, rec = self.check_local("推薦", "搜尋「define rule」", [tool("Grep", pattern="define other rule")])
        self.assertEqual(rec["evidence"], "pass")
        self.assertNotIn("fake_query", rec["evidence_fail"])
        _, rec = self.check_local("推薦", "搜尋「define rule」", [tool("Grep", pattern="def")])
        self.assertIn("fake_query", rec["evidence_fail"])


class CounterTests(unittest.TestCase):
    setUp = GateTests.setUp
    run_gate = GateTests.run_gate
    records = GateTests.records
    record = GateTests.record

    def run_options(self, body, tools=(), **extra):
        reply = PLAIN + "\n\n" + body
        question = extra.pop("question", "請說明結果")
        rows = [user(question), *tools, assistant(reply)]
        return self.run_gate(rows=rows, **extra)

    def assert_counter(self, status, options, failures=(), none=0):
        record = self.record()
        self.assertEqual(record["counter"], status)
        self.assertEqual(record["options"], options)
        self.assertEqual(record["counter_fail"], list(failures))
        self.assertEqual(record["counter_none"], none)

    def test_no_options(self):
        self.assertEqual(self.run_gate(), "")
        self.assert_counter("n/a", 0)

    def test_read_source(self):
        self.assertEqual(self.run_options(
            "  - **A．先做**\n反證：限制見 `舊目錄/NOTES.MD`\n"
            " * B、晚點做\n反證: 限制見 notes.md。",
            [tool("Read", file_path=r"新目錄\notes.md")]), "")
        self.assert_counter("pass", 2)

    def test_bash_source(self):
        self.assertEqual(self.run_options(
            "A: 先做\n反證：`檢查 排程`\nB. 晚點做\n反證：見「排程」",
            [tool("Bash", command="echo 檢查 排程")]), "")
        self.assert_counter("pass", 2)

    def test_other_source_fields(self):
        cases = [tool("Grep", pattern="排程", path="排程目錄"),
                 tool("Glob", pattern="排程", path="排程目錄"),
                 tool("WebFetch", url="https://example.test/排程"),
                 tool("mcp__Claude_Browser__navigate", url="https://example.test/排程"),
                 tool("PowerShell", command="Write-Output 排程"),
                 tool("mcp__ccd_session_mgmt__search_session_transcripts", query="上次排程")]
        for row in cases:
            with self.subTest(tool=row):
                evidence = "排程目錄" if row in cases[:2] else "排程"
                self.assertEqual(self.run_options(
                    f"A. 先做\n反證：`{evidence}`\nB. 晚點\n反證：本輪沒讀到", [row]), "")
                self.assert_counter("pass", 2, none=1)

    def test_checks_all_four_options_and_rejects_old_sources(self):
        reply = PLAIN + ("\n\nA. 甲\n反證：本輪沒讀到\nB. 乙\n反證：本輪沒讀到"
                         "\nC. 丙\n反證：`紀錄.md`\nD. 丁")
        rows = [user("前一輪"), tool("Read", file_path="紀錄.md"), user("這一輪"),
                tool("Write", file_path="紀錄.md"), assistant(reply)]
        block = json.loads(self.run_gate(rows=rows))
        self.assertEqual(block["decision"], "block")
        self.assert_counter("fail", 4, ["選項 C 的反證出處本輪沒讀過", '選項 D 缺「反證：」行'], none=2)

    def test_missing_counter_and_section_boundaries(self):
        missing = '選項 A 缺「反證：」行'
        for heading in ("# 說明", "依據：讀過手冊", "沒驗：細節"):
            with self.subTest(heading=heading):
                output = self.run_options(f"A：先做\n{heading}\n反證：本輪沒讀到\nB：晚點做\n反證：本輪沒讀到")
                block = json.loads(output)
                self.assertEqual(block["decision"], "block")
                self.assertIn(missing, block["reason"])
                self.assert_counter("fail", 2, [missing], none=1)

    def test_missing_source(self):
        reason = "選項 A 的反證沒附出處"
        block = json.loads(self.run_options("A. 現在\n反證：有延誤\nB. 晚點\n反證：本輪沒讀到"))
        self.assertIn(reason, block["reason"])
        self.assert_counter("fail", 2, [reason], none=1)

    def test_unseen_source(self):
        reason = "選項 A 的反證出處本輪沒讀過"
        block = json.loads(self.run_options("A. 現在\n反證：見 news.md\nB. 晚點\n反證：本輪沒讀到",
                                           [tool("Read", file_path="/docs/other.md")]))
        self.assertIn(reason, block["reason"])
        self.assert_counter("fail", 2, [reason], none=1)

    def test_none_is_allowed(self):
        self.assertEqual(self.run_options("A: 現在\n反證：本輪沒讀到\nB: 晚點\n反證：看「排程」",
                                          [tool("WebSearch", query="確認排程")]), "")
        self.assert_counter("pass", 2, none=1)

    def test_only_a_is_not_a_choice(self):
        for body, count in (("A. 說明", 1), ("A. 說明\nA. 再說明", 2), ("A. 說明\nC. 再說明", 2)):
            with self.subTest(body=body):
                self.assertEqual(self.run_options(body), "")
                self.assert_counter("n/a", count)

    def test_active_never_blocks(self):
        self.assertEqual(self.run_options("A. 現在\nB. 晚點", stop_hook_active=True), "")
        self.assert_counter("n/a", 2)
        self.assertEqual(self.record()["skip_reason"], "stop_hook_active")

    def test_wrap_up_ask_without_options(self):
        self.assertEqual(self.run_options("請確認下一步。", [tool("mcp__ccd_turn__wrap_up", ask="何時開始？")]), "")
        self.assert_counter("no_option_lines", 0)
        self.assertEqual(self.run_options("請確認下一步。", [tool("mcp__ccd_turn__wrap_up", ask=42)]), "")
        self.assert_counter("n/a", 0)

    def test_combines_evidence_and_counter_reasons(self):
        output = self.run_options("推薦先做。\nA. 現在\nB. 晚點", question="請詳細說明")
        self.assertEqual(len(output.splitlines()), 1)
        block = json.loads(output)
        self.assertEqual(block["decision"], "block")
        self.assertIn("依據檢查沒過", block["reason"])
        self.assertIn('選項反證檢查沒過（選項 A 缺「反證：」行／選項 B 缺「反證：」行）', block["reason"])
        self.assertEqual(self.record()["skip_reason"], "detail_requested")

    def test_report_counts_counter_failure(self):
        self.run_options("A. 現在\nB. 晚點")
        result = subprocess.run([sys.executable, "readability_gate.py", "report"],
                                capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=10)
        self.assertEqual(result.returncode, 0)
        lines = result.stdout.splitlines()
        self.assertTrue(lines[0].endswith("依據未過\t反證未過"))
        self.assertEqual(lines[-1], "合計\t1\t0\t1\t0\t0.0%\t0\t0\t1")


if __name__ == "__main__":
    unittest.main()
