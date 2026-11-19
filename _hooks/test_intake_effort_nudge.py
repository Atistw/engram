import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import intake_effort_nudge as h  # noqa: E402

LOG = tempfile.mkdtemp()
h.LOG_DIR = h.Path(LOG)
SID = "sess-1"


def transcript(model):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8")
    f.write(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
    f.write(json.dumps({"type": "assistant", "message": {"model": model, "content": []}}) + "\n")
    f.close()
    return f.name


def trace(**kw):
    d = {"at": "2026-11-11T04:00:00Z", "sessionId": SID, "agentId": None, "from": "high", "to": "high"}
    d.update(kw)
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    f.write(json.dumps(d) + "\n")
    f.close()
    h.TRACE = f.name


def call(skill="transcript-intake", model="claude-sonnet-5-5", **extra):
    d = {"tool_name": "Skill", "tool_input": {"skill": skill}, "transcript_path": transcript(model), "session_id": SID}
    d.update(extra)
    return d


def logged():
    out = []
    for n in os.listdir(LOG):
        with open(os.path.join(LOG, n), encoding="utf-8") as f:
            out += f.read().splitlines()
    return out


class Decide(unittest.TestCase):
    def setUp(self):
        for n in os.listdir(LOG):
            os.remove(os.path.join(LOG, n))
        trace()

    def test_sonnet_high_intake_reminds(self):
        self.assertIn("入庫降檔提醒", h.decide(call()))
        self.assertEqual(logged(), [])

    def test_other_intake_and_plugin_prefix(self):
        self.assertIsNotNone(h.decide(call(skill="notes-intake")))
        self.assertIsNotNone(h.decide(call(skill="my-plugin:transcript-intake")))

    def test_xhigh_and_max_remind(self):
        for lv in ("xhigh", "max"):
            trace(to=lv)
            self.assertIsNotNone(h.decide(call()))

    def test_medium_or_low_silent(self):
        for lv in ("medium", "low"):
            trace(to=lv)
            self.assertIsNone(h.decide(call()))
        self.assertEqual(logged(), [])

    def test_other_skill_silent(self):
        self.assertIsNone(h.decide(call(skill="other-skill")))
        self.assertIsNone(h.decide(call(skill="my-transcript-intake-lite")))

    def test_non_sonnet_silent_without_log(self):
        self.assertIsNone(h.decide(call(model="claude-opus-5-5")))
        self.assertIsNone(h.decide(call(model="claude-haiku-5-5")))
        self.assertEqual(logged(), [])

    def test_other_tool_silent(self):
        self.assertIsNone(h.decide(call(tool_name="Agent")))

    def test_subagent_call_silent(self):
        self.assertIsNone(h.decide(call(agent_id="a1")))

    def test_trace_of_other_session_silent_but_logged(self):
        trace(sessionId="other")
        self.assertIsNone(h.decide(call()))
        self.assertTrue(any("不是本 session" in l for l in logged()))

    def test_trace_last_written_by_subagent_silent_but_logged(self):
        trace(agentId="sub1")
        self.assertIsNone(h.decide(call()))
        self.assertTrue(any("子代理" in l for l in logged()))

    def test_missing_or_broken_trace_logged(self):
        h.TRACE = os.path.join(LOG, "nope.json")
        self.assertIsNone(h.decide(call()))
        self.assertTrue(any("追蹤檔讀不到" in l for l in logged()))

    def test_unreadable_model_logged(self):
        d = call()
        d["transcript_path"] = os.path.join(LOG, "no.jsonl")
        self.assertIsNone(h.decide(d))
        self.assertTrue(any("讀不到主模型" in l for l in logged()))


class Cli(unittest.TestCase):
    def run_hook(self, payload, raw=None):
        env = dict(os.environ, ENGRAM_MOD_ERRORS=LOG, ENGRAM_EFFORT_TRACE=h.TRACE)
        return subprocess.run([sys.executable, os.path.join(HERE, "intake_effort_nudge.py")],
                              input=raw if raw is not None else json.dumps(payload).encode("utf-8"),
                              capture_output=True, env=env)

    def test_stdout_is_valid_additional_context(self):
        trace()
        r = self.run_hook(call())
        out = json.loads(r.stdout.decode("utf-8"))
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertIn("入庫降檔提醒", out["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])

    def test_bad_stdin_fails_open_and_logs(self):
        r = self.run_hook(None, raw=b"not json")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, b"")
        self.assertTrue(any("例外" in l for l in logged()))


if __name__ == "__main__":
    unittest.main()
