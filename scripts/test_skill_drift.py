#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill_drift.py 的測試：暫存的假正本與假快取；找不到快取時要 exit 2 並印原因。

跑法：python -I -X utf8 scripts/test_skill_drift.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "skill_drift.py"
FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {detail}"))
    if not cond:
        FAILED.append(name)


def run(env_extra, *args, drop=()):
    env = {k: v for k, v in os.environ.items() if k not in ("ENGRAM_SKILLS_CACHE", *drop)}
    env.update(env_extra)
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8", env=env)
    return r.returncode, r.stdout + r.stderr


def put(base, rel, data: bytes):
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        export, cache = tmp / "_skills", tmp / "cache"
        # 正本三個 skill
        for n in ("alpha", "beta", "gamma"):
            put(export, f"{n}/SKILL.md", f"# {n}\n第一行\n第二行\n".encode("utf-8"))
        put(export, "beta/ref/note.md", b"ref\n")
        put(export, "alpha/test-prompts.json", b"[]")            # 略過
        # 快取：alpha 只差 BOM 與 CRLF（算一致），beta 內容不同且少一個檔，gamma 沒有
        put(cache, "alpha/SKILL.md", b"\xef\xbb\xbf" + "# alpha\r\n第一行\r\n第二行\r\n".encode("utf-8"))
        put(cache, "beta/SKILL.md", "# beta\n第一行\n被改過的第二行\n".encode("utf-8"))
        put(cache, "builtin-x/SKILL.md", "# 內建 skill，正本沒有，不比\n".encode("utf-8"))

        empty_home = tmp / "home"
        empty_home.mkdir()
        sandbox = {"HOME": str(empty_home), "USERPROFILE": str(empty_home), "LOCALAPPDATA": str(empty_home / "L"), "APPDATA": str(empty_home / "R")}

        code, out = run(sandbox, "--cache", str(cache), "--export", str(export))
        check("有差異：exit 1", code == 1, out)
        check("BOM／CRLF 差異不算落後：alpha 一致", "一致  alpha" in out, out)
        check("beta：內容不同與雲端缺檔都列出", "不同  beta｜內容不同：SKILL.md｜雲端缺：ref/note.md" in out, out)
        check("gamma：正本有、雲端沒有", "正本有、雲端沒有" in out and "gamma" in out, out)
        check("雲端內建 skill 不比", "builtin-x" not in out, out)
        check("小計", "比對 2 個，不同 1 個，雲端沒有 1 個" in out, out)

        # 全部一致
        solo = tmp / "solo_export"
        put(solo, "alpha/SKILL.md", "# alpha\n第一行\n第二行\n".encode("utf-8"))
        code, out = run(sandbox, "--cache", str(cache), "--export", str(solo))
        check("全部一致：exit 0", code == 0 and "一致  alpha" in out, out)

        # 環境變數指定快取
        code, out = run({**sandbox, "ENGRAM_SKILLS_CACHE": str(cache)}, "--export", str(solo))
        check("ENGRAM_SKILLS_CACHE 可指定快取", code == 0, out)

        # 找不到快取（自動偵測的位置都是空的暫存目錄）
        code, out = run(sandbox, "--export", str(solo))
        check("找不到快取：exit 2", code == 2, out)
        check("找不到快取：印出原因與已找過的位置，說明只適用桌面 app", "找不到雲端 skill 快取" in out and "只適用 Claude 桌面 app" in out and "已找過" in out and "--cache" in out, out)

        # --cache 指到不存在的資料夾
        code, out = run(sandbox, "--cache", str(tmp / "nope"), "--export", str(solo))
        check("--cache 不是資料夾：exit 2", code == 2 and "不是資料夾" in out, out)

        # 正本資料夾不存在
        code, out = run(sandbox, "--cache", str(cache), "--export", str(tmp / "no_export"))
        check("正本資料夾不存在：exit 2", code == 2 and "找不到正本資料夾" in out, out)

    print(f"\n{'全部通過' if not FAILED else '失敗 ' + str(len(FAILED)) + ' 項：' + '、'.join(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
