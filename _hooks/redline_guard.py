"""Fail-open PreToolUse red lines shared with the Antigravity adapter."""
from datetime import datetime
import json
import os
from pathlib import Path
import posixpath
import re
import sys

DOMAIN_REASON = '紅線：未信任雲端 API 不送庫內資料（CLAUDE.md 外送外部模型）。本機開源模型不受限。'
MEMORY_REASON = '記憶只寫知識庫的 99-memory/＋MEMORY.md 索引，不寫全域記憶（CLAUDE.md 寫回）。'
GOV_REASON = '改治理檔需<使用者>核可（CLAUDE.md 開頭）'
# 預設禁止直連的雲端 API 範例清單；可透過環境變數 ENGRAM_BLOCKED_DOMAINS（逗號分隔）覆寫
DEFAULT_DOMAINS = (
    'deepseek.com', 'dashscope.aliyuncs.com', 'dashscope-intl.aliyuncs.com',
    'moonshot.cn', 'moonshot.ai', 'bigmodel.cn', 'z.ai', 'minimax.chat',
    'minimaxi.com', 'minimax.io', 'xiaomimimo.com', 'volces.com',
    'siliconflow.cn', 'qianfan.baidubce.com', 'hunyuan.cloud.tencent.com'
)
DOMAINS = DEFAULT_DOMAINS
HOST = re.compile(r'(?<![a-z0-9_.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*(?![a-z0-9_.-])', re.I)
MEMORY = re.compile(r'(?:^|/)(?:~|users/[^/]+|home/[^/]+)/\.claude/projects/[^/]+/memory(?:/|$)', re.I)


def get_domains():
    custom = os.environ.get('ENGRAM_BLOCKED_DOMAINS', '').strip()
    if custom:
        return tuple(d.strip().lower() for d in custom.split(',') if d.strip())
    return DEFAULT_DOMAINS


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


URL = re.compile(r'[a-z][a-z0-9+.-]*://[^\s\"\'<>]+', re.I)
CLIENT = re.compile(r'\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|http|https|httpie)(?:\.exe)?\b', re.I)
PYTHON = re.compile(r'\bpython(?:\d+(?:\.\d+)?)?(?:\.exe)?\b', re.I)
PY_CLIENT = re.compile(r'\b(?:requests|httpx|urllib|openai)\b|\bbase_url\b', re.I)
URL_CLIENT = re.compile(r'\b(?:curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|http|https|httpie|python\d*(?:\.\d+)?|py|node|deno|bun|npx|Start-Process|openai|requests|httpx|urllib)(?:\.exe)?\b|\bfetch\s*\(', re.I)


def blocked_host(host):
    host = host.lower().rstrip('.')
    domains = get_domains()
    return (any(host == d or host.endswith('.' + d) for d in domains)
            or (host.endswith('.aliyuncs.com') and
                any(part.startswith('dashscope') for part in host.split('.')[:-2])))


def cloud(value):
    from urllib.parse import urlsplit
    for text in strings(value):
        for match in URL.finditer(text):
            try:
                if blocked_host(urlsplit(match.group()).hostname or ''):
                    return True
            except ValueError:
                continue
    return False


def shell_cloud(command):
    if URL_CLIENT.search(URL.sub('', command)) and cloud(command):
        return True
    for segment in re.split(r'[;|&\n]', URL.sub('', command)):
        segment = segment.lstrip()
        client = CLIENT.match(segment)
        python = PYTHON.match(segment)
        start = client.end() if client else (python.end() if python and PY_CLIENT.search(segment[python.end():]) else None)
        if start is not None and any(blocked_host(m.group()) for m in HOST.finditer(segment, start)):
            return True
    return False


def normalized(path, cwd=''):
    path = path.strip().strip('"\'').replace('\\', '/')
    cwd = cwd.replace('\\', '/')
    if cwd and not (path.startswith(('/', '~')) or re.match(r'^[A-Za-z]:/', path)):
        path = cwd.rstrip('/') + '/' + path
    return posixpath.normpath(path)


def memory(path, cwd=''):
    return bool(MEMORY.search(normalized(path, cwd)))


