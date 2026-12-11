import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dispatch_model_gate as g  # noqa: E402


def transcript(model):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8")
    f.write(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
    f.write(json.dumps({"type": "assistant", "message": {"model": model, "content": []}}) + "\n")
    f.close()
    return f.name


def call(main, **inp):
    return {"tool_name": "Agent", "tool_input": inp, "transcript_path": transcript(main), "cwd": ""}


LOG = tempfile.mkdtemp()
g.LOG_DIR = g.Path(LOG)


def lines(path, entries):
    with open(path, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")
    return path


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

    def test_first_turn_falls_back_to_model_attachment(self):
        # 新 session 第一輪：transcript 只有啟動時的 model 附件，還沒有 assistant
        p = lines(tempfile.mktemp(suffix=".jsonl"), [
            {"type": "user", "message": {"content": "hi"}},
            {"type": "attachment", "isSidechain": False,
             "attachment": {"type": "model", "identity": {"modelId": "claude-opus-5-5"}}},
        ])
        d = {"tool_name": "Agent", "tool_input": {"subagent_type": "general-purpose"}, "transcript_path": p, "cwd": ""}
        self.assertIn("派工模型閘", g.decide(d))
        self.assertEqual(logged(), [])

    def test_attachment_beyond_tail_still_found(self):
        # 實測：第一輪 transcript 442KB，model 附件在開頭，超出尾段 400KB
        p = lines(tempfile.mktemp(suffix=".jsonl"), [
            {"type": "attachment", "attachment": {"type": "model", "identity": {"modelId": "claude-opus-5-5"}}},
            {"type": "api-request-blob", "blob": "x" * (g.TAIL_BYTES + 50_000)},
        ])
        self.assertEqual(g.main_model(p), "claude-opus-5-5")

    def test_later_assistant_overrides_attachment_and_synthetic_ignored(self):
        p = lines(tempfile.mktemp(suffix=".jsonl"), [
            {"type": "attachment", "attachment": {"type": "model", "identity": {"modelId": "claude-opus-5-5"}}},
            {"type": "assistant", "message": {"model": "claude-sonnet-5-5"}},
            {"type": "assistant", "message": {"model": "<synthetic>"}},
            {"type": "assistant", "isSidechain": True, "message": {"model": "claude-opus-5-5"}},
            5,
        ])
        self.assertEqual(g.main_model(p), "claude-sonnet-5-5")

    def test_unknown_main_model_is_logged(self):
        d = call("x", subagent_type="general-purpose", model="opus")
        d["transcript_path"] = "Z:/none.jsonl"
        self.assertIsNone(g.decide(d))
        rows = logged()
        self.assertEqual(len(rows), 1)
        self.assertIn("讀不到主模型，放行", rows[0])
        self.assertIn("model=opus", rows[0])

    def test_opus_main_general_purpose_without_model_blocks(self):
        self.assertIn("派工模型閘", g.decide(call("claude-opus-5-5", subagent_type="general-purpose", prompt="x")))

    def test_opus_main_explicit_opus_blocks(self):
        self.assertIsNotNone(g.decide(call("claude-opus-5-5", subagent_type="general-purpose", model="opus")))

    def test_fable_main_also_counts(self):
        self.assertIsNotNone(g.decide(call("claude-fable-5-2", subagent_type="general-purpose")))

    def test_sonnet_or_haiku_passes(self):
        for m in ("sonnet", "haiku", "claude-sonnet-5-5"):
            self.assertIsNone(g.decide(call("claude-opus-5-5", subagent_type="general-purpose", model=m)), m)

    def test_reason_line_passes(self):
        self.assertIsNone(g.decide(call("claude-opus-5-5", subagent_type="general-purpose",
                                        description="選 Opus 因為要判讀政治動機")))

    def test_sonnet_main_passes(self):
        self.assertIsNone(g.decide(call("claude-sonnet-5-5", subagent_type="general-purpose")))

    def test_exempt_types_pass(self):
        for t in ("verifier", "skeptic", "red-team", "simplifier"):
            self.assertIsNone(g.decide(call("claude-opus-5-5", subagent_type=t, model="opus")), t)

    def test_defined_cheap_agents_pass_without_model(self):
        # ~/.claude/agents/sorter.md 寫 model: haiku、worker.md 寫 model: sonnet
        for t in ("sorter", "worker"):
            if g.defined_model(t, "") is None:
                self.skipTest(f"{t}.md 不在這台電腦")
            self.assertIsNone(g.decide(call("claude-opus-5-5", subagent_type=t)), t)

    def test_fork_needs_reason(self):
        self.assertIn("fork", g.decide(call("claude-opus-5-5", subagent_type="fork")))
        self.assertIsNone(g.decide(call("claude-opus-5-5", subagent_type="fork", description="選 Opus 因為要整段脈絡")))

    def test_unknown_main_model_passes(self):
        d = call("x", subagent_type="general-purpose")
        d["transcript_path"] = "Z:/none.jsonl"
        self.assertIsNone(g.decide(d))

    def test_other_tools_ignored(self):
        d = call("claude-opus-5-5", subagent_type="general-purpose")
        d["tool_name"] = "Bash"
        self.assertIsNone(g.decide(d))


class Process(unittest.TestCase):
    def run_hook(self, stdin):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        env["ENGRAM_MOD_ERRORS"] = LOG
        return subprocess.run([sys.executable, os.path.join(HERE, "dispatch_model_gate.py")],
                              input=stdin.encode("utf-8"), capture_output=True, env=env)

    def test_deny_json_in_plain_environment(self):
        p = self.run_hook(json.dumps(call("claude-opus-5-5", subagent_type="general-purpose")))
        self.assertEqual(p.returncode, 0)
        out = json.loads(p.stdout.decode("utf-8"))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_pass_prints_nothing(self):
        p = self.run_hook(json.dumps(call("claude-opus-5-5", subagent_type="general-purpose", model="sonnet")))
        self.assertEqual((p.returncode, p.stdout), (0, b""))

    def test_web_fetch_without_model_gets_sonnet(self):
        p = self.run_hook(json.dumps(call("claude-opus-5-5", subagent_type="web-fetch", prompt="read x")))
        out = json.loads(p.stdout.decode("utf-8"))["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "allow")
        self.assertEqual(out["updatedInput"], {"subagent_type": "web-fetch", "prompt": "read x", "model": "sonnet"})

    def test_web_fetch_explicit_opus_still_blocks(self):
        p = self.run_hook(json.dumps(call("claude-opus-5-5", subagent_type="web-fetch", model="opus")))
        out = json.loads(p.stdout.decode("utf-8"))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_web_fetch_with_reason_untouched(self):
        p = self.run_hook(json.dumps(call("claude-opus-5-5", subagent_type="web-fetch", description="選 Opus 因為長文")))
        self.assertEqual((p.returncode, p.stdout), (0, b""))

    def test_web_fetch_under_sonnet_main_untouched(self):
        p = self.run_hook(json.dumps(call("claude-sonnet-5-5", subagent_type="web-fetch")))
        self.assertEqual((p.returncode, p.stdout), (0, b""))

    def test_bad_stdin_fails_open(self):
        for n in os.listdir(LOG):
            os.remove(os.path.join(LOG, n))
        p = self.run_hook("not json")
        self.assertEqual((p.returncode, p.stdout), (0, b""))
        self.assertTrue(any("例外，放行" in r for r in logged()))


if __name__ == "__main__":
    unittest.main()
