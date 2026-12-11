"""列出還沒接手的交接檔。

2026-11-18 <使用者> 選 A（「交接檔是依賴著我記得是哪個文件，還是LLM自己會爬？」）：
新 session 開場由 ~/.claude/hooks/session_brief.sh 呼叫本腳本，自動列出近期交接檔，不靠 <使用者> 記檔名。

判定交接檔：檔名含「交接_」「_交接.md」或以「總交接_」開頭，frontmatter status 為 active。
  已接手或不再需要：把該檔 status 改成 archived，就不會再列。

用法：
  python scripts/vault_ops/handoff_list.py            開場清單：14 天內、最多 5 份，新到舊，每份附一句現況
  python scripts/vault_ops/handoff_list.py --stale    超過 14 天仍是 active 的（friday-lint 第 13 步用）
  --days N 改天數；--vault 指定 vault 根目錄
"""

import argparse
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_VAULT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"(^|_)(總)?交接(_|\.md$)")
SKIP_DIRS = {".git", "ob-temp", "node_modules", ".obsidian", ".trash"}


def frontmatter(text):
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    meta = {}
    for line in text[3:end].splitlines():
        m = re.match(r"^(\w[\w-]*):\s*(.*)$", line)
        if m:
            meta[m.group(1)] = m.group(2).strip().strip('"')
    return meta


def file_date(meta, path):
    for raw in (meta.get("date", ""), path.name):
        m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", raw)
        if m:
            try:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                pass
    return datetime.fromtimestamp(path.stat().st_mtime).date()


def summary(text):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.match(r"^#{1,3}\s*一句話現況", line):
            for nxt in lines[i + 1:]:
                if nxt.strip():
                    return nxt.strip()
    for line in lines:
        if line.startswith("> ") and not line.startswith("> 目的"):
            return line[2:].strip()
    for line in lines:
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def clip(text, n=90):
    text = re.sub(r"\*\*|`|\[\[|\]\]", "", text)
    return text if len(text) <= n else text[:n] + "…"


def handoffs(vault):
    found = []
    for path in vault.rglob("*.md"):
        rel = path.relative_to(vault)
        if any(part in SKIP_DIRS for part in rel.parts) or not NAME.search(path.name):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        meta = frontmatter(text)
        if meta.get("status") != "active":
            continue
        found.append((file_date(meta, path), rel.as_posix(), summary(text)))
    found.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stale", action="store_true")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--vault", default=str(DEFAULT_VAULT))
    args = ap.parse_args()
    vault = Path(args.vault)
    cut = date.today() - timedelta(days=args.days)
    items = handoffs(vault)
    if args.stale:
        old = [x for x in items if x[0] < cut]
        print(f"超過 {args.days} 天仍未接手的交接檔：{len(old)} 份" + ("" if old else "（無）"))
        for d, rel, _ in old:
            print(f"- {d:%m-%d} {rel}")
        return 0
    recent = [x for x in items if x[0] >= cut]
    if not recent:
        return 0
    print(f"【近 {args.days} 天還沒接手的交接檔：{len(recent)} 份】<使用者> 提到接手、繼續、上次，或題目跟下列有關時，先讀對應那份；"
          "接手做完或不再需要，就把該檔 status 改成 archived。")
    for d, rel, s in recent[:args.limit]:
        print(f"- {d:%m-%d} [[{rel[:-3]}]]：{clip(s)}")
    if len(recent) > args.limit:
        print(f"- 另有 {len(recent) - args.limit} 份較舊的，跑 python scripts/vault_ops/handoff_list.py --limit 99 看全部")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # 開場 hook 不能因為這支壞掉而中斷，失敗要看得見
        print(f"【handoff_list】出錯，交接清單沒列出：{type(e).__name__}: {e}")
        sys.exit(0)
