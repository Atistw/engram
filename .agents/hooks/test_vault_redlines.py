import os
import unittest
os.environ['ENGRAM_VAULT'] = 'engram'
import vault_guards

class VaultRedlines(unittest.TestCase):
    def decide(self, name, args, cwd=''):
        return vault_guards.evaluate({'cwd': cwd, 'toolCall': {'name': name, 'args': args}})['decision']

    def test_cloud(self):
        for cmd in ['curl https://api.deepseek.com', 'curl https://moonshot.ai', 'curl https://z.ai', 'curl https://x.minimaxi.com']:
            self.assertEqual(self.decide('run_command', {'CommandLine': cmd}), 'deny')
        for cmd in ['ollama run deepseek-r1', 'deepseek9b-text', 'qwen3:8b', 'deepseek_notes.md']:
            self.assertEqual(self.decide('run_command', {'CommandLine': cmd}), 'allow')

    def test_web_and_mcp(self):
        deny = [('read_url_content', {'Url': 'https://api.deepseek.com/v1'}),
                ('read_url_content', {'Url': 'https://dashscope-intl.aliyuncs.com/x'}),
                ('call_mcp_tool', {'ServerName': 's', 'ToolName': 't', 'Arguments': {'endpoint': 'https://api.moonshot.cn/v1'}}),
                ('mcp_fetch', {'url': 'https://open.bigmodel.cn/api'})]
        for name, args in deny:
            self.assertEqual(self.decide(name, args), 'deny', name)
        allow = [('read_url_content', {'Url': 'https://example.com/?q=deepseek.com'}),
                 ('read_url_content', {'Url': 'https://docs.anthropic.com'}),
                 ('call_mcp_tool', {'ServerName': 's', 'ToolName': 'gpt_delegate', 'Arguments': {'task': '查 deepseek.com 的定價'}}),
                 ('call_mcp_tool', {'ServerName': 's', 'ToolName': 't', 'Arguments': {}})]
        for name, args in allow:
            self.assertEqual(self.decide(name, args), 'allow', name)

    def test_memory(self):
        for name, args in [('write_file', {'Path': '~/.claude/projects/a/memory/x'}), ('edit_file', {'Path': r'C:\Users\A\.claude\projects\a\memory\x'}), ('run_command', {'CommandLine': 'echo x >> ~/.claude/projects/a/memory/x'}), ('run_command', {'CommandLine': 'cp x ~/.claude/projects/a/memory/x'})]:
            self.assertEqual(self.decide(name, args), 'deny')
        for name, args in [('run_command', {'CommandLine': 'cat ~/.claude/projects/a/memory/x'}), ('run_command', {'CommandLine': 'cp ~/.claude/projects/a/memory/x ./copy'}), ('write_file', {'Path': 'vault/99-memory/x.md'}), ('edit_file', {'Path': 'vault/other.md'})]:
            self.assertEqual(self.decide(name, args), 'allow')

    def test_shared_rules_and_agy_memory(self):
        import redline_guard
        import redline_rules
        for name in ('DOMAINS', 'cloud', 'shell_cloud', 'shell_governance', 'destinations'):
            self.assertIs(getattr(redline_rules, name), getattr(redline_guard, name))
        for path in ('~/.gemini/GEMINI.md', '/home/test/.gemini/AGENTS.md',
                     r'C:\Users\A\.gemini\antigravity\memories\x', '~/.gemini/memory/x'):
            self.assertEqual(self.decide('write_file', {'Path': path}), 'deny', path)
            self.assertEqual(self.decide('run_command', {'CommandLine': f'echo x >> "{path}"'}), 'deny', path)
        self.assertEqual(self.decide('edit_file', {'Path': 'GEMINI.md'}, '/home/test/.gemini'), 'deny')
        state = '~/.gemini/engram-state/memory/x'
        self.assertEqual(self.decide('write_file', {'Path': state}), 'allow')
        self.assertEqual(self.decide('run_command', {'CommandLine': f'echo x >> {state}'}), 'allow')

    def test_mcp_bare_hosts_only_in_endpoint_fields(self):
        for key in ('domain', 'DOMAINS', 'web_allow', 'url', 'endpoint', 'base_url', 'host'):
            self.assertEqual(self.decide('mcp_fetch', {key: 'api.deepseek.com'}), 'deny', key)
        self.assertEqual(self.decide('call_mcp_tool', {'Arguments': {'config': [{'Domains': ['example.org', 'z.ai']}]}}), 'deny')
        self.assertEqual(self.decide('mcp_fetch', {'task': '查 deepseek.com 的定價', 'host': 'deepseek.com.example.org'}), 'allow')

    def test_governance(self):
        for path in ['engram/CLAUDE.md', 'engram/08-決策憲法/a', 'engram/08-決策憲法/a/b', 'engram/10-操作手冊/已知陷阱.md']:
            self.assertEqual(self.decide('write_file', {'Path': path}), 'ask')
        self.assertEqual(self.decide('run_command', {'CommandLine': 'echo x > engram/CLAUDE.md'}), 'ask')
        for path in ['engram/a.md', 'engram/sub/CLAUDE.md', 'other/CLAUDE.md', 'engram/10-操作手冊/a.md']:
            self.assertEqual(self.decide('edit_file', {'Path': path}), 'allow')

if __name__ == '__main__':
    unittest.main()