def governance(path, cwd=''):
    p = normalized(path, cwd).lower()
    vault = os.environ.get('ENGRAM_VAULT', '').strip().replace('\\', '/').rstrip('/').lower()
    if vault:
        if not (p == vault or p.startswith(vault + '/')):
            return False
        rest = p[len(vault) + 1:]
        return (rest in ('claude.md', 'agents.md', '10-操作手冊/已知陷阱.md')
                or rest.startswith('08-決策憲法/')
                or rest.startswith('08-決策原則/'))
    # 未指定 ENGRAM_VAULT 時，依檔案名稱與結構路徑通用判定
    base = posixpath.basename(p)
    return (base in ('claude.md', 'agents.md')
            or p.endswith('/10-操作手冊/已知陷阱.md')
            or p == '10-操作手冊/已知陷阱.md'
            or '/08-決策憲法/' in p
            or '/08-決策原則/' in p)


TOKEN = r'''(?:"[^"]*"|'[^']*'|[^\s;|&<>]+)'''
REDIRECT = re.compile(r'(?<![<>])(?:>>|>)(?!>)\s*(' + TOKEN + r')')
PS_WRITE = re.compile(r'\b(?:Set-Content|Out-File|Add-Content|tee|Tee-Object)\s+(?:(?:-Path|-FilePath)\s+|-(?!Path\b|FilePath\b)[^\s]+\s+)*(' + TOKEN + r')', re.I)
COPY = re.compile(r'\b(?:cp|mv|copy|move|Copy-Item|Move-Item)\s+([^;|&\n]+)', re.I)


def copy_targets(command):
    for match in COPY.finditer(command):
        tokens = re.findall(TOKEN, match.group(1))
        dest = None
        sources = []
        i = 0
        while i < len(tokens):
            token = tokens[i]
            if token.lower() == '-destination' and i + 1 < len(tokens):
                dest = tokens[i + 1]
                i += 2
                continue
            if not token.startswith('-'):
                sources.extend(token.split(','))
            i += 1
        if dest is None and len(sources) >= 2:
            dest = sources.pop()
        if dest is not None:
            yield dest, sources


def destinations(command):
    for regex in (REDIRECT, PS_WRITE):
        for match in regex.finditer(command):
            yield match.group(1)
    for dest, _ in copy_targets(command):
        yield dest


def shell_memory(command, cwd=''):
    return any(memory(path, cwd) for path in destinations(command))


def shell_governance(command, cwd=''):
    if any(governance(path, cwd) for path in destinations(command)):
        return True
    for dest, sources in copy_targets(command):
        directory = normalized(dest, cwd).lower()
        if (directory.endswith('/08-決策憲法') or directory.endswith('/08-決策原則')) and governance(directory + '/x', cwd):
            return True
        if directory.endswith('/10-操作手冊'):
            for source in sources:
                name = posixpath.basename(normalized(source))
                if governance(directory + '/' + name, cwd):
                    return True
    return False


def evaluate(payload):
    name = payload.get('tool_name', '')
    data = payload.get('tool_input') or {}
    cwd = payload.get('cwd') or ''
    if ((name in ('Bash', 'PowerShell') and shell_cloud(data.get('command') or ''))
            or (name == 'WebFetch' and cloud(data.get('url') or ''))
            or (name.startswith('mcp__') and cloud(data))):
        return 'deny', DOMAIN_REASON
    if name in ('Write', 'Edit', 'MultiEdit'):
        path = data.get('file_path') or ''
        if memory(path, cwd):
            return 'deny', MEMORY_REASON
        if governance(path, cwd):
            return 'ask', GOV_REASON
    if name in ('Bash', 'PowerShell'):
        command = data.get('command') or ''
        if shell_memory(command, cwd):
            return 'deny', MEMORY_REASON
        if shell_governance(command, cwd):
            return 'ask', GOV_REASON
    return None, ''


def _log_error(exc, msg):
    try:
        now = datetime.now().astimezone()
        path = Path(os.environ.get('ENGRAM_MOD_ERRORS') or Path.home() / '.claude' / 'mod-errors')
        path.mkdir(parents=True, exist_ok=True)
        with (path / f'redline_guard_{now:%Y-%m-%d}.txt').open('a', encoding='utf-8') as f:
            f.write(f'{now.isoformat(timespec="seconds")}\t例外，放行\t{type(exc).__name__}: {msg}\n')
    except Exception:
        pass


def main():
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            return
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            _log_error(e, e.msg)
            return
        decision, reason = evaluate(data)
        if decision:
            print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse',
                  'permissionDecision': decision, 'permissionDecisionReason': reason}}, ensure_ascii=True))
    except Exception as e:
        _log_error(e, '處理 hook 輸入失敗（省略原始例外訊息）')


if __name__ == '__main__':
    main()
