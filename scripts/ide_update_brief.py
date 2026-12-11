"""開發環境版本指紋偵測與舊改新對照卡注入腳本（Antigravity＋Claude Code Desktop 共用）。

2026-11-26 <使用者> 拍板：克服 IDE／App 更新後模型沿用舊工作模式，同時涵蓋 Antigravity 與 CC Desktop。
設計原則：
  1. 單一真相源：本腳本放在 vault 的 scripts/，由 Antigravity (.agents/hooks/session_brief_agy.py)
     與 Claude Code / CC Desktop (_hooks/session_brief.sh) 共同呼叫。
  2. 平常零算力：只讀本機版本指紋（不連網），指紋沒變且對照卡已過期／封存時輸出為空（0 token）。
  3. 失敗看得見：任何例外不靜默吞掉，印出一行錯誤提示但不阻斷開場。

用法：
  python -X utf8 scripts/ide_update_brief.py --client antigravity
  python -X utf8 scripts/ide_update_brief.py --client claude-desktop
  python -X utf8 scripts/ide_update_brief.py --client antigravity --status
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

DEFAULT_VAULT = Path(__file__).resolve().parents[2]
DELTA_REL_PATH = Path("99-memory") / "ide_capabilities_delta.md"
_TAIPEI_TZ = datetime.timezone(datetime.timedelta(hours=8))

CHANGELOG_HINTS = {
    "antigravity": "https://antigravity.google/docs/changelog.md（或本機 antigravity_guide 技能）",
    "claude-desktop": "Anthropic Claude Desktop / Claude Code 官方 Release Notes",
}


def default_state_file() -> Path:
    override = os.environ.get("IDE_BRIEF_STATE_DIR", "").strip()
    if override:
        return Path(override) / "ide_fingerprints.json"
    agy_override = os.environ.get("AGY_STATE_DIR", "").strip()
    if agy_override:
        return Path(agy_override) / "ide_fingerprints.json"
    return Path.home() / ".gemini" / "engram-state" / "ide_fingerprints.json"


def _now_iso() -> str:
    return datetime.datetime.now(_TAIPEI_TZ).isoformat(timespec="seconds")


def _today() -> datetime.date:
    return datetime.datetime.now(_TAIPEI_TZ).date()


def _probe_antigravity(home: Path | None = None) -> dict[str, Any]:
    """Read Antigravity builtin .checksum and .manifest skill timestamps."""
    base_home = home or Path.home()
    builtin_dir = base_home / ".gemini" / "antigravity" / "builtin"
    checksum_path = builtin_dir / ".checksum"
    manifest_path = builtin_dir / ".manifest"

    checksum = ""
    if checksum_path.is_file():
        try:
            checksum = checksum_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            checksum = ""

    skills: dict[str, int] = {}
    if manifest_path.is_file():
        try:
            for line in manifest_path.read_text(encoding="utf-8", errors="replace").splitlines():
                rel = line.strip()
                if rel.startswith("skills/") and rel.endswith("/SKILL.md"):
                    skill_name = rel.split("/")[1]
                    full = builtin_dir / rel
                    mtime = int(full.stat().st_mtime) if full.is_file() else 0
                    skills[skill_name] = mtime
        except OSError:
            pass

    if not checksum and not skills:
        return {"fingerprint": "", "skills": {}, "source": str(builtin_dir), "readable": False}

    fp = checksum or f"skills:{len(skills)}:{max(skills.values(), default=0)}"
    return {"fingerprint": fp, "skills": skills, "source": str(checksum_path), "readable": True}


def _probe_windows_msix_claude() -> str:
    """Read Claude Desktop MSIX package full name from HKCU registry (Windows only, <5ms)."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg  # type: ignore
    except ImportError:
        return ""

    key_path = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            count = winreg.QueryInfoKey(key)[0]
            matches: list[str] = []
            for i in range(count):
                name = winreg.EnumKey(key, i)
                low = name.lower()
                if low.startswith("claude_") or low.startswith("anthropicpbc.claude_"):
                    matches.append(name)
            if matches:
                matches.sort(reverse=True)
                return matches[0]
    except OSError:
        return ""
    return ""


