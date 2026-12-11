import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import idle_guard as g  # noqa: E402

CFG = {"enabled": True, "gap_min": 60, "ctx_min": 150000}
NOW = 1_800_000_000.0


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def last(gap_min, ctx):
    t = NOW - gap_min * 60
    return (iso(t), t, ctx)


class Decide(unittest.TestCase):
    def test_block_when_idle_and_big(self):
        self.assertEqual(g.decide(last(61, 200000), "hi", NOW, None, CFG)[0], "block")

    def test_allow_when_not_idle_enough(self):
        self.assertEqual(g.decide(last(59, 900000), "hi", NOW, None, CFG)[0], "allow")

    def test_allow_when_context_small(self):
        self.assertEqual(g.decide(last(600, 100000), "hi", NOW, None, CFG)[0], "allow")

    def test_boundaries(self):
        self.assertEqual(g.decide(last(60, 150000), "hi", NOW, None, CFG)[0], "block")
        self.assertEqual(g.decide(last(60, 149999), "hi", NOW, None, CFG)[0], "allow")

    def test_second_send_in_same_episode_passes(self):
        l = last(90, 300000)
        self.assertEqual(g.decide(l, "hi", NOW, None, CFG)[0], "block")
        self.assertEqual(g.decide(l, "hi", NOW + 20, l[0], CFG)[0], "allow")

    def test_new_episode_blocks_again(self):
        old = last(90, 300000)
        newer = last(80, 310000)
        self.assertEqual(g.decide(newer, "hi", NOW, old[0], CFG)[0], "block")

    def test_automated_and_slash_prompts_pass(self):
        l = last(500, 400000)
        for p in [
            'Another Claude session sent a message:\n<agent-message from="x"> hi',
            "[SYSTEM NOTIFICATION - NOT USER INPUT] x",
            "<task-notification><task-id>1</task-id>",
            "[Subagent hand-back] The text below",
            "/compact",
            "  /clear",
            "The idle-compact plugin sent a message: ...",
        ]:
            self.assertEqual(g.decide(l, p, NOW, None, CFG)[0], "allow", p)

    def test_disabled_and_missing_last(self):
        self.assertEqual(g.decide(last(500, 400000), "hi", NOW, None, {**CFG, "enabled": False})[0], "allow")
        self.assertEqual(g.decide(None, "hi", NOW, None, CFG)[0], "allow")

    def test_reason_text(self):
        r = g.build_reason(95, 312345)
        self.assertIn("95 分鐘", r)
        self.assertIn("312k", r)
        self.assertIn("再送一次", r)
        self.assertIn("2.0 小時", g.build_reason(120, 200000))


def write_transcript(path, events):
    with open(path, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def assistant(t, ctx, side=False):
    e = {"type": "assistant", "timestamp": iso(t), "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": ctx - 10, "cache_creation_input_tokens": 0}}}
    if side:
        e["isSidechain"] = True
    return e


