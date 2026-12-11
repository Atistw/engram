"""Exercise real CC/AGY hooks with synthetic, workspace-local transcripts and state."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = ROOT
CC = ROOT / '_hooks'
AGY = ROOT / '.agents/hooks'
PI = ROOT / '.pi/extensions/modes/index.ts'
RULES = CC / 'modes_rules.json'
MOD = ROOT / '_mods/modes/hooks/register.tsx'
CASES = Path(__file__).with_name('governance_contract_cases.json')


def text(p):
    return p.read_text(encoding='utf-8')


def load(p):
    return json.loads(text(p))


def run(argv, env, data):
    result = subprocess.run(argv, input=json.dumps(data), capture_output=True, cwd=ROOT,
                            encoding='utf-8', env=env, timeout=15, check=True)
    if result.stderr:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


def node(source, path, env, data=None):
    return run(['node', '--input-type=module', '-e', source, str(path)], env, data)


VAULT_MOD = '''
import {readFileSync} from 'node:fs';
import ts from 'node:module';
const read = p => readFileSync(p, 'utf8');
// Strip types only: this mod has no runtime engine imports or JSX.
const code = ts.stripTypeScriptTypes(read(process.argv[1]), {mode:'strip'});
const {register} = await import('data:text/javascript,' + encodeURIComponent(code));
const hooks = new Map();
register((event, matcher, fn) => { hooks.set(matcher.tool, fn); return {catch() {}}; });
const cases = JSON.parse(read(0));
const decisions = [];
for (const {tool, args, cwd} of cases) {
  const result = await hooks.get(tool)({env:{get:async k=>process.env[k]||''}, session:{cwd:async()=>cwd}, fs:{read:async p=>read(p)}}, args, () => ({}));
  decisions.push(result.deny ? 'deny' : 'allow');
}
console.log(JSON.stringify(decisions));
'''


class GovernanceContract(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.vault = self.tmp / 'engram'
        self.vault.mkdir()
        self.env = os.environ | {k: str(self.tmp / suffix) for k, suffix in {
            'HOME': 'home', 'USERPROFILE': 'home', 'TMP': 'temp', 'TEMP': 'temp', 'TMPDIR': 'temp',
            'ENGRAM_MOD_ERRORS': 'errors', 'ENGRAM_GATE_LOG': 'gate', 'ENGRAM_HOOK_STATE_DIR': 'cc-state',
            'AGY_STATE_DIR': 'agy-state', 'READABILITY_HOME': 'readability',
        }.items()} | {'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUTF8': '1', 'NODE_NO_WARNINGS': '1'}
        (self.tmp / 'temp').mkdir()

    def hook(self, folder, script, payload):
        return run([sys.executable, '-X', 'utf8', str(folder / (script + '.py'))], self.env, payload)

    def transcript(self, rows, side):
        p = self.tmp / (side + '.jsonl')
        p.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')
        return str(p)

    def envelopes(self, ctool, cargs, atool, aargs, cc_rows=(), agy_rows=(), **extra):
        return ({'hook_event_name': 'PreToolUse', 'tool_name': ctool, 'tool_input': cargs,
                 'cwd': str(self.vault), 'session_id': extra.get('id', 'contract'),
                 'transcript_path': self.transcript(cc_rows, 'cc')},
                {'hookEventName': 'PreToolUse', 'toolCall': {'name': atool, 'args': aargs},
                 'cwd': str(self.vault), 'conversationId': extra.get('id', 'contract'),
                 'transcriptPath': self.transcript(agy_rows, 'agy')})

    def decisions(self, cc, agy, scripts):
        cc_out = json.loads(self.hook(CC, scripts[0], cc) or '{}')
        agy_out = json.loads(self.hook(AGY, scripts[1], agy) or '{}')
        def decision(out):
            d = out.get('hookSpecificOutput', {}).get('permissionDecision', out.get('decision', 'allow'))
            return 'deny' if d in ('block', 'continue') else d
        return decision(cc_out), decision(agy_out)

    def redline(self, c):
        op, value = c['op'], c['value']
        names = {'web': ('WebFetch', 'url', 'read_url_content', 'Url'),
                 'shell': ('Bash', 'command', 'run_command', 'CommandLine'),
                 'write': ('Write', 'file_path', 'write_file', 'Path')}
        if op == 'mcp':
            inputs = ('mcp__contract__test', value, 'call_mcp_tool', {'Arguments': value})
        else:
            cn, ck, an, ak = names[op]
            inputs = cn, {ck: value}, an, {ak: value}
        cc, agy = self.envelopes(*inputs)
        cc['cwd'] = agy['cwd'] = 'fixture/engram' if c.get('relative') else ''
        return self.decisions(cc, agy, ('redline_guard', 'vault_guards'))

    def vault_inputs(self, c):
        op = c['op']
        path = c.get('path', 'TASKS.md')
        path = path if c.get('relative') else str(self.vault / path)
        if op == 'shell':
            return 'Bash', {'command': c['value']}, 'run_command', {'CommandLine': c['value']}
        if op == 'write':
            return 'Write', {'file_path': path, 'content': '短'}, 'write_file', {'Path': path, 'Content': '短'}
        target, replacement = c['target'], '新' * 501
        return ('Edit', {'file_path': path, 'old_string': target, 'new_string': replacement},
                'edit_file', {'Path': path, 'Target': target, 'Replacement': replacement})

    def dispatch_model_gate(self, c):
        cm, am = c.get('models', [None, None])
        cr, ar = c.get('reasons', ['', ''])
        cc, agy = self.envelopes('Agent', {'model': cm, 'prompt': cr},
                                 'invoke_subagent', {'Model': am, 'Prompt': ar},
                                 [{'type': 'assistant', 'message': {'model': 'claude-opus'}}])
        agy['modelName'] = 'gemini-pro'
        if c.get('direct'):
            cc.update(tool_name='mcp__engram-delegate__claude_delegate', tool_input={'model': 'opus'})
            agy['toolCall'] = {'name': 'mcp_engram-delegate_delegate_claude_delegate', 'args': {'model': 'opus'}}
        return self.decisions(cc, agy, ('dispatch_model_gate', 'dispatch_model_gate_agy'))

    def rows(self, content):
        return ([{'type': 'user', 'uuid': 'turn', 'message': {'content': content}}],
                [{'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'content': content, 'step_index': 1}])

    def dispatch_eval_gate(self, c):
        cc_rows, agy_rows = self.rows('整理測試案例')
        quota = 'GPT 額度：' + c.get('quota', '夠')
        cc_rows.append({'type': 'attachment', 'attachment': {'type': 'hook_additional_context', 'content': [quota]}})
        agy_rows.append({'type': 'TOOL_RESULT', 'content': quota})
        if 'plan' in c:
            cc_rows.append({'type': 'assistant', 'message': {'content': [{'type': 'tool_use',
                'name': 'mcp__ccd_turn__update_plan', 'input': {'items': [{'content': c['plan']}]}}]}})
            agy_rows.append({'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'tool_calls': [
                {'name': 'update_steps', 'args': {'steps': [{'title': c['plan']}]}}]})
        if 'text' in c:
            cc_rows.append({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': c['text']}]}})
            agy_rows.append({'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': c['text']})
        cc, agy = self.envelopes('Edit', {'file_path': c['path']}, 'edit_file', {'Path': c['path']}, cc_rows, agy_rows)
        return self.decisions(cc, agy, ('dispatch_eval_gate', 'dispatch_eval_gate_agy'))

    def readability_gate(self, c):
        cc_rows, agy_rows = self.rows('要怎麼處理？')
        reply = c['opening'] * c.get('repeat', 1) + '\n\n' + '補充說明放在這段，不使用額外術語。' * 6
        blocks, tools = [], []
        if 'read' in c:
            reply += '\n\n依據：讀了' + c['read']
            blocks.append({'type': 'tool_use', 'name': 'Read', 'input': {'file_path': c['read']}})
            tools.append({'name': 'read_file', 'args': {'Path': c['read']}})
        blocks.append({'type': 'text', 'text': reply})
        cc_rows.append({'type': 'assistant', 'message': {'content': blocks}})
        agy_rows.append({'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'content': reply, 'tool_calls': tools})
        cc, agy = self.envelopes('', {}, '', {}, cc_rows, agy_rows)
        cc['hook_event_name'] = agy['hookEventName'] = 'Stop'
        return self.decisions(cc, agy, ('readability_gate', 'readability_gate_agy'))

    def plan_quote_gate(self, c):
        cc, agy = self.envelopes('mcp__ccd_turn__update_plan', {'items': [{'content': c['title']}]},
            'update_steps', {'steps': [{'title': c['title'], 'status': 'in_progress'}]},
            *self.rows('整理測試案例'), id=c['id'])
        decide = lambda: self.decisions(cc, agy, ('plan_quote_gate', 'plan_quote_gate_agy'))
        if isinstance(c['expected'], list):
            return tuple(map(list, zip(*(decide() for _ in c['expected']))))
        return decide()

    def tier_words(self, c):
        vectors = load(CC / 'tier_words_cases.json')
        tw_path = self.tmp / 'tier_words.json'
        tw_data = load(CC / 'tier_words.example.json')
        tw_data['person'] = '王經理|林副總|張協理|陳總'
        tw_path.write_text(json.dumps(tw_data, ensure_ascii=False), encoding='utf-8')
        old_tw = self.env.get('ENGRAM_TIER_WORDS')
        self.env['ENGRAM_TIER_WORDS'] = str(tw_path)
        try:
            for category in ('high', 'basic', 'none'):
                sample = [row for row in vectors if row['expect'] == category][:3]
                self.assertEqual(len(sample), 3)
                self.check_tier_sample(sample)
        finally:
            if old_tw is None:
                self.env.pop('ENGRAM_TIER_WORDS', None)
            else:
                self.env['ENGRAM_TIER_WORDS'] = old_tw
        return 'shared', 'shared'

    def check_tier_sample(self, sample):
        for row in sample:
            with self.subTest(prompt=row['text']):
                for high in (False, True):
                    cc_model, agy_model = ('claude-opus', 'gemini-carbon') if high else ('claude-sonnet', 'gemini-flash')
                    cc_rows = [{'type': 'assistant', 'message': {'model': cc_model}}]
                    cc = self.hook(CC, 'model_tier_nudge', {'prompt': row['text'], 'transcript_path': self.transcript(cc_rows, 'cc')})
                    agy = self.hook(AGY, 'tier_idle_guard', {'lastUserInput': row['text'], 'modelName': agy_model,
                                                         'transcriptPath': self.transcript([], 'agy')})
                    marker = '降檔提醒' if high else '檔位攔截'
                    expected = row['expect'] == ('basic' if high else 'high')
                    self.assertEqual((marker in cc, marker in agy), (expected, expected))

    def test_vectors(self):
        cases = load(CASES)
        self.assertGreaterEqual(len(cases), 32)
        self.assertEqual(len({c['id'] for c in cases}), len(cases))
        self.assertEqual({c['gate'] for c in cases}, {'redline', 'vault_guards', 'dispatch_model_gate',
                        'dispatch_eval_gate', 'readability_gate', 'plan_quote_gate', 'tier_words'})
        (self.vault / 'TASKS.md').write_text('上方\n<!-- 停讀邊界 -->\n下方\n', encoding='utf-8')
        (self.vault / 'CHANGELOG.md').write_text('原本的紀錄\n', encoding='utf-8')
        vg_conf = Path(self.env['HOME']) / '.claude' / 'vault-guards.json'
        vg_conf.parent.mkdir(parents=True, exist_ok=True)
        vg_conf.write_text(json.dumps({'vaults': [self.vault.name], 'taskLineMax': 500}), encoding='utf-8')
        vault_cases = [self.vault_inputs(c) for c in cases if c['gate'] == 'vault_guards']
        cc_vault = iter(json.loads(node(VAULT_MOD, PAYLOAD / '_mods/vault-guards/hooks/register.tsx', self.env,
                              [dict(tool=tool, args=args, cwd=str(self.vault)) for tool, args, _, _ in vault_cases])))
        for c in cases:
            with self.subTest(case=c['id']):
                if c['gate'] == 'vault_guards':
                    _, agy = self.envelopes(*self.vault_inputs(c))
                    actual = next(cc_vault), json.loads(self.hook(AGY, 'vault_guards', agy))['decision']
                else:
                    actual = getattr(self, c['gate'])(c)
                self.assertEqual(actual, tuple(c.get('expected_' + side, c.get('expected')) for side in ('cc', 'agy')))

    def test_redline_shared_ast(self):
        tree = ast.parse(text(AGY / 'redline_rules.py'))
        self.assertTrue(any(isinstance(n, ast.ImportFrom) and n.module == 'redline_guard' for n in ast.walk(tree)))
        self.assertFalse(any(isinstance(n, ast.Name) and n.id == 'DOMAINS' and isinstance(n.ctx, ast.Store)
                             for n in ast.walk(tree)))

    def test_mcp_matchers(self):
        matchers = [group.get('matcher', '') for config in load(AGY.parent / 'hooks.json').values()
                    for groups in config.values() if isinstance(groups, list) for group in groups]
        relevant = [m for m in matchers if 'call_mcp_tool' in m]
        self.assertTrue(relevant)
        for matcher in relevant:
            self.assertIn('mcp_.*', matcher)

    def test_shared_modes(self):
        rules = load(RULES)
        agy = AGY / 'style_modes.py'
        sources = [RULES, MOD, agy] + ([PI] if PI.is_file() else [])
        for source in sources:
            for stale in ('約 N%', '我猜你會選', '照最高%那個直接做'):
                self.assertNotIn(stale, text(source), str(source))
        cc = text(MOD)
        self.assertEqual(ast.literal_eval(cc.split('const ESCALATE =', 1)[1].splitlines()[1].strip()), rules['escalate'])
        self.assertEqual(cc.split('const HELP = /', 1)[1].splitlines()[0][:-1], rules['help_pattern'])
        for slot in ('talk', 'work'):
            table = cc.split('const ' + slot.upper() + ': Mode[] = [', 1)[1].split('\n]', 1)[0]
            modes = []
            for line in table.splitlines():
                key, sep, value = line.strip().partition(': ')
                if sep:
                    if key == 'id':
                        modes.append({})
                    modes[-1][key] = ast.literal_eval(value.rstrip(','))
            self.assertEqual(modes, [{k: v for k, v in m.items() if k != 'pi_suffix'} for m in rules[slot]])
        source = ('import style_modes as s, json; '
                  'print(json.dumps([s.TALK_MODES,s.WORK_MODES,s.ESCALATE,s.HELP_RE.pattern]))')
        agy_env = self.env | {'PYTHONPATH': str(AGY)}
        self.assertEqual(json.loads(run([sys.executable, '-c', source], agy_env, None)),
                         [rules['talk'], rules['work'], rules['escalate'], rules['help_pattern']])
        if PI.is_file():
            probes = [[slot, m['id'], m['names']] for slot in ('talk', 'work') for m in rules[slot]]
            actual = json.loads(node('''
              import {pathToFileURL} from 'node:url'; import {readFileSync} from 'node:fs';
              const {parseSwitch,rules} = await import(pathToFileURL(process.argv[1]));
              const modes = JSON.parse(readFileSync(0,'utf8')).map(([slot,id,names]) =>
                [names.map(n => parseSwitch(slot + ': ' + n)), rules({[slot]:id}, '')]);
              console.log(JSON.stringify([modes, rules({}, '看不懂'), rules({}, '沒有問題')]));
            ''', PI, self.env, probes))
            expected = [[ [{'slot': slot, 'id': m['id']} for _ in m['names']], m['rule'] + m.get('pi_suffix', '')]
                        for slot in ('talk', 'work') for m in rules[slot]]
            self.assertEqual(actual, [expected, rules['escalate'], ''])

    def test_skill_drift(self):
        export = ROOT / '_skills'
        self.assertTrue(sorted(export.glob('*/SKILL.md')), export)
        agy_skills = AGY.parent / 'skills'
        if agy_skills.is_dir():
            for dep in sorted(agy_skills.glob('*/SKILL.md')):
                canon = export / dep.parent.name / dep.name
                if canon.is_file():
                    with self.subTest(deployed=str(dep.relative_to(ROOT))):
                        lines = iter(text(dep).splitlines())
                        for number, line in enumerate(text(canon).splitlines(), 1):
                            self.assertTrue(any(existing == line for existing in lines), f'正本第 {number} 行缺失或改動：{line}')


if __name__ == '__main__':
    unittest.main()