def _parse_version_tuple(name: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", name)
    return tuple(int(n) for n in nums) if nums else (0,)


def _probe_claude_desktop(
    home: Path | None = None,
    local_appdata: Path | None = None,
    appdata: Path | None = None,
) -> dict[str, Any]:
    """Detect Claude Desktop (classic Squirrel / MSIX) and Claude Code CLI versions locally."""
    base_home = home if home is not None else Path.home()
    local_dir = (
        local_appdata
        if local_appdata is not None
        else (
            Path(os.environ["LOCALAPPDATA"])
            if os.environ.get("LOCALAPPDATA")
            else base_home / "AppData" / "Local"
        )
    )
    roam_dir = (
        appdata
        if appdata is not None
        else (
            Path(os.environ["APPDATA"])
            if os.environ.get("APPDATA")
            else base_home / "AppData" / "Roaming"
        )
    )

    parts: list[str] = []
    sources: list[str] = []

    # 1. Classic Squirrel installer: %LOCALAPPDATA%\AnthropicClaude\app-x.y.z
    classic_root = local_dir / "AnthropicClaude"
    if classic_root.is_dir():
        try:
            app_dirs = [p.name for p in classic_root.iterdir() if p.is_dir() and p.name.startswith("app-")]
            if app_dirs:
                latest = max(app_dirs, key=_parse_version_tuple)
                parts.append(f"desktop-classic:{latest}")
                sources.append(str(classic_root / latest))
        except OSError:
            pass

    # 2. MSIX package via HKCU registry
    msix_pkg = _probe_windows_msix_claude()
    if msix_pkg:
        m = re.search(r"_(\d+\.\d+\.\d+\.\d+)_", msix_pkg)
        ver = m.group(1) if m else msix_pkg
        parts.append(f"desktop-msix:{ver}")
        sources.append(f"HKCU:{msix_pkg}")

    # 3. Claude Desktop bundled Claude Code CLI: <root>\claude-code\<ver>\<hash>\claude.exe
    #    old: %LOCALAPPDATA%\Claude-Data\<profile>\ ; since 2026-12: %APPDATA%\Claude\
    try:
        exe_cands = [
            p
            for p in [
                *(local_dir / "Claude-Data").glob("*/claude-code/*/*/claude.exe"),
                *(roam_dir / "Claude").glob("claude-code/*/*/claude.exe"),
            ]
            if p.is_file()
        ]
        if exe_cands:
            best_exe = max(
                exe_cands,
                key=lambda p: (_parse_version_tuple(p.parent.parent.name), str(p)),
            )
            ver = best_exe.parent.parent.name
            parts.append(f"cli:{ver}")
            sources.append(str(best_exe))
    except OSError:
        pass

    # 4. Fallback: Claude Code CLI package.json (npm global or ~/.claude/local)
    if not any(p.startswith("cli:") for p in parts):
        cli_pkg_candidates = [
            roam_dir / "npm" / "node_modules" / "@anthropic-ai" / "claude-code" / "package.json",
            base_home / ".claude" / "local" / "node_modules" / "@anthropic-ai" / "claude-code" / "package.json",
        ]
        for pkg_path in cli_pkg_candidates:
            if pkg_path.is_file():
                try:
                    data = json.loads(pkg_path.read_text(encoding="utf-8", errors="replace"))
                    ver = str(data.get("version", "")).strip()
                    if ver:
                        parts.append(f"cli:{ver}")
                        sources.append(str(pkg_path))
                        break
                except (OSError, ValueError):
                    pass

    # 5. Fallback: Native claude.exe (mtime + size)
    if not any(p.startswith("cli:") for p in parts):
        native_candidates = [
            base_home / ".local" / "bin" / "claude.exe",
            local_dir / "Programs" / "claude-code" / "claude.exe",
        ]
        for exe in native_candidates:
            if exe.is_file():
                try:
                    st = exe.stat()
                    parts.append(f"cli-bin:{int(st.st_mtime)}:{st.st_size}")
                    sources.append(str(exe))
                    break
                except OSError:
                    pass

    if not parts:
        return {"fingerprint": "", "skills": {}, "source": str(classic_root), "readable": False}

    return {
        "fingerprint": "|".join(parts),
        "skills": {},
        "source": "; ".join(sources),
        "readable": True,
    }


def probe_client(client: str) -> dict[str, Any]:
    if client == "antigravity":
        return _probe_antigravity()
    if client == "claude-desktop":
        return _probe_claude_desktop()
    raise ValueError(f"不支援的 client：{client}")


def _load_state(state_file: Path) -> dict[str, Any]:
    if not state_file.is_file():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state_file: Path, state: dict[str, Any]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    meta: dict[str, str] = {}
    for line in text[3:end].splitlines():
        m = re.match(r"^(\w[\w-]*):\s*(.*)$", line)
        if m:
            meta[m.group(1)] = m.group(2).strip().strip('"')
    body = text[end + 4:].lstrip("\n")
    return meta, body


def _extract_client_section(body: str, client: str) -> str:
    """Extract only the matching client section (## antigravity / ## claude-desktop) if sectioned."""
    target_headers = {
        "antigravity": ("antigravity",),
        "claude-desktop": ("claude-desktop", "cc desktop", "claude desktop"),
    }[client]

    lines = body.splitlines()
    sections: list[tuple[str, list[str]]] = []
    cur_header = ""
    cur_lines: list[str] = []

    for line in lines:
        if line.startswith("## "):
            if cur_header or cur_lines:
                sections.append((cur_header, cur_lines))
            cur_header = line[3:].strip()
            cur_lines = []
        else:
            cur_lines.append(line)
    if cur_header or cur_lines:
        sections.append((cur_header, cur_lines))

    matched: list[str] = []
    for hdr, content in sections:
        low = hdr.lower()
        if any(k in low for k in target_headers):
            cleaned = "\n".join(content).strip()
            if cleaned:
                matched.append(cleaned)

    if matched:
        return "\n".join(matched)
    return ""


def _is_placeholder_section(section: str) -> bool:
    """Return True if the client section is empty or only contains '（暫無...' placeholder lines."""
    lines = [ln.strip() for ln in section.splitlines() if ln.strip()]
    if not lines:
        return True
    return all(re.sub(r"^[\s\-*•]+", "", ln).startswith("（暫無") for ln in lines)


def _is_delta_updated_since(vault: Path, client: str, pending_since: datetime.date) -> bool:
    """Check whether the delta card has updated >= pending_since and a non-placeholder client section."""
    delta_path = vault / DELTA_REL_PATH
    if not delta_path.is_file():
        return False
    try:
        text = delta_path.read_text(encoding="utf-8")
    except OSError:
        return False

    meta, body = _parse_frontmatter(text)
    updated_str = meta.get("updated", "")
    if not updated_str:
        return False
    try:
        updated_date = datetime.date.fromisoformat(updated_str)
    except ValueError:
        return False

    if updated_date < pending_since:
        return False

    section = _extract_client_section(body, client)
    return not _is_placeholder_section(section)


def _read_active_delta(vault: Path, client: str, today: datetime.date) -> str:
    delta_path = vault / DELTA_REL_PATH
    if not delta_path.is_file():
        return ""
    try:
        text = delta_path.read_text(encoding="utf-8")
    except OSError:
        return ""

    meta, body = _parse_frontmatter(text)
    if meta.get("status", "active").lower() != "active":
        return ""

    updated_str = meta.get("updated", "")
    expires_days = 7
    try:
        expires_days = int(meta.get("expires_days", "7"))
    except ValueError:
        expires_days = 7

    if updated_str:
        try:
            updated_date = datetime.date.fromisoformat(updated_str)
            if (today - updated_date).days > expires_days:
                return ""
        except ValueError:
            pass

    section = _extract_client_section(body, client)
    if _is_placeholder_section(section):
        return ""
    return (
        f"【開發環境舊改新對照卡｜{client}，來源 {DELTA_REL_PATH.as_posix()}，"
        f"有效至 {updated_str}＋{expires_days} 天】\n{section}"
    )


def _diff_skills(prev_skills: dict[str, int], cur_skills: dict[str, int]) -> tuple[list[str], list[str]]:
    added = sorted(k for k in cur_skills if k not in prev_skills)
    updated = sorted(k for k in cur_skills if k in prev_skills and cur_skills[k] > prev_skills[k])
    return added, updated


def _format_update_alert(
    client: str,
    prev_fp: str,
    cur_fp: str,
    added: list[str],
    updated: list[str],
    pending_days: int | None = None,
) -> str:
    lines = [
        f"【開發環境版本更新偵測：{client} 已迭代】",
        f"- 指紋變動：`{prev_fp}` → `{cur_fp}`",
    ]
    if pending_days is not None:
        lines.append(f"- 已提醒 {pending_days} 天")
    if added:
        lines.append(f"- 新增內建技能：{', '.join(added)}")
    if updated:
        lines.append(f"- 更新內建技能：{', '.join(updated)}")
    lines.append(
        f"- 建議動作：查閱 {CHANGELOG_HINTS[client]}，把值得調整的舊做法寫入 "
        f"`{DELTA_REL_PATH.as_posix()}`（限 15 行內）。"
    )
    return "\n".join(lines)


def run_check(
    client: str,
    vault: Path,
    state_file: Path,
    probe_result: dict[str, Any] | None = None,
    today: datetime.date | None = None,
    status_only: bool = False,
) -> str:
    cur_today = today or _today()
    info = probe_result if probe_result is not None else probe_client(client)
    state = _load_state(state_file)
    prev = state.get(client, {}) if isinstance(state.get(client), dict) else {}

    if status_only:
        return json.dumps(
            {
                "client": client,
                "probe": info,
                "saved_fingerprint": prev.get("fingerprint", ""),
                "changed_at": prev.get("changed_at", ""),
                "pending_since": prev.get("pending_since", ""),
                "delta_active": bool(_read_active_delta(vault, client, cur_today)),
            },
            ensure_ascii=False,
            indent=2,
        )

    outputs: list[str] = []
    cur_fp = str(info.get("fingerprint", "")).strip()
    prev_fp = str(prev.get("fingerprint", "")).strip()

    if info.get("readable") and cur_fp:
        if not prev_fp:
            # First baseline recording: save quietly without false-alarming an update
            state[client] = {
                "fingerprint": cur_fp,
                "skills": info.get("skills", {}),
                "source": info.get("source", ""),
                "updated_at": _now_iso(),
                "changed_at": "",
                "pending_since": "",
            }
            try:
                _save_state(state_file, state)
            except OSError as exc:
                outputs.append(f"【ide_update_brief】指紋狀態檔無法寫入（{state_file}：{type(exc).__name__}）")
        elif cur_fp != prev_fp:
            added, updated = _diff_skills(prev.get("skills", {}), info.get("skills", {}))
            state[client] = {
                "fingerprint": cur_fp,
                "prev_fingerprint": prev_fp,
                "skills": info.get("skills", {}),
                "source": info.get("source", ""),
                "updated_at": _now_iso(),
                "changed_at": _now_iso(),
                "pending_since": cur_today.isoformat(),
                "pending_added_skills": added,
                "pending_updated_skills": updated,
            }
            try:
                _save_state(state_file, state)
            except OSError as exc:
                outputs.append(f"【ide_update_brief】指紋狀態檔無法寫入（{state_file}：{type(exc).__name__}）")

            outputs.append(_format_update_alert(client, prev_fp, cur_fp, added, updated))
        else:
            pending_since_str = str(prev.get("pending_since", "")).strip()
            if pending_since_str:
                try:
                    pending_since_date = datetime.date.fromisoformat(pending_since_str)
                except ValueError:
                    pending_since_date = None

                if pending_since_date is None or _is_delta_updated_since(vault, client, pending_since_date):
                    # Clear pending reminder once delta card is updated with real content
                    updated_entry = dict(prev)
                    updated_entry["pending_since"] = ""
                    updated_entry.pop("pending_added_skills", None)
                    updated_entry.pop("pending_updated_skills", None)
                    state[client] = updated_entry
                    try:
                        _save_state(state_file, state)
                    except OSError as exc:
                        outputs.append(f"【ide_update_brief】指紋狀態檔無法寫入（{state_file}：{type(exc).__name__}）")
                else:
                    pending_days = max(0, (cur_today - pending_since_date).days)
                    saved_prev_fp = str(prev.get("prev_fingerprint", "")).strip() or prev_fp
                    pending_added = prev.get("pending_added_skills", [])
                    pending_updated = prev.get("pending_updated_skills", [])
                    outputs.append(
                        _format_update_alert(
                            client,
                            saved_prev_fp,
                            cur_fp,
                            pending_added if isinstance(pending_added, list) else [],
                            pending_updated if isinstance(pending_updated, list) else [],
                            pending_days=pending_days,
                        )
                    )

    delta_block = _read_active_delta(vault, client, cur_today)
    if delta_block:
        outputs.append(delta_block)

    return "\n\n".join(outputs)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--client", required=True, choices=["antigravity", "claude-desktop"])
    ap.add_argument("--vault", default=str(DEFAULT_VAULT))
    ap.add_argument("--state-file", default="")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    state_file = Path(args.state_file) if args.state_file else default_state_file()
    out = run_check(
        client=args.client,
        vault=Path(args.vault),
        state_file=state_file,
        status_only=args.status,
    )
    if out:
        print(out)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"【ide_update_brief】執行失敗：{type(exc).__name__}: {exc}")
        sys.exit(0)