class LastAssistant(unittest.TestCase):
    def test_reads_last_main_event_and_skips_sidechain(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.jsonl")
            write_transcript(p, [assistant(1000, 50000), assistant(2000, 220000), assistant(3000, 999999, side=True),
                                 {"type": "user", "timestamp": iso(2500), "message": {"content": "x"}}])
            ts, t, ctx = g.last_assistant(p)
            self.assertEqual((t, ctx), (2000.0, 220000))

    def test_missing_or_garbage(self):
        self.assertIsNone(g.last_assistant("Z:/nope.jsonl"))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.jsonl")
            Path(p).write_text("not json\n\n{}\n", encoding="utf-8")
            self.assertIsNone(g.last_assistant(p))


def run_hook(home, stdin_obj, raw=None, errors=None):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "ENGRAM_MOD_ERRORS")}  # 模擬 Windows 預設編碼
    env["USERPROFILE"] = home
    env["HOME"] = home
    if errors is not None:
        env["ENGRAM_MOD_ERRORS"] = str(errors)
    data = raw if raw is not None else json.dumps(stdin_obj, ensure_ascii=False).encode("utf-8")
    p = subprocess.run([sys.executable, os.path.join(HERE, "idle_guard.py")], input=data, capture_output=True, env=env)
    return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8", errors="replace")


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, ".claude"))
        self.tp = os.path.join(self.home, "t.jsonl")
        now = time.time()
        write_transcript(self.tp, [assistant(now - 90 * 60, 300000)])

    def tearDown(self):
        self.tmp.cleanup()

    def test_block_then_resend_passes_and_logs_once(self):
        msg = {"session_id": "sess-1234567890", "transcript_path": self.tp, "prompt": "接續上次的工作，幫我看 TASKS"}
        rc, out, _ = run_hook(self.home, msg)
        self.assertEqual(rc, 0)
        o = json.loads(out)  # 在非 UTF-8 預設環境下仍是合法 JSON
        self.assertEqual(o["decision"], "block")
        self.assertIn("閒置", o["reason"])
        rc2, out2, _ = run_hook(self.home, msg)
        self.assertEqual((rc2, out2), (0, ""))
        log = (Path(self.home) / '.claude' / 'idle-guard.log').read_text(encoding='utf-8').strip().splitlines()
        self.assertEqual(len(log), 1)
        self.assertNotIn("TASKS", log[0])  # 不記 prompt

    def test_config_threshold_respected(self):
        (Path(self.home) / '.claude' / 'idle-guard.json').write_text(json.dumps({'ctx_min': 400000}), encoding='utf-8')
        rc, out, _ = run_hook(self.home, {"session_id": "s", "transcript_path": self.tp, "prompt": "hi"})
        self.assertEqual((rc, out), (0, ""))

    def test_override_applies_only_to_matching_session(self):
        # 全域門檻 ctx_min 太高不會擋；只對 "abc" 開頭的 session 把門檻調低
        with open(os.path.join(self.home, ".claude", "idle-guard.json"), "w", encoding="utf-8") as f:
            json.dump({"ctx_min": 900000, "overrides": {"abc": {"ctx_min": 1000, "gap_min": 1}}}, f)
        rc, out, _ = run_hook(self.home, {"session_id": "abc-111", "transcript_path": self.tp, "prompt": "hi"})
        self.assertEqual(json.loads(out)["decision"], "block")
        rc, out, _ = run_hook(self.home, {"session_id": "zzz-111", "transcript_path": self.tp, "prompt": "hi"})
        self.assertEqual((rc, out), (0, ""))

    def test_fail_open_cases(self):
        for raw in [b"not json", b"", b"{}", json.dumps({"transcript_path": "Z:/none", "prompt": "hi"}).encode()]:
            rc, out, _ = run_hook(self.home, None, raw=raw)
            self.assertEqual((rc, out), (0, ""), raw)

    def test_errors_log_without_stdin_and_empty_input_does_not_log(self):
        for errors in (None, Path(self.home) / 'override'):
            log_dir = errors or Path(self.home) / '.claude' / 'mod-errors'
            self.assertEqual(run_hook(self.home, None, raw=b' \n', errors=errors), (0, '', ''))
            self.assertEqual(list(log_dir.glob('*.txt')), [])
            for raw in (b'invalid private prompt', b'[]'):
                self.assertEqual(run_hook(self.home, None, raw=raw, errors=errors), (0, '', ''))
            log = next(log_dir.glob('idle_guard_*.txt')).read_text(encoding='utf-8')
            self.assertEqual(len(log.splitlines()), 2)
            self.assertIn('\t例外，放行\tJSONDecodeError: ', log)
            self.assertIn('\t例外，放行\tAttributeError: ', log)
            self.assertNotIn('private prompt', log)

    def test_automated_prompt_never_blocked(self):
        rc, out, _ = run_hook(self.home, {"session_id": "s", "transcript_path": self.tp,
                                         "prompt": 'Another Claude session sent a message:\n<agent-message from="x">'})
        self.assertEqual((rc, out), (0, ""))


class Keepalive(unittest.TestCase):
    """2026-10-30：保活成功後（fork 不進對話紀錄）不該再擋。"""

    def setUp(self):
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.ping = os.path.join(self.dir, "keepalive-ping.json")

    def write(self, data):
        with open(self.ping, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_recent_ping_allows(self):
        self.write({"sess-1": (NOW - 5 * 60) * 1000})
        l = g.with_keepalive(last(114, 365000), "sess-1", self.ping)
        self.assertEqual(round((NOW - l[1]) / 60), 5)
        self.assertEqual(l[2], 365000)
        self.assertEqual(g.decide(l, "hi", NOW, None, CFG)[0], "allow")

    def test_old_ping_still_blocks(self):
        self.write({"sess-1": (NOW - 70 * 60) * 1000})
        l = g.with_keepalive(last(114, 365000), "sess-1", self.ping)
        self.assertEqual(g.decide(l, "hi", NOW, None, CFG)[0], "block")

    def test_ping_older_than_transcript_ignored(self):
        self.write({"sess-1": (NOW - 200 * 60) * 1000})
        l0 = last(30, 365000)
        self.assertEqual(g.with_keepalive(l0, "sess-1", self.ping), l0)

    def test_other_session_or_missing_or_broken_file(self):
        l0 = last(114, 365000)
        self.write({"sess-2": NOW * 1000})
        self.assertEqual(g.with_keepalive(l0, "sess-1", self.ping), l0)
        self.assertEqual(g.with_keepalive(l0, "sess-1", os.path.join(self.dir, "nope.json")), l0)
        with open(self.ping, "w") as f:
            f.write("{broken")
        self.assertEqual(g.with_keepalive(l0, "sess-1", self.ping), l0)
        self.assertIsNone(g.with_keepalive(None, "sess-1", self.ping))


if __name__ == "__main__":
    unittest.main()
