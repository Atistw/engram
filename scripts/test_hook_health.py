#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hook_health.py 的測試：全部用暫存目錄裡造出來的假對話紀錄與假 mod 錯誤檔，不碰你的 ~/.claude。

跑法：python -I -X utf8 scripts/test_hook_health.py
"""
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "hook_health.py"
FAILED = []


def run(root, mod_errors, *extra):
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(SCRIPT), "--root", str(root), "--mod-errors", str(mod_errors), *extra],
                       capture_output=True, text=True, encoding="utf-8")
    return r.returncode, r.stdout + r.stderr


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {detail}"))
    if not cond:
        FAILED.append(name)


def write_transcript(root: Path, session: str, rows):
    d = root / "proj-a"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / f"{session}.jsonl", "w", encoding="utf-8") as f:
        for ts, att in rows:
            f.write(json.dumps({"timestamp": ts, "attachment": att}, ensure_ascii=False) + "\n")
        f.write(json.dumps({"timestamp": rows[0][0], "type": "user", "message": "這行沒有 attachment，要被略過"}, ensure_ascii=False) + "\n")


def iso(dt):
    return dt.astimezone().isoformat()


def main():
    now = datetime.now().astimezone()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)

        # 1 沒有任何錯誤：只有成功的 hook 紀錄，也沒有 mod 錯誤檔
        root1, mods1 = tmp / "p1", tmp / "m1"
        write_transcript(root1, "s1", [(iso(now - timedelta(hours=1)), {"type": "hook_success", "hookEvent": "UserPromptSubmit"})])
        code, out = run(root1, mods1)
        check("沒錯：exit 0", code == 0, out)
        check("沒錯：顯示 報錯 0 筆、正常 1 筆", "報錯 0 筆、正常 1 筆" in out, out)

        # 2 有錯：同一支腳本兩筆，分在兩個 session
        root2, mods2 = tmp / "p2", tmp / "m2"
        err = {"type": "hook_non_blocking_error", "hookEvent": "UserPromptSubmit",
               "stderr": "Traceback (most recent call last):\n  File \"C:/x/hooks/my_hook.py\", line 3\nUnicodeEncodeError"}
        write_transcript(root2, "s1", [(iso(now - timedelta(hours=2)), err), (iso(now - timedelta(hours=1)), err)])
        write_transcript(root2, "s2", [(iso(now - timedelta(days=1)), err)])
        code, out = run(root2, mods2)
        check("有錯：exit 1", code == 1, out)
        check("有錯：抓到腳本名 my_hook.py 與 3 筆、2 個 session", "my_hook.py｜UserPromptSubmit｜3 筆" in out and "2 個 session" in out, out)

        # 3 stderr 抓不到腳本名：用前 60 字當名稱
        root3, mods3 = tmp / "p3", tmp / "m3"
        write_transcript(root3, "s1", [(iso(now - timedelta(hours=1)), {"type": "hook_error", "hookEvent": "Stop", "stderr": "command not found: foo"})])
        code, out = run(root3, mods3)
        check("無腳本名：以 stderr 前段當名稱", code == 1 and "command not found: foo｜Stop" in out, out)

        # 4 超出日期範圍的紀錄不算
        root4, mods4 = tmp / "p4", tmp / "m4"
        write_transcript(root4, "s1", [(iso(now - timedelta(days=30)), err)])
        code, out = run(root4, mods4, "--days", "7")
        check("30 天前的錯不算在 7 天內：exit 0", code == 0, out)

        # 5 mod 錯誤檔：第一行是累計次數
        mods5 = tmp / "m5"
        mods5.mkdir()
        today = now.strftime("%Y-%m-%d")
        (mods5 / f"effort-tier_{today}.txt").write_text(
            "3\n2026-01-01T00:00:00Z\tturn.start\tthrow\tboom\n2026-01-01T00:01:00Z\tturn.step\tthrow\t壞了\n", encoding="utf-8")
        code, out = run(tmp / "none", mods5)
        check("mod 錯誤檔：exit 1", code == 1, out)
        check("mod 錯誤檔：次數取第一行、列出最近一筆", "effort-tier｜3 筆" in out and "turn.step" in out, out)
        check("對話紀錄資料夾不存在：註明只掃 mod", "找不到對話紀錄資料夾" in out, out)

        # 6 舊的 mod 錯誤檔（檔名日期在範圍外）不算
        mods6 = tmp / "m6"
        mods6.mkdir()
        old = (now - timedelta(days=40)).strftime("%Y-%m-%d")
        (mods6 / f"todo-pane_{old}.txt").write_text("5\nx\ty\tz\tw\n", encoding="utf-8")
        code, out = run(tmp / "none", mods6)
        check("舊 mod 錯誤檔不算：exit 0", code == 0 and "mod 錯誤檔：報錯 0 筆" in out, out)

        # 7 日期參數錯
        code, out = run(root1, mods1, "--since", "不是日期")
        check("日期格式錯：exit 2", code == 2, out)

    print(f"\n{'全部通過' if not FAILED else '失敗 ' + str(len(FAILED)) + ' 項：' + '、'.join(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
