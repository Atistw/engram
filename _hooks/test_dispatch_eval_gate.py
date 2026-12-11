import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import dispatch_eval_gate as g


def user(content='開始', **kw):
    return {'type': 'user', 'message': {'content': content}, **kw}


def quota(text='GPT 額度：夠'):
    return {'type': 'attachment', 'attachment': {'type': 'hook_additional_context', 'content': [text]}}


def assistant(*blocks):
    return {'type': 'assistant', 'message': {'content': list(blocks)}}


class Decide(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'transcript.jsonl'
        self.old_log, self.old_errors, self.old_tail = g.GATE_DIR, g.LOG_DIR, g.TAIL_BYTES
        g.GATE_DIR, g.LOG_DIR = self.root / 'gate', self.root / 'errors'
        self.addCleanup(self.restore)
        self.entries = [user(uuid='turn1'), quota()]

    def restore(self):
        g.GATE_DIR, g.LOG_DIR, g.TAIL_BYTES = self.old_log, self.old_errors, self.old_tail

    def call(self, tool='Edit', file='src/a.py', **extra):
        self.path.write_text(''.join(json.dumps(e, ensure_ascii=False) + '\n' for e in self.entries), encoding='utf-8')
        return g.decide({'tool_name': tool, 'tool_input': {'file_path': file}, 'transcript_path': str(self.path), **extra})

    def logs(self):
        return [json.loads(line) for p in g.GATE_DIR.glob('*.jsonl') for line in p.read_text(encoding='utf-8').splitlines()]

    def test_deny_and_write(self):
        for tool in ('Edit', 'Write'):
            self.assertIn('外派評估閘', self.call(tool=tool))
        self.assertEqual([r['ev'] for r in self.logs()], ['eval-deny', 'eval-deny'])

    def test_text_logged_once(self):
        self.entries.append(assistant({'type': 'text', 'text': '前言\n外派評估：不派，因為簡單'}))
        self.assertIsNone(self.call())
        self.assertIsNone(self.call())
        self.assertEqual([(r['ev'], r['text']) for r in self.logs()], [('eval', '外派評估：不派，因為簡單')])

    def test_thinking_and_previous_turn(self):
        self.entries.append(assistant({'type': 'thinking', 'thinking': '外派評估：不派'}))
        self.assertIsNotNone(self.call())
        self.entries = [user(), quota(), assistant({'type': 'text', 'text': '外派評估：不派'}), user(), quota()]
        self.assertIsNotNone(self.call())

    def test_plan_and_tool_result(self):
        self.entries += [assistant({'type': 'tool_use', 'name': 'mcp__update_plan', 'input': {'items': [{'content': '派工：自行處理'}]}}), user([{'type': 'tool_result'}])]
        self.assertIsNone(self.call())
        self.assertEqual(self.logs()[0]['text'], '派工：自行處理')

    def test_exemptions(self):
        for text in ('GPT 額度：不夠', '其他'):
            self.entries = [user(), quota(text)]
            self.assertIsNone(self.call())
        self.entries = [user(), quota()]
        self.assertIsNone(self.call(agent_id='agent'))
        self.assertIsNone(self.call(file='x.md'))
        self.assertIsNone(self.call(file='x\\Scratchpad\\a.py'))
        self.assertIsNone(self.call(tool='Bash'))

    def test_scratch_paths(self):
        for path in ('.tmp/code_auto_loop/a.py', '.scratchpad/scratch.py', 'x/.scratchpad/a.py', 'brain/id/scratch/b.py'):
            with self.subTest(path=path):
                self.assertIsNone(self.call(file=path))
        self.assertIsNotNone(self.call(file='brain/id/scratchpad2/b.py'))

    def test_bad_transcript(self):
        self.assertIsNone(g.decide({'tool_name': 'Edit', 'tool_input': {'file_path': 'x.py'}, 'transcript_path': str(self.root / 'missing')}))
        self.path.write_text('{壞\n', encoding='utf-8')
        self.assertIsNone(g.decide({'tool_name': 'Edit', 'tool_input': {'file_path': 'x.py'}, 'transcript_path': str(self.path)}))

    def test_tail_fallback_and_line_number(self):
        g.TAIL_BYTES = 30
        self.entries = [user(), quota(), {'type': 'other', 'data': 'x' * 100}]
        self.assertIsNotNone(self.call())
        self.assertEqual(self.logs()[0]['turn'], 1)

    def test_tail_with_uuid_and_agent_type(self):
        g.TAIL_BYTES = 400
        self.entries = [{'type': 'other', 'data': 'x' * 1000}, user(uuid='u9'), quota()]
        self.assertIsNotNone(self.call())
        self.assertEqual(self.logs()[0]['turn'], 'u9')
        self.assertIsNone(self.call(agent_type='Explore'))

    def test_latest_quota_sidechain_and_list_user(self):
        self.entries = [user([{'type': 'text', 'text': '開始'}], uuid='t'), quota(), quota('GPT 額度：不夠')]
        self.assertIsNone(self.call())
        self.entries[-1]['isSidechain'] = True
        self.assertIsNotNone(self.call())

    def test_process_utf8_and_bad_input(self):
        self.call()
        env = os.environ.copy()
        env['ENGRAM_GATE_LOG'] = str(g.GATE_DIR)
        env['ENGRAM_MOD_ERRORS'] = str(g.LOG_DIR)
        data = {'tool_name': 'Write', 'tool_input': {'file_path': '程式.py'}, 'transcript_path': str(self.path)}
        p = subprocess.run([sys.executable, 'dispatch_eval_gate.py'], input=json.dumps(data).encode(), capture_output=True, env=env)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)['hookSpecificOutput']['permissionDecision'], 'deny')
        p = subprocess.run([sys.executable, 'dispatch_eval_gate.py'], input=b'{', capture_output=True, env=env)
        self.assertEqual((p.returncode, p.stdout), (0, b''))
        self.assertTrue(list(g.LOG_DIR.glob('dispatch_eval_gate_*.txt')))


if __name__ == '__main__':
    unittest.main()
