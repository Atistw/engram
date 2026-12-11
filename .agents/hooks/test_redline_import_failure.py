import os
import builtins
import importlib.util
import unittest
from unittest import mock


class ImportFailureTest(unittest.TestCase):
    def test_missing_rules_logs_and_preserves_vault_guards(self):
        real_import = builtins.__import__
        def missing(name, *args, **kwargs):
            if name == 'redline_rules':
                raise ImportError('simulated missing rules')
            return real_import(name, *args, **kwargs)
        spec = importlib.util.spec_from_file_location('isolated_vault_guards', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vault_guards.py'))
        module = importlib.util.module_from_spec(spec)
        with mock.patch('builtins.__import__', side_effect=missing), mock.patch('agy_common.log_hook_error') as log:
            spec.loader.exec_module(module)
        log.assert_called_once()
        self.assertIn('simulated missing rules', str(log.call_args))
        with mock.patch.object(module, '_read_existing', return_value='original contents'):
            for name in ('CHANGELOG', 'TASKS'):
                result = module.evaluate({'toolCall': {'name': 'write_file', 'args': {'Path': 'engram/' + name + '.md', 'Content': 'x'}}})
                self.assertEqual(result['decision'], 'deny')
        result = module.evaluate({'toolCall': {'name': 'run_command', 'args': {'CommandLine': 'echo x > engram/TASKS.md'}}})
        self.assertEqual(result['decision'], 'deny')

if __name__ == '__main__':
    unittest.main()
