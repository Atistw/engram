"""Unit tests for Phase 1 Antigravity 2.0 hook adapters."""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


HOOKS_DIR = Path(__file__).resolve().parent
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import agy_common  # noqa: E402
import session_brief_agy as session_brief  # noqa: E402
import readability_gate_agy  # noqa: E402
import style_modes  # noqa: E402
import tier_idle_guard  # noqa: E402
import vault_guards  # noqa: E402


class Phase1HooksTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.state_path = self.tmp_path / "state"
        home = patch.object(Path, 'home', return_value=self.tmp_path / 'fake-home')
        home.start()
        self.addCleanup(home.stop)
        self._old_env = os.environ.get("AGY_STATE_DIR")
        os.environ["AGY_STATE_DIR"] = str(self.state_path)

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("AGY_STATE_DIR", None)
        else:
            os.environ["AGY_STATE_DIR"] = self._old_env
        self._tmp.cleanup()

    def _make_fake_vault(self) -> Path:
        v = self.tmp_path / "engram"
        v.mkdir(parents=True, exist_ok=True)
        (v / "CHANGELOG.md").write_text("- 2026-11-23 line 1\n- 2026-11-22 line 2\n", encoding="utf-8")
        (v / "TASKS.md").write_text(
            "---\nstatus: active\n---\n# 📋 <使用者> 待辦\n\n"
            "- [ ] 測試任務｜下一步｜期限\n\n"
            "<!-- 停讀邊界 -->\n"
            "- [ ] 邊界以下\n",
            encoding="utf-8",
        )
        return v

    # --- 1. vault_guards ---

    def test_vault_guards_write_shrink_and_changelog(self) -> None:
        v = self._make_fake_vault()
        tasks = v / "TASKS.md"
        changelog = v / "CHANGELOG.md"

        res_tasks_shrink = vault_guards.evaluate({
            "cwd": str(v),
            "toolCall": {"name": "write_file", "args": {"Path": str(tasks), "Content": "# short"}},
        })
        self.assertEqual(res_tasks_shrink["decision"], "deny")

        res_cl_drop = vault_guards.evaluate({
            "cwd": str(v),
            "toolCall": {
                "name": "write_file",
                "args": {"Path": str(changelog), "Content": "- 2026-11-23 only new line\n"},
            },
        })
        self.assertEqual(res_cl_drop["decision"], "deny")

        res_cl_ok = vault_guards.evaluate({
            "cwd": str(v),
            "toolCall": {
                "name": "write_file",
                "args": {
                    "Path": str(changelog),
                    "Content": "- 2026-11-23 new\n- 2026-11-23 line 1\n- 2026-11-22 line 2\n",
                },
            },
        })
        self.assertEqual(res_cl_ok["decision"], "allow")

    def test_vault_guards_edit_long_line_above_and_below_boundary(self) -> None:
        v = self._make_fake_vault()
        tasks = v / "TASKS.md"
        long_text = "甲" * 510

        res_above = vault_guards.evaluate({
            "cwd": str(v),
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(tasks), "Target": "- [ ] 測試任務｜下一步｜期限", "Replacement": long_text},
            },
        })
        self.assertEqual(res_above["decision"], "deny")

        res_below = vault_guards.evaluate({
            "cwd": str(v),
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(tasks), "Target": "- [ ] 邊界以下", "Replacement": long_text},
            },
        })
        self.assertEqual(res_below["decision"], "allow")

    def test_vault_guards_run_command_redirect(self) -> None:
        v = self._make_fake_vault()
        res_deny = vault_guards.evaluate({
            "cwd": str(v),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "echo smoke > CHANGELOG.md"}},
        })
        self.assertEqual(res_deny["decision"], "deny")

        for allowed_cmd in ("echo ok >> CHANGELOG.md", "echo ok>>CHANGELOG.md"):
            res_ok = vault_guards.evaluate({
                "cwd": str(v),
                "toolCall": {"name": "run_command", "args": {"CommandLine": allowed_cmd}},
            })
            self.assertEqual(res_ok["decision"], "allow")

    # --- 2. session_brief ---

    def test_session_brief_no_frontmatter_and_no_metadata(self) -> None:
        out = session_brief.handle({})
        steps = out.get("injectSteps", [])
        self.assertEqual(len(steps), 1)
        sm = steps[0]["systemMessage"]
        self.assertNotIn("metadata", sm)
        txt = sm["systemMessage"]
        self.assertIn("【開場載入：<使用者> 的工作訴求", txt)
        self.assertNotIn("node_type: memory", txt)
        self.assertIn("【開場載入：", txt)
        self.assertNotIn("tags:", txt)

    # --- 3. style_modes ---

    def test_style_modes_skips_nonzero_invocation(self) -> None:
        self.assertEqual(style_modes.handle({"invocationNum": 1, "lastUserInput": "hi"}), {})

    def test_style_modes_injects_and_switches(self) -> None:
        # Normal prompt includes 3 style_nudge lines without metadata
        res = style_modes.handle({"invocationNum": 0, "conversationId": "c1", "lastUserInput": "請幫我檢查"})
        sm = res["injectSteps"][0]["systemMessage"]
        self.assertNotIn("metadata", sm)
        msg = sm["systemMessage"]
        self.assertIn("✂️", msg)
        self.assertIn("🎯", msg)
        self.assertIn("↩️", msg)

        # Single-line talk switch persists across conversations
        sw_talk = style_modes.handle({"invocationNum": 0, "conversationId": "c1", "lastUserInput": "溝通：選擇題"})
        self.assertIn("選擇題", sw_talk["injectSteps"][0]["systemMessage"]["systemMessage"])

        res_c2 = style_modes.handle({"invocationNum": 0, "conversationId": "c2", "lastUserInput": "幫我比較"})
        self.assertIn("[溝通模式：選擇題]", res_c2["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Single-line work switch scopes only to its own conversation
        style_modes.handle({"invocationNum": 0, "conversationId": "c1", "lastUserInput": "工作：借鏡"})
        res_c1 = style_modes.handle({"invocationNum": 0, "conversationId": "c1", "lastUserInput": "看這個框架"})
        self.assertIn("[工作流：借鏡評估]", res_c1["injectSteps"][0]["systemMessage"]["systemMessage"])
        res_c2_again = style_modes.handle({"invocationNum": 0, "conversationId": "c2", "lastUserInput": "看這個框架"})
        self.assertNotIn("[工作流：借鏡評估]", res_c2_again["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Turn off work mode
        style_modes.handle({"invocationNum": 0, "conversationId": "c1", "lastUserInput": "工作：關"})
        res_c1_off = style_modes.handle({"invocationNum": 0, "conversationId": "c1", "lastUserInput": "繼續"})
        self.assertNotIn("[工作流：借鏡評估]", res_c1_off["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Multi-line prefix switch + HELP escalation
        res_multi = style_modes.handle({
            "invocationNum": 0,
            "conversationId": "c3",
            "lastUserInput": "工作：潤稿\n這段太抽象看不懂，請重寫",
        })
        m_txt = res_multi["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[工作流：潤稿]", m_txt)
        self.assertIn("[上一則使用者看不懂]", m_txt)

    # --- 4. tier_idle_guard ---

    def test_idle_guard_blocks_once_then_allows(self) -> None:
        t_path = self.tmp_path / "transcript_idle.jsonl"
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        old_dt = now_dt - datetime.timedelta(minutes=90)
        entry = {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "created_at": old_dt.isoformat(),
            "input_tokens": 10000,
            "cache_read_tokens": 180000,
        }
        t_path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        payload = {
            "invocationNum": 0,
            "conversationId": "idle-conv-1",
            "lastUserInput": "繼續剛剛的",
            "transcriptPath": str(t_path),
            "modelName": "gemini-4-neon-medium",
        }
        first = tier_idle_guard.handle(payload, now=now_dt.timestamp())
        self.assertEqual(first.get("terminationBehavior"), "terminate")
        self.assertIn("errorMessage", first["injectSteps"][0])

        # Resending same message proceeds
        second = tier_idle_guard.handle(payload, now=now_dt.timestamp() + 5)
        self.assertNotEqual(second.get("terminationBehavior"), "terminate")

    def test_model_tier_nudge_low_and_neon(self) -> None:
        t_path = self.tmp_path / "transcript_tier.jsonl"
        t_path.write_text("", encoding="utf-8")

        low_res = tier_idle_guard.handle({
            "invocationNum": 0,
            "conversationId": "tier-1",
            "lastUserInput": "請分析王經理背後的政治動機與用意",
            "transcriptPath": str(t_path),
            "modelName": "gemini-3.5-flash",
        })
        self.assertIn("🧭 檔位攔截", low_res["injectSteps"][0]["systemMessage"]["systemMessage"])

        neon_res = tier_idle_guard.handle({
            "invocationNum": 0,
            "conversationId": "tier-1",
            "lastUserInput": "請分析王經理背後的政治動機與用意",
            "transcriptPath": str(t_path),
            "modelName": "gemini-4-neon-medium",
        })
        self.assertIn("🧭 高判斷題提醒", neon_res["injectSteps"][0]["systemMessage"]["systemMessage"])

        neutral_res = tier_idle_guard.handle({
            "invocationNum": 0,
            "conversationId": "tier-1",
            "lastUserInput": "請幫我把這段文字排版",
            "transcriptPath": str(t_path),
            "modelName": "gemini-3.5-flash",
        })
        self.assertEqual(neutral_res, {})

    def test_high_tier_carbon_and_basic_work_nudge(self):
        for model in ('Gemini 4 Carbon', 'gemini-4-neon-high'):
            with self.subTest(model=model):
                result = tier_idle_guard.handle({'modelName': model, 'lastUserInput': '請分析王經理背後的政治動機與用意'})
                self.assertIn('🧭 高判斷題提醒', result['injectSteps'][0]['systemMessage']['systemMessage'])
        for model in ('Gemini 4 Carbon', 'Neon', 'Opus', 'Fable'):
            with self.subTest(model=model):
                result = tier_idle_guard.handle({'modelName': model, 'lastUserInput': '請幫我改錯字'})
                self.assertIn('🪙 降檔提醒', result['injectSteps'][0]['systemMessage']['systemMessage'])

    # --- 5. readability_gate_agy ---

    def test_readability_tool_mappings_and_truncated_turn(self):
        calls = [
            ('ask_question', {'questions': json.dumps([{'question': '選哪個？'}, {'question': '第二題'}])}, 'mcp__ccd_turn__wrap_up', 'ask', '選哪個？'),
            ('read_resource', {'Uri': 'notes://source'}, 'Read', 'file_path', 'notes://source'),
            ('read_resource', {'uri': 'notes://lower'}, 'Read', 'file_path', 'notes://lower'),
            ('call_mcp_tool', {'Arguments': '{"query":"查證"}'}, 'WebSearch', 'query', '查證'),
            ('mcp_fetch', {'Url': 'https://example.org'}, 'WebFetch', 'url', 'https://example.org'),
            *[('mcp_notes', {key: 'source'}, 'Read', 'file_path', 'source') for key in ('chunk_id', 'path', 'file_path', 'uri')],
        ]
        user = {'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'content': '請查證'}
        planner = {'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': '完整回覆',
                   'tool_calls': [{'name': name, 'args': args} for name, args, *_ in calls]}
        short = self.tmp_path / 'transcript.jsonl'
        short.write_text('\n'.join(map(json.dumps, [user, dict(planner, content='縮略', tool_calls=[], truncated_fields=['content'])])), encoding='utf-8')
        self.assertEqual(readability_gate_agy.read_agy_turn(str(short)), ('縮略', '請查證', []))
        self._write_transcript([user, planner])
        reply, question, tools = readability_gate_agy.read_agy_turn(str(short))
        self.assertEqual((reply, question), ('完整回覆', '請查證'))
        self.assertEqual(tools, [{'type': 'tool_use', 'name': target, 'input': {key: value}} for _, _, target, key, value in calls])
        short.write_text('\n'.join(map(json.dumps, [dict(planner, truncated_fields=['content']), user, dict(planner, content='本輪完整')])), encoding='utf-8')
        self.assertEqual(readability_gate_agy.read_agy_turn(str(short))[0], '本輪完整')

    def _write_transcript(self, rows: list[dict]) -> Path:
        p = self.tmp_path / "transcript_full.jsonl"
        p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        return p

    def test_readability_gate_blocks_bad_opening_and_missing_evidence(self) -> None:
        bad_open = "這是一個超過一百五十字的冗長開頭。" + "很長很囉唆的文字" * 20
        p = self._write_transcript([
            {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "<USER_REQUEST>\n請問結果\n</USER_REQUEST>"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": bad_open},
        ])
        res = readability_gate_agy.handle({"conversationId": "rg-1", "continuationActive": False, "transcriptPath": str(p)})
        self.assertEqual(res.get("decision"), "continue")
        self.assertIn("開頭沒過白話檢查", res.get("reason", ""))
        self.assertTrue((self.state_path / "readability_gate.jsonl").is_file())

        # Recommendation without 依據： line (must be >= 80 chars so short_reply does not skip)
        no_ev = (
            "結論：推薦直接採行第一套方案，對目前日常工作流程最直接有效。\n\n"
            "詳細說明：這個做法在現有作業架構下改動最小，也不會影響既有的排程與檔案結構，因此建議優先從第一項開始實作並觀察一週成效。"
        )
        p2 = self._write_transcript([
            {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "要選哪個"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": no_ev},
        ])
        res2 = readability_gate_agy.handle({"conversationId": "rg-2", "continuationActive": False, "transcriptPath": str(p2)})
        self.assertEqual(res2.get("decision"), "continue")
        self.assertIn("依據檢查沒過", res2.get("reason", ""))

    def test_readability_gate_checks_counter_and_allows_compliant_and_active(self) -> None:
        # Missing 反證
        missing_counter = (
            "結論：請從下面兩個方案中選一個。\n\n"
            "A. 先測試方案一：效益是快，代價是要花半小時。\n"
            "B. 先測試方案二：效益是穩，代價是要改設定。\n\n"
            "依據：讀了 plan.md。"
        )
        p_bad = self._write_transcript([
            {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "選哪個"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "tool_calls": [{"name": "read_file", "args": {"Path": json.dumps("d:\\vault\\plan.md")}}],
            },
            {"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": missing_counter},
        ])
        res_bad = readability_gate_agy.handle({"conversationId": "rg-3", "continuationActive": False, "transcriptPath": str(p_bad)})
        self.assertEqual(res_bad.get("decision"), "continue")
        self.assertIn("選項反證檢查沒過", res_bad.get("reason", ""))

        # Compliant reply with unwrapped double-encoded Antigravity args
        good_reply = (
            "結論：推薦先走方案一，實作成本最低，請確認是否開始。\n\n"
            "A. 方案一：效益是半小時完成，代價是僅覆蓋單一情境。\n"
            "反證：plan.md 提到單一情境不涵蓋批次模式。\n"
            "B. 方案二：效益是涵蓋全面，代價是需時兩天。\n"
            "反證：本輪沒讀到。\n\n"
            "依據：搜尋「方案一比較」；讀了 plan.md。"
        )
        p_good = self._write_transcript([
            {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "選哪個"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": json.dumps("d:\\vault\\plan.md")}},
                    {"name": "search_web", "args": {"query": json.dumps("方案一比較")}},
                ],
            },
            {"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": good_reply},
        ])
        res_good = readability_gate_agy.handle({"conversationId": "rg-4", "continuationActive": False, "transcriptPath": str(p_good)})
        self.assertEqual(res_good, {})

        # continuationActive=True never blocks again
        res_active = readability_gate_agy.handle({"conversationId": "rg-3", "continuationActive": True, "transcriptPath": str(p_bad)})
        self.assertEqual(res_active, {})


if __name__ == "__main__":
    unittest.main()
