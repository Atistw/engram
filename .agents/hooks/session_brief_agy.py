"""SessionStart hook: inject <使用者> working preferences and active handoffs."""

from __future__ import annotations

import subprocess
import sys
from typing import Any

from agy_common import (
    VAULT_ROOT,
    inject_system_message,
    log_hook_error,
    read_payload,
    write_output,
)


def _strip_frontmatter(text: str) -> str:
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return "\n".join(lines[i + 1:]).lstrip("\n")
    return text


def build_brief() -> str:
    pref_path = VAULT_ROOT / "99-memory" / "user_工作訴求.md"
    parts: list[str] = []
    if pref_path.is_file():
        body = _strip_frontmatter(pref_path.read_text(encoding="utf-8"))
        parts.append("【開場載入：<使用者> 的工作訴求，來源 99-memory/user_工作訴求.md】\n" + body.strip())
    else:
        parts.append(f"【session_brief】找不到工作訴求檔：{pref_path}")

    handoff_script = VAULT_ROOT / "scripts" / "handoff_list.py"
    try:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(handoff_script)],
            cwd=str(VAULT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
        out = proc.stdout.strip()
        if proc.returncode != 0:
            parts.append(f"【session_brief】交接清單腳本回傳非零 ({proc.returncode})：{handoff_script}")
        elif out:
            parts.append(out)
    except Exception as exc:
        parts.append(f"【session_brief】交接清單腳本沒跑起來：{handoff_script} ({type(exc).__name__})")

    ide_brief_script = VAULT_ROOT / "scripts" / "ide_update_brief.py"
    if ide_brief_script.is_file():
        try:
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", str(ide_brief_script), "--client", "antigravity"],
                cwd=str(VAULT_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
            )
            out = proc.stdout.strip()
            if proc.returncode != 0:
                parts.append(f"【session_brief】IDE 更新偵測腳本回傳非零 ({proc.returncode})：{ide_brief_script}")
            elif out:
                parts.append(out)
        except Exception as exc:
            parts.append(f"【session_brief】IDE 更新偵測腳本沒跑起來：{ide_brief_script} ({type(exc).__name__})")

    return "\n\n".join(parts)


def handle(_payload: dict[str, Any]) -> dict[str, Any]:
    return inject_system_message(build_brief())


def main() -> None:
    try:
        payload = read_payload()
        write_output(handle(payload))
    except Exception as exc:
        log_hook_error("session_brief", exc)
        write_output({})


if __name__ == "__main__":
    main()
