import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from hook_health import configured_agy_hooks, env_drift  # noqa: E402


class Reports(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def cli(self, script, *args):
        return subprocess.run([sys.executable, '-X', 'utf8', str(HERE / script), *map(str, args)],
                              capture_output=True, text=True, encoding='utf-8', check=False)

    def test_health(self):
        agy = self.root / 'agy'
        agy.mkdir()
        hooks = self.root / 'hooks.json'
        hooks.write_text(json.dumps({
            'group': {'Stop': [{'hooks': [{'command': 'python hooks/tester.py'}]}]},
            'off': {'enabled': False, 'Stop': [{'hooks': [{'command': 'bash off.sh'}]}]},
        }), encoding='utf-8')
        self.assertEqual(configured_agy_hooks(hooks), [('group', 'Stop', 'tester.py')])
        args = ('--since', '2026-11-26', '--until', '2026-11-26', '--root', self.root / 'projects',
                '--mod-errors', self.root / 'mods', '--settings', self.root / 'settings.json',
                '--agy-errors', agy, '--agy-hooks', hooks)
        self.assertEqual(self.cli('hook_health.py', '--skip-env', *args).returncode, 3)
        for name, line in {'tab': '\t例外，放行\tValueError: tab message',
                           'space': ' ValueError: space message',
                           'counter': ' ValueError: counted'}.items():
            (agy / f'{name}_2026-11-26.txt').write_text(
                ('3\n' if name == 'counter' else '') + '2026-11-26T12:00:00+08:00' + line + '\n\n',
                encoding='utf-8')
        r = self.cli('hook_health.py', '--skip-env', *args)
        self.assertEqual(r.returncode, 1, r.stderr)
        for text in ('Antigravity 已掛載 hook', 'tester.py', 'Antigravity hook 錯誤檔：報錯 5 筆',
                     '最近：例外，放行｜ValueError: tab message', '最近：ValueError: space message',
                     '最近：ValueError: counted'):
            self.assertIn(text, r.stdout)
        self.assertNotIn('off.sh', r.stdout)

    def test_gate_report(self):
        cc, agy = self.root / 'cc', self.root / 'agy'
        for folder, events in ((cc, ['eval', 'eval-deny', 'eval-deny']), (agy, ['eval', 'eval', 'eval-deny', 'fire'])):
            folder.mkdir()
            (folder / 'code-gate_2026-11-26.jsonl').write_text(''.join(
                json.dumps({'t': '2026-11-26T12:00:00+08:00', 'ev': e, 'text': folder.name}) + '\n' for e in events
            ), encoding='utf-8')
        args = ('--until', '2026-11-26', '--dir', cc)
        r = self.cli('code_gate_report.py', *args, '--agy-dir', agy)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('攔 1 次', r.stdout)
        self.assertIn('擋 3 次、寫了評估的輪數 3', r.stdout)
        self.assertIn('CC 擋 2／評估 1；AGY 擋 1／評估 2', r.stdout)
        r = self.cli('code_gate_report.py', *args, '--agy-dir', '')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('CC 擋 2／評估 1；AGY 擋 0／評估 0', r.stdout)
        r = self.cli('code_gate_report.py', '--dir', self.root / 'missing', '--agy-dir', '')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('無紀錄', r.stdout)


class EnvDrift(unittest.TestCase):
    def test_lists_verify_failures(self):
        fake = [sys.executable, '-c', 'print("[通過] a 與 payload 一致"); print("[失敗] hooks/redline_guard.py 與 payload 一致")']
        self.assertEqual(env_drift(fake), ['[失敗] hooks/redline_guard.py 與 payload 一致'])

    def test_clean_and_broken_verify(self):
        self.assertEqual(env_drift([sys.executable, '-c', 'print("[通過] x")']), [])
        self.assertTrue(env_drift(['no-such-binary-xyz'])[0].startswith('[失敗] 跑不起 verify'))

