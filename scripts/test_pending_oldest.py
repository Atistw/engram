#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pending_oldest.py 的測試：暫存假庫，造系統待拍板與 lint_streak.json。

跑法：python -I -X utf8 scripts/test_pending_oldest.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "pending_oldest.py"
FAILED = []

PENDING = """# 系統待拍板

> 範例：1. **這行在引用裡，不算** (更新 01-01)

## 一、要你決定

1. **較新的題目** (更新 10-20)
   - 用途：測試
2. **最舊的題目，標題很長很長很長很長很長很長很長很長很長** (更新 10-01)
3. **沒有日期的題目**

## 二、要你動手（只有你能做）

- **中間的動手題** (更新 10-10)

## 三、等結果（不用你做，出問題才回到第一段）

- **這段不算待你** (更新 09-01)
"""


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {detail}"))
    if not cond:
        FAILED.append(name)


def run(vault, *extra):
    env = dict(os.environ, ENGRAM_VAULT=str(vault))
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(SCRIPT), *extra], capture_output=True, text=True, encoding="utf-8", env=env)
    return r.returncode, r.stdout + r.stderr


def main():
    with tempfile.TemporaryDirectory() as tmp:
        v = Path(tmp)
        code, out = run(v)
        check("找不到系統待拍板：exit 2", code == 2 and "找不到" in out, out)

        f = v / "02-日常運作" / "待辦追蹤" / "系統待拍板.md"
        f.parent.mkdir(parents=True)
        f.write_text(PENDING, encoding="utf-8")
        code, out = run(v, "--today", "2026-10-30")
        check("exit 0", code == 0, out)
        check("待你只算一、二段共 4 條（引用範例不算條目；第三段算條目但不算待你）", "（5 條，4 條待你" in out, out)
        check("沒日期的排最前面", "最舊的待你：沒有日期的題目（無日期）" in out, out)
        check("其後依日期由舊到新，附天數", "最舊的題目，標題很長很長很長很長很長很長很長很長…（10-01，29 天）" in out, out)
        check("--top 預設 3：不列第 4 條", "較新的題目" not in out, out)

        code, out = run(v, "--today", "2026-10-30", "--top", "4")
        check("--top 4：列出全部 4 條", "較新的題目（10-20，10 天）" in out, out)

        (v / "10-操作手冊").mkdir()
        (v / "10-操作手冊" / "lint_streak.json").write_text(json.dumps({"A｜x": "2026-10-01", "B｜y": "2026-10-28"}), encoding="utf-8")
        code, out = run(v, "--today", "2026-10-30")
        check("有 lint_streak.json：補一句 2 週以上 1 項、最早 10-01", "庫檢查沒過 2 週以上 1 項（最早 10-01）" in out, out)

        (v / "10-操作手冊" / "lint_streak.json").write_text("{壞掉", encoding="utf-8")
        code, out = run(v, "--today", "2026-10-30")
        check("lint_streak.json 壞掉：不當機、註明讀不懂", code == 0 and "讀不懂" in out, out)

        f.write_text("# 空的\n\n## 一、要你決定\n\n（目前沒有）\n", encoding="utf-8")
        code, out = run(v, "--today", "2026-10-30")
        check("空範本：目前沒有待你", "目前沒有待你" in out and "0 條待你" in out, out)

    print(f"\n{'全部通過' if not FAILED else '失敗 ' + str(len(FAILED)) + ' 項：' + '、'.join(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
