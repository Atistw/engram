"""Unit tests for Antigravity 2.0 Phase 2 governance hooks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HOOKS_DIR = Path(__file__).resolve().parent
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))


def _run_hook(script_name: str, payload: dict, env_extra: dict[str, str]) -> dict:
    env = os.environ.copy()
    env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(HOOKS_DIR / script_name)],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        check=True,
    )
    out = proc.stdout.decode("utf-8").strip()
    return json.loads(out) if out else {}


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


class Phase2HooksTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.state_dir = self.tmp / "state"
        self.env = {
            "AGY_STATE_DIR": str(self.state_dir),
            "PSEAL_STORE": str(self.tmp / "seals.jsonl"),
            "PSEAL_ERRDIR": str(self.state_dir / "hook-errors"),
        }

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_direct_mcp_matchers_and_model_tiers(self):
        import re
        from dispatch_model_gate_agy import evaluate
        config = json.loads((HOOKS_DIR.parent / 'hooks.json').read_text(encoding='utf-8'))
        gpt = 'mcp_engram-delegate_delegate_gpt_delegate'
        claude = 'mcp_other_claude_delegate'
        for event, script in [('PreToolUse', 'dispatch_model_gate_agy.py'), ('PreToolUse', 'dispatch_tracker_agy.py'),
                              ('PostToolUse', 'dispatch_tracker_agy.py'), ('PostToolUse', 'circuit_breaker_agy.py')]:
            self.assertTrue(any(re.fullmatch(group.get('matcher', ''), gpt) and script in json.dumps(group)
                                for hook in config.values() for group in hook.get(event, [])), (event, script))

        def decide(name, args, main='gemini-4-carbon'):
            return evaluate({'modelName': main, 'toolCall': {'name': name, 'args': args}})['decision']

        for model in ('gemini-4-neon-medium', 'gemini-4-neon-high', 'gemini-4-carbon'):
            for args in ({}, {'Model': 'inherit'}):
                self.assertEqual(decide('invoke_subagent', args, model), 'deny')
        for reason in ('選 Neon 因為要查根因', '需要 Carbon 是因為要查根因'):
            self.assertEqual(decide('invoke_subagent', {'Prompt': reason}), 'allow')
        self.assertEqual(decide('invoke_subagent', {'Model': 'hydrogen'}), 'allow')
        for builtin in ('browser', 'image-generator'):
            for model in (None, 'inherit', 'hydrogen', 'custom'):
                self.assertEqual(decide('invoke_subagent', {'TypeName': builtin, 'Model': model}), 'allow')
            self.assertEqual(decide('invoke_subagent', {'TypeName': builtin, 'Model': 'pro'}), 'deny')
        for name, args in ((gpt, {'tier': 'astra'}), (gpt, {'tier': 'terra', 'force': True}), (claude, {'model': 'opus'})):
            self.assertEqual(decide(name, args), 'deny')
        self.assertEqual(decide(gpt, {'tier': 'astra', 'task': '選 Astra 因為要盲測'}), 'allow')
        self.assertEqual(decide(claude, {'model': 'sonnet'}), 'allow')
        self.assertEqual(decide('mcp_other_search', {'tier': 'astra'}), 'allow')

    def test_quota_sources_and_scratch_paths(self):
        transcript = self.tmp / 'quota.jsonl'
        user = {'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'content': '寫程式'}
        payload = {'transcriptPath': str(transcript), 'toolCall': {'name': 'write_file', 'args': {'Path': 'src/a.py'}}}
        for rows, expected in (
            ([{'type': 'PLANNER_RESPONSE', 'content': 'GPT 額度：不夠'}], 'deny'),
            ([{'type': 'OTHER', 'source': 'MODEL', 'content': 'GPT 額度：不夠'}], 'deny'),
            ([{'type': 'OTHER', 'content': '稍後查 GPT 額度'}], 'deny'),
            ([{'type': 'SYSTEM_MESSAGE', 'content': '📊 GPT 額度：不夠'}], 'allow'),
            ([{'type': 'TOOL_RESULT', 'content': json.dumps({'verdict': '不夠'})}], 'allow'),
            ([{'type': 'TOOL_RESULT', 'content': json.dumps({'summary': '📊 GPT 額度 ...：不夠'})},
              {'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': 'GPT 額度：夠'}], 'allow'),
            ([{'type': 'SYSTEM_MESSAGE', 'content': 'GPT 額度：不夠\nGPT 額度：夠'}], 'deny'),
        ):
            with self.subTest(rows=rows):
                _write_jsonl(transcript, [user, *rows])
                self.assertEqual(_run_hook('dispatch_eval_gate_agy.py', payload, self.env)['decision'], expected)
        for path in ('.tmp/code_auto_loop/a.py', 'brain/id/scratch/b.py'):
            payload['toolCall']['args']['Path'] = path
            self.assertEqual(_run_hook('dispatch_eval_gate_agy.py', payload, self.env)['decision'], 'allow')

    def test_breaker_async_notices_and_identical_user_turns(self):
        from circuit_breaker_agy import cb
        transcript = self.tmp / 'breaker.jsonl'
        def run(**payload):
            return _run_hook('circuit_breaker_agy.py', payload, self.env)
        base = {'hookEventName': 'PreInvocation', 'conversationId': 'async', 'invocationNum': 2}
        for message, trigger in [('[Message] sender=a REFUTED', False), ('[Message] sender=a REFUTED', False),
                                 ('<task-notification>CONFIRMED</task-notification>', False),
                                 ('<SYSTEM_MESSAGE>[Message] sender=b REFUTED</SYSTEM_MESSAGE>', False),
                                 ('<SYSTEM_MESSAGE>[Message] sender=c REFUTED</SYSTEM_MESSAGE>', True),
                                 ('[Message] sender=a REFUTED', False)]:
            result = run(**base, lastUserInput=message)
            self.assertEqual(bool(result), trigger)
            if trigger:
                self.assertEqual(result['injectSteps'][0]['systemMessage']['systemMessage'], cb.CONTEXT)
        base |= {'conversationId': 'human', 'invocationNum': 1, 'initialNumSteps': 2,
                 'lastUserInput': '重做', 'transcriptPath': str(transcript)}
        user = {'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'content': '重做'}
        for rows in ([dict(user, step_index=1), dict(user, step_index=9)], [user, user]):
            base['conversationId'] += '-case'
            _write_jsonl(transcript, rows[:1])
            self.assertEqual(run(**base), {})
            self.assertEqual(run(**base), {})
            _write_jsonl(transcript, rows)
            self.assertIn('injectSteps', run(**base))

        for name in ('mcp_other_gpt_delegate', 'mcp_other_claude_delegate'):
            self.assertEqual(run(hookEventName='PostToolUse', conversationId='mcp',
                                 toolCall={'name': name, 'args': {}}, toolResponse='REFUTED'), {})
        self.assertIn('injectSteps', run(hookEventName='PostInvocation', conversationId='mcp'))

    def test_plan_quote_gate_denies_once_then_allows_or_quotes(self) -> None:
        transcript = self.tmp / "t_plan.jsonl"
        _write_jsonl(
            transcript,
            [
                {
                    "step_index": 1,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "content": "<USER_REQUEST>\n繼續把二階段做完\n</USER_REQUEST>",
                }
            ],
        )
        bad_payload = {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-plan-1",
            "transcriptPath": str(transcript),
            "toolCall": {
                "name": "update_steps",
                "args": {"steps": [{"title": "實作護欄", "status": "in_progress"}]},
            },
        }
        res1 = _run_hook("plan_quote_gate_agy.py", bad_payload, self.env)
        self.assertEqual(res1.get("decision"), "deny")
        self.assertIn("『』", res1.get("reason", ""))

        # Same turn second time should allow (deny once per turn)
        res2 = _run_hook("plan_quote_gate_agy.py", bad_payload, self.env)
        self.assertEqual(res2.get("decision"), "allow")

        # Properly quoted in a new conversation should allow immediately
        good_payload = {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-plan-2",
            "transcriptPath": str(transcript),
            "toolCall": {
                "name": "update_steps",
                "args": {
                    "steps": [
                        {"title": "原題：『繼續把二階段做完』→實作六支護欄", "status": "in_progress"}
                    ]
                },
            },
        }
        res3 = _run_hook("plan_quote_gate_agy.py", good_payload, self.env)
        self.assertEqual(res3.get("decision"), "allow")

    def test_dispatch_model_gate_blocks_expensive_and_allows_cheap_or_reason(self) -> None:
        # Expensive subagent without reason -> deny
        deny_res = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {
                        "TypeName": "research",
                        "Role": "Codebase Researcher",
                        "Model": "pro",
                        "Prompt": "幫忙找一下設定檔位置",
                    },
                },
            },
            self.env,
        )
        self.assertEqual(deny_res.get("decision"), "deny")

        # Cheap flash -> allow
        cheap_res = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "claude-opus-4",
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {
                        "TypeName": "research",
                        "Role": "Codebase Researcher",
                        "Model": "flash",
                        "Prompt": "找設定檔",
                    },
                },
            },
            self.env,
        )
        self.assertEqual(cheap_res.get("decision"), "allow")

        # Expensive with explicit reason -> allow
        reason_res = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "claude_delegate",
                        "Arguments": {
                            "model": "opus",
                            "task": "選 Opus 因為要審核給主管的高風險對上提案。",
                        },
                    },
                },
            },
            self.env,
        )
        self.assertEqual(reason_res.get("decision"), "allow")

        # claude_delegate opus without reason -> deny
        opus_deny = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "claude_delegate",
                        "Arguments": {"model": "opus", "task": "幫我檢查縮排"},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(opus_deny.get("decision"), "deny")

        # gpt_delegate astra without reason -> deny
        astra_deny = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "gpt_delegate",
                        "Arguments": {"tier": "astra", "task": "幫我核對清單"},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(astra_deny.get("decision"), "deny")

        # gpt_delegate astra with reason -> allow
        astra_allow = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "gpt_delegate",
                        "Arguments": {"tier": "astra", "task": "選 Astra 因為這是高風險盲測。"},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(astra_allow.get("decision"), "allow")

        # gpt_delegate force=True without reason -> deny
        force_deny = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "gpt_delegate",
                        "Arguments": {"tier": "sol", "force": True, "task": "立刻執行"},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(force_deny.get("decision"), "deny")

        # gpt_delegate force=True with reason -> allow
        force_allow = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "gpt_delegate",
                        "Arguments": {"tier": "sol", "force": True, "task": "強制派工因為線上緊急止血。"},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(force_allow.get("decision"), "allow")

    def test_code_delegate_docs_gate(self) -> None:
        empty_transcript = self.tmp / "t_no_c7.jsonl"
        _write_jsonl(empty_transcript, [])

        c7_transcript = self.tmp / "t_with_c7.jsonl"
        _write_jsonl(
            c7_transcript,
            [
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "tool_calls": [
                        {
                            "name": "mcp_context7_context7_query-docs",
                            "args": {"libraryId": "/dotnet/aspnetcore.docs", "query": "routing"},
                        }
                    ],
                }
            ],
        )

        # qwen_delegate without context7 or exempt reason -> deny
        qwen_deny = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "transcriptPath": str(empty_transcript),
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "qwen_delegate",
                        "Arguments": {"task": "寫一個 FastAPI 端點", "target": "app.py", "test_cmd": ["python", "-E", "-s", "t.py"]},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(qwen_deny.get("decision"), "deny")
        self.assertIn("寫碼外派文件閘", str(qwen_deny.get("reason") or ""))

        # qwen_delegate with stdlib exempt -> allow
        qwen_exempt = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "transcriptPath": str(empty_transcript),
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "qwen_delegate",
                        "Arguments": {"task": "純標準庫寫日期轉換器", "target": "roc.py", "test_cmd": ["python", "-E", "-s", "t.py"]},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(qwen_exempt.get("decision"), "allow")

        # qwen_delegate dry_run=True -> allow
        qwen_dry = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "transcriptPath": str(empty_transcript),
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "qwen_delegate",
                        "Arguments": {"dry_run": True, "task": "寫一個端點", "target": "app.py", "test_cmd": ["python", "-E", "-s", "t.py"]},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(qwen_dry.get("decision"), "allow")

        # gpt_delegate tools=code without context7 -> deny
        gpt_code_deny = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "transcriptPath": str(empty_transcript),
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "gpt_delegate",
                        "Arguments": {"tier": "sol", "tools": "code", "task": "改 ASP.NET Core controller"},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(gpt_code_deny.get("decision"), "deny")

        # gpt_delegate tools=code with context7 in transcript -> allow
        gpt_code_allow = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "transcriptPath": str(c7_transcript),
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "gpt_delegate",
                        "Arguments": {"tier": "sol", "tools": "code", "task": "改 ASP.NET Core controller"},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(gpt_code_allow.get("decision"), "allow")

        # gpt_delegate tools=read -> unaffected (allow)
        gpt_read_allow = _run_hook(
            "dispatch_model_gate_agy.py",
            {
                "hookEventName": "PreToolUse",
                "modelName": "gemini-4-neon-medium",
                "transcriptPath": str(empty_transcript),
                "toolCall": {
                    "name": "call_mcp_tool",
                    "args": {
                        "ToolName": "gpt_delegate",
                        "Arguments": {"tier": "sol", "tools": "read", "task": "檢查這份簡報"},
                    },
                },
            },
            self.env,
        )
        self.assertEqual(gpt_read_allow.get("decision"), "allow")

    def test_dispatch_eval_gate_blocks_code_without_eval_and_allows_with_steps(self) -> None:
        transcript = self.tmp / "t_eval.jsonl"
        _write_jsonl(
            transcript,
            [
                {
                    "step_index": 1,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "content": "<USER_REQUEST>\n幫我寫一支腳本\n</USER_REQUEST>",
                },
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "content": "好的我馬上寫。",
                },
            ],
        )
        payload = {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-eval-1",
            "transcriptPath": str(transcript),
            "toolCall": {
                "name": "write_file",
                "args": {"Path": "D:/repo/scripts/demo.py", "Content": "print(1)"},
            },
        }
        res_deny = _run_hook("dispatch_eval_gate_agy.py", payload, self.env)
        self.assertEqual(res_deny.get("decision"), "deny")

        # Add update_steps with 派工： -> allow
        _write_jsonl(
            transcript,
            [
                {
                    "step_index": 1,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "content": "<USER_REQUEST>\n幫我寫一支腳本\n</USER_REQUEST>",
                },
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "tool_calls": [
                        {
                            "name": "update_steps",
                            "args": {
                                "steps": json.dumps(
                                    [{"title": "派工：全自做，因為只改十行", "status": "in_progress"}],
                                    ensure_ascii=False,
                                )
                            },
                        }
                    ],
                },
            ],
        )
        res_allow = _run_hook("dispatch_eval_gate_agy.py", payload, self.env)
        self.assertEqual(res_allow.get("decision"), "allow")

    def test_circuit_breaker_refutations_and_two_stage_rejections(self) -> None:
        # 2 consecutive refutations in PreInvocation -> inject breaker context
        p1 = {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-cb-1",
            "invocationNum": 1,
            "initialNumSteps": 1,
            "lastUserInput": "<USER_REQUEST>\n等等，不是這個方向\n</USER_REQUEST>",
        }
        self.assertEqual(_run_hook("circuit_breaker_agy.py", p1, self.env), {})

        # Same invocation repeated (invocationNum=2) must NOT double-count
        p1_repeat = dict(p1, invocationNum=2)
        self.assertEqual(_run_hook("circuit_breaker_agy.py", p1_repeat, self.env), {})

        # Second refutation in next turn -> trigger!
        p2 = {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-cb-1",
            "invocationNum": 1,
            "initialNumSteps": 5,
            "lastUserInput": "<USER_REQUEST>\n還是不對，重做\n</USER_REQUEST>",
        }
        res_trigger = _run_hook("circuit_breaker_agy.py", p2, self.env)
        self.assertIn("injectSteps", res_trigger)
        msg = res_trigger["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("熔斷", msg)

        # Two-stage PostToolUse -> PostInvocation for REFUTED
        post_tool = {
            "hookEventName": "PostToolUse",
            "conversationId": "conv-cb-2",
            "toolCall": {"name": "call_mcp_tool", "args": {"ToolName": "gpt_delegate"}},
            "error": "Verifier returned REFUTED",
        }
        self.assertEqual(_run_hook("circuit_breaker_agy.py", post_tool, self.env), {})
        self.assertEqual(_run_hook("circuit_breaker_agy.py", post_tool, self.env), {})

        post_inv = {
            "hookEventName": "PostInvocation",
            "conversationId": "conv-cb-2",
        }
        res_post = _run_hook("circuit_breaker_agy.py", post_inv, self.env)
        self.assertIn("injectSteps", res_post)
        self.assertIn("熔斷", res_post["injectSteps"][0]["systemMessage"]["systemMessage"])

        # Second PostInvocation should be empty (notice consumed)
        self.assertEqual(_run_hook("circuit_breaker_agy.py", post_inv, self.env), {})

    def test_correction_stamp_two_stage(self) -> None:
        post_tool = {
            "hookEventName": "PostToolUse",
            "conversationId": "conv-cs-1",
            "modelName": "gemini-4-neon-medium",
            "toolCall": {
                "name": "read_file",
                "args": {"Path": "D:/vault/99-memory/修正log.md"},
            },
        }
        self.assertEqual(_run_hook("correction_stamp_agy.py", post_tool, self.env), {})

        post_inv = {"hookEventName": "PostInvocation", "conversationId": "conv-cs-1"}
        res = _run_hook("correction_stamp_agy.py", post_inv, self.env)
        self.assertIn("injectSteps", res)
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("修正log 末欄可抄", msg)
        self.assertIn("gemini-4-neon-medium", msg)

        # Consumed
        self.assertEqual(_run_hook("correction_stamp_agy.py", post_inv, self.env), {})

    def test_prediction_seal_stop_and_pre_invocation_settle(self) -> None:
        transcript = self.tmp / "t_pseal.jsonl"
        _write_jsonl(
            transcript,
            [
                {
                    "step_index": 1,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "content": "<USER_REQUEST>\n這兩條路要選哪條？\n</USER_REQUEST>",
                },
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "content": (
                        "請問你要選哪一個方案？\n"
                        "- **A（推薦）**：直接補上快取與退回機制。\n"
                        "- **B**：先維持現狀不動。\n"
                    ),
                },
            ],
        )
        stop_res = _run_hook(
            "prediction_seal_agy.py",
            {
                "hookEventName": "Stop",
                "conversationId": "conv-ps-1",
                "continuationActive": False,
                "transcriptPath": str(transcript),
            },
            self.env,
        )
        self.assertEqual(stop_res, {})
        store_path = Path(self.env["PSEAL_STORE"])
        self.assertTrue(store_path.is_file())
        rows = [json.loads(l) for l in store_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "seal")
        self.assertEqual(rows[0]["rec"], "A")

        # Next turn PreInvocation settles the open seal
        pre_res = _run_hook(
            "prediction_seal_agy.py",
            {
                "hookEventName": "PreInvocation",
                "conversationId": "conv-ps-1",
                "invocationNum": 1,
                "initialNumSteps": 3,
                "lastUserInput": "<USER_REQUEST>\nA\n</USER_REQUEST>",
            },
            self.env,
        )
        self.assertEqual(pre_res, {})
        rows2 = [json.loads(l) for l in store_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(rows2), 2)
        self.assertEqual(rows2[1]["kind"], "settle")
        self.assertEqual(rows2[1]["answer"], "A")
        self.assertEqual(rows2[1]["result"], "命中")


if __name__ == "__main__":
    unittest.main()
