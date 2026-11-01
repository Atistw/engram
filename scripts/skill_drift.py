#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""雲端 skill 副本落後偵測：比對 Claude 桌面 app 快取裡的 skill 與庫內 _skills/ 正本。

只適用 Claude 桌面 app（Cowork／Code 分頁用 claude.ai 帳號上傳的 skill）。
純終端機的 Claude Code、Codex 不經過這份快取，用不到這支腳本；它們的部署版落後由 vault-check.sh 第 7 項檢查。

為什麼要有它：桌面 app 用的是你上傳到 claude.ai 的雲端副本。正本改了、忘了重新上傳，
或上傳的不是最新版，app 不會報錯，新規則就是默默沒生效。

用法：
  python -I -X utf8 scripts/skill_drift.py [--cache <skills 資料夾>] [--export <正本資料夾>]

快取位置（依序找，第一個有的用；同類有多份取最近更新的）：
  1. --cache 參數
  2. 環境變數 ENGRAM_SKILLS_CACHE
  3. 自動偵測，路徑樣式如下，其中 * 是 app 自己產生的代號：
     - Windows：%LOCALAPPDATA%/Claude-Data/*/local-agent-mode-sessions/skills-plugin/*/*/skills
       （作者在 Windows 桌面 app 上用過這個位置；路徑會隨 app 版本改變）
     - Windows 另一種安裝：%APPDATA%/Claude/local-agent-mode-sessions/skills-plugin/*/*/skills
     - macOS：~/Library/Application Support/Claude/local-agent-mode-sessions/skills-plugin/*/*/skills
     後兩種只是依同樣的資料夾結構推測，未驗證；找不到時請自己用 --cache 指定。

做法（純讀取，不改任何檔）：
  逐個 skill 對 _skills/<名稱>/ 逐檔比對內容。比對前去掉 BOM、統一換行（CRLF 差異不算落後）；
  略過 __pycache__、*.pyc、test-prompts.json。
  知識庫根目錄＝本腳本的上一層；要指到別處，設環境變數 ENGRAM_VAULT。

限制：
  - 快取是 app 上次開 session 時抓的，剛上傳還沒開新 session 會誤報落後。
  - 只比 _skills/ 有正本的 skill；Anthropic 內建 skill 不比。
  - 看不出哪邊比較新，只報「不同」，由你判斷要重新上傳還是把雲端版改回正本。

