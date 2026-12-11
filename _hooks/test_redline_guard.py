import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import os
import unittest
os.environ['ENGRAM_VAULT'] = 'engram'
from unittest.mock import patch

import redline_guard as guard


class RedlineTests(unittest.TestCase):
    def decision(self, name, data, cwd=''):
        return guard.evaluate({'tool_name': name, 'tool_input': data, 'cwd': cwd})[0]

    def test_domains(self):
        for name, value in [('Bash', 'curl https://api.deepseek.com/v1'), ('PowerShell', 'iwr https://moonshot.ai'), ('WebFetch', 'https://a.dashscope.aliyuncs.com'), ('mcp__x', 'https://z.ai'), ('Bash', 'curl https://dashscope.us.aliyuncs.com')]:
            with self.subTest(value=value):
                data = {'command': value} if name in ('Bash', 'PowerShell') else {'url': value} if name == 'WebFetch' else {'nested': [value]}
                self.assertEqual(self.decision(name, data), 'deny')
        for value in ['deepseek9b-text', 'qwen3:8b', 'deepseek_notes.md', 'ollama run deepseek-r1', 'https://deepseek.com.evil.test']:
            with self.subTest(value=value):
                self.assertIsNone(self.decision('Bash', {'command': value}))

    def test_memory(self):
        for name, data in [('Write', {'file_path': '~/.claude/projects/a/memory/a.md'}), ('Edit', {'file_path': r'C:\Users\Bob\.claude\projects\a\memory\x'}), ('Bash', {'command': 'echo x >> /c/Users/Bob/.claude/projects/a/memory/x'}), ('PowerShell', {'command': 'Set-Content ~/.claude/projects/a/memory/x hi'}), ('Bash', {'command': 'cp source ~/.claude/projects/a/memory/x'})]:
            with self.subTest(data=data):
                self.assertEqual(self.decision(name, data), 'deny')
        for name, data in [('Bash', {'command': 'cat ~/.claude/projects/a/memory/x'}), ('Bash', {'command': 'cp ~/.claude/projects/a/memory/x ./copy'}), ('Write', {'file_path': 'vault/99-memory/x.md'}), ('Edit', {'file_path': '~/.claude/projects/a/other/x'})]:
            with self.subTest(data=data):
                self.assertIsNone(self.decision(name, data))

    def test_governance(self):
        for path in ['engram/CLAUDE.md', 'engram/08-決策憲法/x.md', 'engram/08-決策憲法/sub/x', 'engram/10-操作手冊/已知陷阱.md']:
            with self.subTest(path=path):
                self.assertEqual(self.decision('Edit', {'file_path': path}), 'ask')
        for path in ['engram/other.md', 'engram/sub/CLAUDE.md', 'other/08-決策憲法/x', 'engram/10-操作手冊/other.md']:
            with self.subTest(path=path):
                self.assertIsNone(self.decision('Write', {'file_path': path}))

    def test_cli_fail_open(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, ENGRAM_MOD_ERRORS=d)
            for raw, error in [(' \n', None), ('invalid private prompt', 'JSONDecodeError'), ('[]', 'AttributeError')]:
                p = subprocess.run([sys.executable, guard.__file__], input=raw, text=True, capture_output=True, env=env)
                self.assertEqual((p.returncode, p.stdout), (0, ''))
                logs = list(Path(d).glob('redline_guard_*.txt'))
                if error is None:
                    self.assertEqual(logs, [])
                else:
                    line = logs[0].read_text(encoding='utf-8').splitlines()[-1]
                    self.assertIn(f'\t例外，放行\t{error}: ', line)
                    self.assertNotIn('private prompt', line)

    def test_evaluate_exception_message_not_logged(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'ENGRAM_MOD_ERRORS': d}), \
             patch('sys.stdin', __import__('io').StringIO('{}')), \
             patch.object(guard, 'evaluate', side_effect=ValueError('private prompt')):
            guard.main()
            log = next(Path(d).glob('redline_guard_*.txt')).read_text(encoding='utf-8')
            self.assertIn('ValueError', log)
            self.assertNotIn('private prompt', log)

    def test_cli_decision(self):
        p = subprocess.run([sys.executable, guard.__file__], input=json.dumps({'tool_name':'WebFetch','tool_input':{'url':'https://api.deepseek.com'}}), text=True, capture_output=True)
        self.assertEqual(json.loads(p.stdout)['hookSpecificOutput']['permissionDecision'], 'deny')

if __name__ == '__main__':
    unittest.main()
