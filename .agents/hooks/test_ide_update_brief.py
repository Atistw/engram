"""Unit tests for scripts/ide_update_brief.py (Antigravity + Claude Desktop)."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest

VAULT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = VAULT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ide_update_brief as iub  # noqa: E402


class IdeUpdateBriefTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.vault = self.tmp / "vault"
        (self.vault / "99-memory").mkdir(parents=True, exist_ok=True)
        self.state_file = self.tmp / "state" / "ide_fingerprints.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_delta(
        self,
        updated: str = "2026-11-26",
        expires_days: int = 7,
        status: str = "active",
        antigravity_body: str = "- 舊：手動呼子代理 → 新：改用 run_workflow",
        claude_desktop_body: str = "- 舊：舊模式 → 新：新模式",
    ) -> None:
        content = (
            f"---\nupdated: {updated}\nexpires_days: {expires_days}\nstatus: {status}\n---\n\n"
            "# 開發環境舊改新對照卡\n\n"
            "## Antigravity\n"
            f"{antigravity_body}\n\n"
            "## Claude Desktop\n"
            f"{claude_desktop_body}\n"
        )
        (self.vault / "99-memory" / "ide_capabilities_delta.md").write_text(content, encoding="utf-8")

    def test_baseline_then_update_then_steady_then_expired(self) -> None:
        self._write_delta(updated="2026-11-26", expires_days=7)
        today = datetime.date(2026, 11, 26)

        # 1. Baseline: records quietly, injects active delta card only
        p1 = {"fingerprint": "builtin:aaa111", "skills": {"a": 100}, "source": "test", "readable": True}
        out1 = iub.run_check("antigravity", self.vault, self.state_file, probe_result=p1, today=today)
        self.assertNotIn("版本更新偵測", out1)
        self.assertIn("舊改新對照卡｜antigravity", out1)
        self.assertIn("run_workflow", out1)
        self.assertNotIn("Claude Desktop", out1)

        # 2. Version bump: emits alert + skill diff + delta card
        p2 = {"fingerprint": "builtin:bbb222", "skills": {"a": 200, "b": 200}, "source": "test", "readable": True}
        out2 = iub.run_check("antigravity", self.vault, self.state_file, probe_result=p2, today=today)
        self.assertIn("版本更新偵測：antigravity 已迭代", out2)
        self.assertIn("新增內建技能：b", out2)
        self.assertIn("更新內建技能：a", out2)

        # 3. Steady state after delta expires: 0-token empty output
        expired_day = datetime.date(2026, 12, 10)
        out3 = iub.run_check("antigravity", self.vault, self.state_file, probe_result=p2, today=expired_day)
        self.assertEqual(out3, "")

    def test_claude_desktop_classic_and_cli_probe(self) -> None:
        fake_home = self.tmp / "home"
        local_app = self.tmp / "local"
        roam_app = self.tmp / "roam"
        (local_app / "AnthropicClaude" / "app-0.9.1").mkdir(parents=True)
        (local_app / "AnthropicClaude" / "app-0.10.2").mkdir(parents=True)
        pkg_dir = roam_app / "npm" / "node_modules" / "@anthropic-ai" / "claude-code"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "package.json").write_text(json.dumps({"version": "2.1.330"}), encoding="utf-8")

        info = iub._probe_claude_desktop(home=fake_home, local_appdata=local_app, appdata=roam_app)
        self.assertTrue(info["readable"])
        self.assertIn("desktop-classic:app-0.10.2", info["fingerprint"])
        self.assertIn("cli:2.1.330", info["fingerprint"])

    def test_claude_desktop_section_isolation(self) -> None:
        self._write_delta(updated="2026-11-26", expires_days=7)
        today = datetime.date(2026, 11, 26)
        p1 = {"fingerprint": "desktop-msix:1.0.0|cli:2.1.330", "skills": {}, "source": "test", "readable": True}
        out = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p1, today=today)
        self.assertIn("舊改新對照卡｜claude-desktop", out)
        self.assertIn("舊：舊模式 → 新：新模式", out)
        self.assertNotIn("run_workflow", out)

    def test_probe_claude_data_picks_highest_version_with_exe(self) -> None:
        fake_home = self.tmp / "home"
        local_app = self.tmp / "local"
        roam_app = self.tmp / "roam"

        # Two valid versions under Claude-Data
        exe_old = local_app / "Claude-Data" / "claude_abc" / "claude-code" / "2.1.328" / "aaaa1111" / "claude.exe"
        exe_old.parent.mkdir(parents=True)
        exe_old.write_bytes(b"old")

        exe_new = local_app / "Claude-Data" / "claude_abc" / "claude-code" / "2.1.330" / "9424831ad51c" / "claude.exe"
        exe_new.parent.mkdir(parents=True)
        exe_new.write_bytes(b"new")

        # Empty higher version folder without claude.exe must be ignored
        (local_app / "Claude-Data" / "claude_abc" / "claude-code" / "2.1.999" / "deadbeef").mkdir(parents=True)

        # Older broken npm package must not override Claude-Data
        pkg_dir = roam_app / "npm" / "node_modules" / "@anthropic-ai" / "claude-code"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "package.json").write_text(json.dumps({"version": "2.1.304"}), encoding="utf-8")

        info = iub._probe_claude_desktop(home=fake_home, local_appdata=local_app, appdata=roam_app)
        self.assertTrue(info["readable"])
        self.assertIn("cli:2.1.330", info["fingerprint"])
        self.assertNotIn("cli:2.1.328", info["fingerprint"])
        self.assertNotIn("cli:2.1.304", info["fingerprint"])
        self.assertNotIn("cli:2.1.999", info["fingerprint"])

    def test_probe_roaming_claude_code_beats_stale_native_exe(self) -> None:
        # 2026-12 desktop layout: %APPDATA%\Claude\claude-code\<ver>\<hash>\claude.exe
        fake_home = self.tmp / "home"
        local_app = self.tmp / "local"
        roam_app = self.tmp / "roam"
        local_app.mkdir(parents=True)
        for ver in ("2.1.330", "2.1.334"):
            exe = roam_app / "Claude" / "claude-code" / ver / "abc123" / "claude.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"x")
        stale = fake_home / ".local" / "bin" / "claude.exe"
        stale.parent.mkdir(parents=True)
        stale.write_bytes(b"stale")

        info = iub._probe_claude_desktop(home=fake_home, local_appdata=local_app, appdata=roam_app)
        self.assertIn("cli:2.1.334", info["fingerprint"])
        self.assertNotIn("cli-bin:", info["fingerprint"])

    def test_probe_falls_back_to_npm_when_no_claude_data(self) -> None:
        fake_home = self.tmp / "home"
        local_app = self.tmp / "local"
        roam_app = self.tmp / "roam"
        local_app.mkdir(parents=True)

        pkg_dir = roam_app / "npm" / "node_modules" / "@anthropic-ai" / "claude-code"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "package.json").write_text(json.dumps({"version": "2.1.304"}), encoding="utf-8")

        info = iub._probe_claude_desktop(home=fake_home, local_appdata=local_app, appdata=roam_app)
        self.assertTrue(info["readable"])
        self.assertIn("cli:2.1.304", info["fingerprint"])

    def test_pending_reminder_persists_across_sessions_with_full_fingerprint(self) -> None:
        # Delta card older than bump date
        self._write_delta(
            updated="2026-11-20",
            expires_days=7,
            claude_desktop_body="- （暫無待切換項目；下次 `claude-desktop` 版本指紋變動時自動提醒補錄）",
        )
        old_fp = "desktop-msix:1.1.4498.0|cli:2.1.328"
        new_fp = "desktop-msix:1.1.4498.0|cli:2.1.330"
        p1 = {"fingerprint": old_fp, "skills": {}, "source": "test", "readable": True}
        p2 = {"fingerprint": new_fp, "skills": {}, "source": "test", "readable": True}

        day0 = datetime.date(2026, 11, 26)
        # Baseline: silent
        out0 = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p1, today=day0)
        self.assertEqual(out0, "")

        # Version bump: emits alert with full (non-truncated) fingerprints
        out1 = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p2, today=day0)
        self.assertIn("版本更新偵測：claude-desktop 已迭代", out1)
        self.assertIn(f"`{old_fp}` → `{new_fp}`", out1)

        # Next session (+1 day): still reminds and shows elapsed days
        day1 = datetime.date(2026, 11, 27)
        out2 = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p2, today=day1)
        self.assertIn("版本更新偵測：claude-desktop 已迭代", out2)
        self.assertIn(f"`{old_fp}` → `{new_fp}`", out2)
        self.assertIn("已提醒 1 天", out2)

        # Another session (+3 days): still reminds
        day3 = datetime.date(2026, 11, 29)
        out3 = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p2, today=day3)
        self.assertIn("版本更新偵測：claude-desktop 已迭代", out3)
        self.assertIn("已提醒 3 天", out3)

    def test_pending_clears_when_delta_updated_and_filled(self) -> None:
        self._write_delta(
            updated="2026-11-20",
            expires_days=7,
            claude_desktop_body="- （暫無待切換項目）",
        )
        p1 = {"fingerprint": "cli:2.1.328", "skills": {}, "source": "test", "readable": True}
        p2 = {"fingerprint": "cli:2.1.330", "skills": {}, "source": "test", "readable": True}

        day0 = datetime.date(2026, 11, 26)
        iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p1, today=day0)
        out_bump = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p2, today=day0)
        self.assertIn("版本更新偵測：claude-desktop 已迭代", out_bump)

        # Now update delta card with updated >= pending_since and real content
        day1 = datetime.date(2026, 11, 27)
        self._write_delta(
            updated="2026-11-27",
            expires_days=7,
            claude_desktop_body="- 舊：舊指令 → 新：新指令",
        )
        out_cleared = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p2, today=day1)
        self.assertNotIn("版本更新偵測", out_cleared)
        self.assertNotIn("已提醒", out_cleared)
        self.assertIn("舊改新對照卡｜claude-desktop", out_cleared)
        self.assertIn("舊：舊指令 → 新：新指令", out_cleared)

        # After delta card expires, output returns to empty (0 token)
        expired_day = datetime.date(2026, 12, 10)
        out_expired = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p2, today=expired_day)
        self.assertEqual(out_expired, "")

    def test_pending_does_not_clear_when_section_is_placeholder(self) -> None:
        self._write_delta(
            updated="2026-11-20",
            expires_days=7,
            claude_desktop_body="- （暫無待切換項目；下次 `claude-desktop` 版本指紋變動時自動提醒補錄）",
        )
        p1 = {"fingerprint": "cli:2.1.328", "skills": {}, "source": "test", "readable": True}
        p2 = {"fingerprint": "cli:2.1.330", "skills": {}, "source": "test", "readable": True}

        day0 = datetime.date(2026, 11, 26)
        iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p1, today=day0)
        iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p2, today=day0)

        # Delta card frontmatter updated >= pending_since, but section is still a placeholder
        day2 = datetime.date(2026, 11, 28)
        self._write_delta(
            updated="2026-11-28",
            expires_days=7,
            claude_desktop_body="- （暫無待切換項目；下次 `claude-desktop` 版本指紋變動時自動提醒補錄）",
        )
        out = iub.run_check("claude-desktop", self.vault, self.state_file, probe_result=p2, today=day2)
        self.assertIn("版本更新偵測：claude-desktop 已迭代", out)
        self.assertIn("已提醒 2 天", out)
        self.assertIn("`cli:2.1.328` → `cli:2.1.330`", out)


if __name__ == "__main__":
    unittest.main()
