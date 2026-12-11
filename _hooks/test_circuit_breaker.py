import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime


CONTEXT = (
    "⛔ 熔斷：已連 2 次被推翻／擋回。這輪只做三件事：①原題（引 <使用者> 原話）"
    "②試過什麼、各自為何不行 ③卡在哪、要 <使用者> 決定什麼。不出新版、不再外派。"
)


class CircuitBreaker(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(os.path.relpath(scratch.name))
        self.state = self.tmp / "state" / "breaker" / "session-a.json"
        self.logs = self.tmp / "logs"
        self.env = {**os.environ, "ENGRAM_HOOK_STATE_DIR": str(self.tmp / "state"),
                    "ENGRAM_MOD_ERRORS": str(self.logs), "PYTHONIOENCODING": "ascii"}

    def run_hook(self, event, raw=None, **fields):
        data = {"session_id": "session-a", "hook_event_name": event, **fields}
        p = subprocess.run([sys.executable, "circuit_breaker.py"], env=self.env, capture_output=True,
                           input=json.dumps(data).encode("utf-8") if raw is None else raw, timeout=10)
        self.assertEqual((p.returncode, p.stderr), (0, b""))
        return json.loads(p.stdout) if p.stdout else None

    def prompt(self, text, **fields):
        return self.run_hook("UserPromptSubmit", prompt=text, **fields)

    def tool(self, result, tool="Agent"):
        return self.run_hook("PostToolUse", tool_name=tool, tool_response=result)

    def check_trigger(self, result, event):
        self.assertEqual(result, {"hookSpecificOutput": {"hookEventName": event, "additionalContext": CONTEXT}})

    def test_two_refutations_trigger(self):
        self.assertIsNone(self.prompt("等等，我想改一下"))
        self.check_trigger(self.prompt("這樣還是不對"), "UserPromptSubmit")

    def test_neutral_prompt_resets_and_reminder_is_stripped(self):
        self.assertIsNone(self.prompt("等等"))
        self.assertIsNone(self.prompt("先看報表<system-reminder>\n初衷\n</system-reminder>"))
        self.assertIsNone(self.prompt("重做"))
        self.check_trigger(self.prompt("初衷"), "UserPromptSubmit")

    def test_noise_neither_counts_nor_resets(self):
        self.assertIsNone(self.prompt("<agent-message>重做</agent-message>"))
        self.assertFalse(self.state.exists())
        self.assertIsNone(self.prompt("初衷"))
        self.assertIsNone(self.prompt("SYSTEM NOTIFICATION"))
        self.assertIsNone(self.prompt("plugin sent a message: 等等"))
        self.check_trigger(self.prompt("等等"), "UserPromptSubmit")

    def test_blank_and_hook_or_command_feedback_leave_state_unchanged(self):
        ignored = ["", " \n\t", " \n<system-reminder>重做</system-reminder>\t"]
        for prefix in ("Stop hook feedback", "PreToolUse hook", "PostToolUse hook",
                       "UserPromptSubmit hook", "<command-name>", "<local-command-stdout>"):
            ignored.extend((f" \n{prefix} 一般訊息", f"<system-reminder>資訊</system-reminder>{prefix} 重做"))
        for text in ignored:
            with self.subTest(text=text, state_exists=False):
                self.assertIsNone(self.prompt(text))
                self.assertFalse(self.state.exists())
        self.assertIsNone(self.prompt("重做"))
        before = self.state.read_bytes()
        for text in ignored:
            with self.subTest(text=text, state_exists=True):
                self.assertIsNone(self.prompt(text))
                self.assertEqual(self.state.read_bytes(), before)
        self.check_trigger(self.prompt("等等"), "UserPromptSubmit")

    def test_refuted_and_confirmed_require_word_boundaries(self):
        for result in ("UNREFUTED", {"text": "REFUTED_EXTRA"}):
            with self.subTest(result=result):
                self.assertIsNone(self.tool(result))
                self.assertFalse(self.state.exists())
        self.assertIsNone(self.tool("(REFUTED)"))
        before = self.state.read_bytes()
        for result in ("UNCONFIRMED", {"text": "CONFIRMED_EXTRA"}):
            with self.subTest(result=result):
                self.assertIsNone(self.tool(result))
                self.assertEqual(self.state.read_bytes(), before)
        self.check_trigger(self.tool({"text": "(REFUTED)"}), "PostToolUse")
        self.assertIsNone(self.tool("REFUTED"))
        self.assertIsNone(self.tool({"text": "結果：\nCONFIRMED"}))
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["rejections"], 0)

    def test_two_refuted_tool_results_trigger(self):
        self.assertIsNone(self.tool("REFUTED"))
        self.check_trigger(self.tool("REFUTED", "Task"), "PostToolUse")

    def test_blocked_matches_json_text_and_objects(self):
        self.assertIsNone(self.tool('{"status" :   "blocked"}', "mcp__usage-band__challenge"))
        self.check_trigger(self.tool({"status": "blocked"}), "PostToolUse")
        self.assertIsNone(self.tool({"content": [{"text": '{"status" : "blocked"}'}]}))
        self.check_trigger(self.tool("REFUTED"), "PostToolUse")

    def test_confirmed_resets_but_unrelated_results_do_not(self):
        self.assertIsNone(self.tool("REFUTED"))
        self.assertIsNone(self.tool("CONFIRMED"))
        self.assertIsNone(self.tool("REFUTED"))
        self.assertIsNone(self.tool("irrelevant"))
        self.assertIsNone(self.tool("CONFIRMED", "NotAgent"))
        self.check_trigger(self.tool("REFUTED"), "PostToolUse")

    def test_trigger_resets_both_counters_and_appends_history(self):
        self.assertIsNone(self.tool("REFUTED"))
        self.assertIsNone(self.prompt("重做"))
        self.check_trigger(self.prompt("等等"), "UserPromptSubmit")
        self.assertIsNone(self.prompt("初衷"))
        self.assertIsNone(self.tool("REFUTED"))
        self.check_trigger(self.tool("REFUTED"), "PostToolUse")
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual((state["refutations"], state["rejections"]), (0, 0))
        self.assertEqual([t["原因"] for t in state["triggers"]], ["推翻", "擋回"])
        for trigger in state["triggers"]:
            self.assertIsNotNone(datetime.fromisoformat(trigger["時間"]).tzinfo)

    def test_sessions_are_isolated(self):
        self.assertIsNone(self.prompt("重做"))
        self.assertIsNone(self.prompt("重做", session_id="session-b"))
        self.check_trigger(self.prompt("重做"), "UserPromptSubmit")
        self.check_trigger(self.prompt("重做", session_id="session-b"), "UserPromptSubmit")

    def test_invalid_stdin_and_session_allow_and_log(self):
        self.assertIsNone(self.run_hook("UserPromptSubmit", raw=b'{"broken"'))
        self.assertIsNone(self.prompt("重做", session_id="../escape"))
        self.assertFalse(self.state.parent.exists())
        lines = [line for path in self.logs.glob("circuit_breaker_*.txt")
                 for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 2)
