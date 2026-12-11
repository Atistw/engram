"""Antigravity red lines layered on the shared Claude Code rules."""
import re
import sys

from agy_common import PAYLOAD_HOOKS

if str(PAYLOAD_HOOKS) not in sys.path:
    sys.path.insert(0, str(PAYLOAD_HOOKS))

from redline_guard import (
    DOMAIN_REASON, MEMORY_REASON, GOV_REASON, DOMAINS, strings, blocked_host,
    cloud, shell_cloud, normalized, governance, copy_targets, destinations,
    shell_governance, memory as _cc_memory,
)


AGY_MEMORY = re.compile(r'(?:^|/)(?:~|users/[^/]+|home/[^/]+)/\.gemini/(?:gemini\.md|agents\.md|(?:antigravity/)?memor(?:y|ies)(?:/|$))', re.I)
_MCP_HOST_KEYS = {"domain", "domains", "web_allow", "url", "endpoint", "base_url", "host"}


def memory(path, cwd=''):
    return _cc_memory(path, cwd) or bool(AGY_MEMORY.search(normalized(path, cwd)))


def shell_memory(command, cwd=''):
    return any(memory(path, cwd) for path in destinations(command))


def _bare_hosts(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in _MCP_HOST_KEYS:
                candidates = item if isinstance(item, (list, tuple)) else (item,)
                if any(isinstance(v, str) and blocked_host(v.strip()) for v in candidates):
                    return True
            if _bare_hosts(item):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_bare_hosts(item) for item in value)
    return False


def mcp_cloud(value):
    return cloud(value) or _bare_hosts(value)
