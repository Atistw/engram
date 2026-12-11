"""Exercise the Antigravity hook through its JSON stdin/stdout interface."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HOOK = Path(__file__).with_name("dispatch_eval_gate_agy.py")
USER_INPUT = {"type": "USER_INPUT", "source": "USER_EXPLICIT", "step_index": 1}
FAST = "派工：全自做，因為比較快"
DELEGATED = "派工：外派 GPT Sol（驗收線跑過測試）"


def planner(content="", *calls):
    return {"type": "PLANNER_RESPONSE", "source": "MODEL", "content": content, "tool_calls": list(calls)}


def update_steps(*titles):
    return {"name": "update_steps", "args": {"steps": json.dumps([{"title": title} for title in titles])}}


class DispatchEvalReasonTest(unittest.TestCase):
    def run_hook(self, *entries):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            transcript = root / "transcript.jsonl"
            transcript.write_text(
                "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in (USER_INPUT, *entries)),
                encoding="utf-8",
            )
            payload = {
                "toolCall": {"name": "write_file", "args": {"Path": "src/feature.py"}},
                "transcriptPath": str(transcript),
                "conversationId": "test",
            }
            state = root / "state"
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(HOOK)],
                input=json.dumps(payload), capture_output=True, encoding="utf-8", timeout=10,
                env={
                    **os.environ,
                    "AGY_STATE_DIR": str(state),
                    "ENGRAM_GATE_LOG": str(state / "gate-log"),
                    "ENGRAM_MOD_ERRORS": str(state / "mod-errors"),
                },
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertFalse((state / "hook-errors").exists())
            logs = list((state / "gate-log").glob("*.jsonl"))
            self.assertEqual(len(logs), 1, result.stdout)
            rows = logs[0].read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 1)
            return json.loads(result.stdout), json.loads(rows[0])

    def assert_allowed(self, line, *entries):
        decision, log = self.run_hook(*entries)
        self.assertEqual(decision, {"decision": "allow"})
        self.assertEqual((log["ev"], log["text"]), ("eval", line))

    def assert_rejected(self, line, *entries):
        decision, log = self.run_hook(*entries)
        self.assertEqual(decision["decision"], "deny")
        self.assertIn("白名單", decision["reason"])
        self.assertIn(f"（本次：{line}）", decision["reason"])
        self.assertEqual((log["ev"], log["turn"], log["file"]), ("eval-deny", "test:step:1", "feature.py"))
        self.assertNotIn("text", log)

    def test_faster_is_rejected(self):
        line = "派工：全自做，因為這樣比較快"
        self.assert_rejected(line, planner(line))

    def test_convenience_is_rejected(self):
        line = "外派評估：不派，因為順手省來回"
        self.assert_rejected(line, planner(line))

    def test_negated_delegation_is_rejected(self):
        for line in (
            "外派評估：不派給 GPT，因為比較快",
            "外派評估：不外派給 GPT，因為順手",
            "派工：自做，不用 gpt_delegate 因為省來回",
        ):
            with self.subTest(line=line):
                self.assert_rejected(line, planner(line))

    def test_new_feature_is_not_a_whitelisted_reason(self):
        line = "派工：全自做，因為要寫新功能"
        self.assert_rejected(line, planner(line))

    def test_each_whitelist_category(self):
        for reason in ("只改十行", "要在現場實機操作", "要寫對上簡報", "涉及人事政治", "額度不夠", "外派三次用完"):
            with self.subTest(reason=reason):
                line = f"派工：全自做，因為{reason}"
                self.assert_allowed(line, planner(line))

    def test_whitelisted_reason_even_if_faster(self):
        line = "派工：全自做，因為只改三行比較快"
        self.assert_allowed(line, planner(line))

    def test_delegation_is_allowed(self):
        for line in (
            "派工：外派 GPT Sol 寫程式，驗收線跑過測試",
            "派工：程式外派 gpt 寫，收尾自做",
        ):
            with self.subTest(line=line):
                self.assert_allowed(line, planner(line))

    def test_mixed_delegation_is_allowed(self):
        line = "派工：程式外派 GPT Sol，寫庫自做"
        self.assert_allowed(line, planner(line))

    def test_future_gpt_review_does_not_justify_all_self_exec(self):
        line = "派工：全自做，但之後會給 GPT 審"
        self.assert_rejected(line, planner(line))

    def test_latest_update_allows(self):
        self.assert_allowed(DELEGATED, planner("", update_steps(FAST)), planner("", update_steps(DELEGATED)))

    def test_latest_update_denies(self):
        self.assert_rejected(FAST, planner("", update_steps(DELEGATED)), planner("", update_steps(FAST)))

    def test_latest_line_in_content_wins(self):
        self.assert_allowed(DELEGATED, planner(f"{FAST}\n{DELEGATED}\n備註"))

    def test_tool_calls_take_precedence_over_content(self):
        self.assert_allowed(DELEGATED, planner(FAST, update_steps(DELEGATED)))

    def test_latest_matching_tool_call_wins(self):
        self.assert_rejected(FAST, planner(DELEGATED, update_steps(DELEGATED), update_steps(FAST), update_steps("備註")))

    def test_latest_matching_step_wins(self):
        self.assert_rejected(FAST, planner("", update_steps(DELEGATED, FAST, "備註")))

    def test_no_match_ignores_other_types_and_sources(self):
        decision, log = self.run_hook(
            planner("備註", update_steps("說明")),
            {**planner(DELEGATED), "source": "TOOL"},
            {**planner(DELEGATED), "type": "TOOL_RESULT"},
        )
        self.assertEqual(decision["decision"], "deny")
        self.assertIn("這一輪還沒寫外派評估", decision["reason"])
        self.assertEqual(log["ev"], "eval-deny")

    def test_all_self_exec_overrides_delegation_marker(self):
        line = "派工：全自做，但會外派給 GPT 審"
        self.assert_rejected(line, planner(line))


if __name__ == "__main__":
    unittest.main()
