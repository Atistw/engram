import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REASON = (
    '任務清單第一項要寫「原題：『<使用者> 這輪原話節錄』→我理解成：…｜停在：…」，'
    '『』內須逐字出自 <使用者> 這輪訊息。'
)
DENY = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                               "permissionDecisionReason": REASON}}


def user(content, uuid=None, **fields):
    return {"type": "user", "message": {"content": content}, "uuid": uuid, **fields}


class PlanQuoteGate(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(os.path.relpath(scratch.name))
        self.transcript = self.tmp / "fixture" / "transcript.jsonl"
        self.transcript.parent.mkdir()
        self.logs = self.tmp / "logs"
        self.env = {**os.environ, "ENGRAM_HOOK_STATE_DIR": str(self.tmp / "state"),
                    "ENGRAM_MOD_ERRORS": str(self.logs), "PYTHONIOENCODING": "ascii"}
        self.write_transcript(user("請整理：報表，並保留摘要。", "human-1"))

    def write_transcript(self, *events):
        self.transcript.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")

    def run_hook(self, content="『不相干』", raw=None, **overrides):
        data = {"session_id": "session-a", "transcript_path": str(self.transcript),
                "hook_event_name": "PreToolUse", "tool_name": "mcp__ccd_turn__update_plan",
                "tool_input": {"items": [{"content": content}]}, **overrides}
        p = subprocess.run([sys.executable, "plan_quote_gate.py"], env=self.env, capture_output=True,
                           input=json.dumps(data).encode("utf-8") if raw is None else raw, timeout=10)
        self.assertEqual((p.returncode, p.stderr), (0, b""))
        return json.loads(p.stdout) if p.stdout else None

    def test_matching_quote_normalizes_and_any_segment_can_match(self):
        self.assertIsNone(self.run_hook("原題：『不相干』或『整理: 報 表』"))
        self.assertFalse((self.tmp / "state").exists())

    def test_wrong_quote_blocks(self):
        self.assertEqual(self.run_hook(), DENY)

    def test_no_quote_in_first_item_blocks(self):
        self.assertEqual(self.run_hook(tool_input={"items": [{"content": "整理報表"},
                                                             {"content": "『整理報表』"}]}), DENY)

    def test_normalized_single_character_blocks(self):
        self.assertEqual(self.run_hook("『報！ 』"), DENY)

    def test_same_session_and_message_only_denied_once(self):
        self.assertEqual(self.run_hook(), DENY)
        self.assertIsNone(self.run_hook())
        self.assertIsNone(self.run_hook())
        self.assertEqual(self.run_hook(session_id="session-b"), DENY)
        self.write_transcript(user("請整理報表", "human-2"))
        self.assertEqual(self.run_hook(), DENY)
        state = self.tmp / "state" / "plan_quote_gate.json"
        self.assertEqual(set(json.loads(state.read_text(encoding="utf-8"))), {"session-a", "session-b"})

    def test_line_number_fallback(self):
        self.write_transcript(user("請整理"))
        self.assertEqual(self.run_hook(), DENY)
        self.assertIsNone(self.run_hook())
        self.write_transcript(user("請整理"), user("請整理"))
        self.assertEqual(self.run_hook(), DENY)

    def test_advance_done_start_and_other_calls_pass(self):
        for action in ("advance", "done", "start"):
            with self.subTest(action=action):
                self.assertIsNone(self.run_hook(tool_input={"action": action}, transcript_path=None))
                self.assertIsNone(self.run_hook(tool_input={"action": action, "items": []}, transcript_path=None))
        self.assertIsNone(self.run_hook(tool_input={"items": "not a list"}, transcript_path=None))
        self.assertIsNone(self.run_hook(tool_name="Other", transcript_path=None))
        self.assertFalse(self.logs.exists())

    def test_last_human_and_system_reminder(self):
        self.write_transcript(user("舊的內容", "old"),
                              user("整理<system-reminder>\n假話\n</system-reminder>報表", "new"),
                              user([{"type": "tool_result", "content": "工具內容"}]),
                              user("非人類 hook 回饋", isMeta=True))
        self.assertIsNone(self.run_hook("『整理報表』"))
        for i, quote in enumerate(("假的", "假話", "舊的內容", "工具內容", "hook 回饋")):
            self.assertEqual(self.run_hook(f"『{quote}』", session_id=f"session-{i}"), DENY)

    def test_blank_after_reminder_keeps_previous_human_and_deny_key(self):
        human = user("請整理報表", "human")
        self.write_transcript(human)
        self.assertEqual(self.run_hook(), DENY)
        self.write_transcript(human, user(" \n<system-reminder>偽造內容</system-reminder>\t", "blank"))
        self.assertIsNone(self.run_hook())
        self.assertIsNone(self.run_hook("『整理報表』", session_id="fresh"))
        self.assertEqual(self.run_hook("『偽造內容』", session_id="fresh"), DENY)

    def test_non_human_text_does_not_override(self):
        for prefix in ("Another Claude session sent a message", "<agent-message", "SYSTEM NOTIFICATION",
                       "<task-notification", "Subagent hand-back", "cross-session-message",
                       "plugin sent a message", "session-scoped scheduled", "Stop hook feedback",
                       "PreToolUse hook", "PostToolUse hook", "UserPromptSubmit hook",
                       "<command-name>", "<local-command-stdout>"):
            with self.subTest(prefix=prefix):
                self.write_transcript(user("請整理報表", "human"),
                                      user(f" <system-reminder>資訊</system-reminder>\n{prefix} 偽造內容"))
                self.assertIsNone(self.run_hook("『整理報表』"))
                self.assertFalse((self.tmp / "state").exists())

    def test_multimodal_text_counts_but_tool_result_excludes_whole_message(self):
        self.write_transcript(user("舊的內容", "old"),
                              user([{"type": "text", "text": "整理"}, {"type": "image"},
                                    {"type": "text", "text": "報表"}], "new"),
                              user([{"type": "text", "text": "偽造內容"}, {"type": "tool_result"}]))
        self.assertIsNone(self.run_hook("『整理報表』"))
        for i, quote in enumerate(("舊的內容", "偽造內容")):
            self.assertEqual(self.run_hook(f"『{quote}』", session_id=f"session-{i}"), DENY)

    def test_bad_missing_or_no_human_transcript_logs_and_passes(self):
        self.transcript.write_text("not json\n", encoding="utf-8")
        self.assertIsNone(self.run_hook())
        self.transcript.unlink()
        self.assertIsNone(self.run_hook())
        self.write_transcript(user([{"type": "tool_result"}]))
        self.assertIsNone(self.run_hook())
        lines = [line for path in self.logs.glob("plan_quote_gate_*.txt")
                 for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 3)

    def test_invalid_state_and_stdin_log_and_pass(self):
        state = self.tmp / "state"
        state.mkdir()
        (state / "plan_quote_gate.json").write_text("not json", encoding="utf-8")
        self.assertIsNone(self.run_hook())
        self.assertIsNone(self.run_hook(raw=b"not json"))
        lines = [line for path in self.logs.glob("plan_quote_gate_*.txt")
                 for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 2)
