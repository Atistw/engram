#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lint_streak.py 的測試：在暫存的假知識庫裡跑真的 vault-check.sh，確認「連兩週」判定。

需要 bash 與 GNU awk（vault-check.sh 的要求）；沒有就整支略過並說明（exit 0），不算通過也不算失敗。
跑法：python -I -X utf8 scripts/test_lint_streak.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "lint_streak.py"
CHECK_SRC = HERE.parent / "10-操作手冊" / "vault-check.sh"
CORE = ["HOME.md", "TASKS.md", "CLAUDE.md", "schema.md", "DECISIONS.md", "CHANGELOG.md", "99-memory/MEMORY.md", "10-操作手冊/已知陷阱.md"]
FAILED = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {detail}"))
    if not cond:
        FAILED.append(name)


def run(vault, *extra):
    env = dict(os.environ, ENGRAM_VAULT=str(vault))
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(SCRIPT), *extra], capture_output=True, text=True, encoding="utf-8", env=env)
    return r.returncode, r.stdout + r.stderr


def put(vault, rel, text="x\n"):
    p = vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def main():
    if not (shutil.which("bash") and (shutil.which("gawk") or shutil.which("awk"))):
        print("略過：這台沒有 bash 或 awk，無法跑 vault-check.sh")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp)
        (vault / "10-操作手冊").mkdir()
        shutil.copy(CHECK_SRC, vault / "10-操作手冊" / "vault-check.sh")
        state = vault / "10-操作手冊" / "lint_streak.json"

        # 第 1 次：什麼核心檔都沒有 -> 8 個核心檔缺 + TASKS 邊界標記缺
        code, out = run(vault, "--today", "2026-10-01")
        check("第 1 次：vault-check 有 FAIL -> exit 1", code == 1, out)
        check("第 1 次：核心檔缺的項目被記下，標「新」第 1 週", "新｜距首次第 1 週（2026-10-01）｜核心檔存在｜HOME.md" in out, out)
        st = json.loads(state.read_text(encoding="utf-8"))
        check("第 1 次：狀態檔記下首次日期", st.get("核心檔存在｜HOME.md") == "2026-10-01" and len(st) >= 8, str(st))

        # --dry-run 不寫檔
        before = state.read_text(encoding="utf-8")
        code, out = run(vault, "--today", "2026-10-20", "--dry-run")
        check("--dry-run：狀態檔不變，輸出註明未寫入", state.read_text(encoding="utf-8") == before and "預覽，未寫入" in out, out)

        # 第 2 次：同樣的失敗，隔 7 天 -> 連兩週
        code, out = run(vault, "--today", "2026-10-08")
        check("第 2 次（相隔 7 天）：同一項升級為「⚠️ 升級」第 2 週", "⚠️ 升級｜距首次第 2 週（2026-10-01）｜核心檔存在｜HOME.md" in out, out)
        check("第 2 次：首次日期沒有被刷新", json.loads(state.read_text(encoding="utf-8")).get("核心檔存在｜HOME.md") == "2026-10-01")
        check("第 2 次：小計列出連 2 週以上的數量", "連 2 週以上 8" in out or "連 2 週以上 9" in out, out)

        # 第 3 次：補上 HOME.md，其餘仍缺 -> HOME 已解，其他維持
        put(vault, "HOME.md")
        code, out = run(vault, "--today", "2026-10-09")
        check("補上 HOME.md：列「已解」並從狀態檔移除", "已解｜核心檔存在｜HOME.md" in out and "核心檔存在｜HOME.md" not in json.loads(state.read_text(encoding="utf-8")), out)

        # 全部補齊 -> 全過 exit 0，狀態檔清空
        for rel in CORE:
            put(vault, rel)
        put(vault, "TASKS.md", "# t\n<!-- ═══ 停讀邊界 ═══ -->\n")
        code, out = run(vault, "--today", "2026-10-10")
        check("全部補齊：exit 0、狀態檔清空", code == 0 and json.loads(state.read_text(encoding="utf-8")) == {}, out)

        # vault-check.sh 不存在 -> exit 2
        (vault / "10-操作手冊" / "vault-check.sh").unlink()
        code, out = run(vault, "--today", "2026-10-11")
        check("找不到 vault-check.sh：exit 2 並說明", code == 2 and "找不到" in out, out)

    print(f"\n{'全部通過' if not FAILED else '失敗 ' + str(len(FAILED)) + ' 項：' + '、'.join(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