exit 0＝全部一致；exit 1＝有不同或雲端缺（列在輸出）；exit 2＝找不到快取或正本資料夾（印出原因）。
"""
import argparse
import os
import sys
from pathlib import Path

VAULT = Path(os.environ["ENGRAM_VAULT"]).resolve() if os.environ.get("ENGRAM_VAULT") else Path(__file__).resolve().parent.parent
SKIP_DIRS = {"__pycache__"}
SKIP_FILES = {"test-prompts.json"}
TAIL = "local-agent-mode-sessions/skills-plugin/*/*/skills"


def candidate_globs():
    """回傳 [(說明, 起點資料夾, glob 樣式)]。"""
    home = Path.home()
    out = []
    local = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else home / "AppData" / "Local"
    roam = Path(os.environ["APPDATA"]) if os.environ.get("APPDATA") else home / "AppData" / "Roaming"
    out.append(("Windows 桌面 app（Claude-Data）", local, "Claude-Data/*/" + TAIL))
    out.append(("Windows 桌面 app（APPDATA）", roam, "Claude/" + TAIL))
    out.append(("macOS 桌面 app", home / "Library" / "Application Support", "Claude/" + TAIL))
    return out


def find_cache():
    """回傳 (快取資料夾或 None, 已找過的位置清單)。"""
    tried = []
    env = os.environ.get("ENGRAM_SKILLS_CACHE")
    if env:
        tried.append(f"環境變數 ENGRAM_SKILLS_CACHE={env}")
        p = Path(env)
        if p.is_dir():
            return p, tried
    for label, base, pat in candidate_globs():
        tried.append(f"{label}：{base / pat}")
        try:
            cands = [p for p in base.glob(pat) if p.is_dir()]
        except OSError:
            cands = []
        if cands:
            return max(cands, key=lambda p: p.stat().st_mtime), tried
    return None, tried


def longpath(p):
    # 快取路徑本身很長，深一點的檔超過 Windows 260 上限會被當成不存在
    s = str(p.resolve())
    return Path("\\\\?\\" + s) if sys.platform == "win32" and not s.startswith("\\\\?\\") else p


def files(d):
    d = longpath(d)
    out = {}
    for p in d.rglob("*"):
        if not p.is_file() or p.suffix == ".pyc" or p.name in SKIP_FILES:
            continue
        rel = p.relative_to(d)
        if SKIP_DIRS & set(rel.parts):
            continue
        out[rel.as_posix()] = p
    return out


def norm(p):
    b = p.read_bytes()
    if b.startswith(b"\xef\xbb\xbf"):
        b = b[3:]
    return b.replace(b"\r\n", b"\n")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="比對 Claude 桌面 app 的雲端 skill 快取與庫內 _skills/ 正本（純讀取）")
    ap.add_argument("--cache", type=Path, help="桌面 app 的 skills 快取資料夾（其下每個子資料夾是一個 skill）")
    ap.add_argument("--export", type=Path, default=VAULT / "_skills", help="正本資料夾，預設 <庫根>/_skills")
    a = ap.parse_args()

    export = a.export
    if not export.is_dir():
        print(f"找不到正本資料夾 {export}。用 --export 指定，或確認知識庫根目錄（目前：{VAULT}）。")
        return 2
    if a.cache:
        cache, tried = (a.cache, [f"--cache {a.cache}"]) if a.cache.is_dir() else (None, [f"--cache {a.cache}（不是資料夾）"])
    else:
        cache, tried = find_cache()
    if not cache:
        print("找不到雲端 skill 快取。這支腳本只適用 Claude 桌面 app，且 app 要開過至少一個 session。已找過：")
        for t in tried:
            print(f"  - {t}")
        print("用 --cache <資料夾> 或環境變數 ENGRAM_SKILLS_CACHE 指定（該資料夾底下每個子資料夾是一個 skill，內含 SKILL.md）。")
        return 2
    print(f"雲端快取：{cache}")
    local = {p.name: p for p in export.iterdir() if (p / "SKILL.md").is_file()}
    cloud = {p.name: p for p in cache.iterdir() if (p / "SKILL.md").is_file()}
    if not local:
        print(f"正本資料夾 {export} 底下沒有任何含 SKILL.md 的 skill，沒東西可比。")
        return 2

    bad = 0
    for name in sorted(local.keys() & cloud.keys()):
        lf, cf = files(local[name]), files(cloud[name])
        only_l = sorted(lf.keys() - cf.keys())
        only_c = sorted(cf.keys() - lf.keys())
        changed = sorted(k for k in lf.keys() & cf.keys() if norm(lf[k]) != norm(cf[k]))
        if not (only_l or only_c or changed):
            print(f"  一致  {name}")
            continue
        bad += 1
        parts = []
        if changed:
            parts.append("內容不同：" + "、".join(changed))
        if only_l:
            parts.append("雲端缺：" + "、".join(only_l))
        if only_c:
            parts.append("正本缺：" + "、".join(only_c))
        print(f"  不同  {name}｜" + "｜".join(parts))

    missing = sorted(local.keys() - cloud.keys())
    if missing:
        print("正本有、雲端沒有（可能是只在本機用，也可能是沒傳）：" + "、".join(missing))
    print(f"小計：比對 {len(local.keys() & cloud.keys())} 個，不同 {bad} 個，雲端沒有 {len(missing)} 個")
    return 1 if bad or missing else 0


if __name__ == "__main__":
    sys.exit(main())
