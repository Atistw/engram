#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""state_reconcile.py 的測試：暫存假庫，兩種情況：全空白範本、有一筆 fixture。

跑法：python -I -X utf8 scripts/test_state_reconcile.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "state_reconcile.py"
VAULT_SRC = HERE.parent
FAILED = []

CHANGELOG = """# 變更紀錄

- 2026-10-12 完成：`foo_sync.py` 的編碼問題已修好，改用 UTF-8 讀寫
- 2026-10-05 新增 `foo_sync.py` 第一版
- 2026-10-15 核可並停用 `bar_tool.py`
"""
TASKS = """---
updated: 2026-10-10
---
# 待辦

> 規則說明裡提到「停讀邊界」這四個字，不能被當成邊界。

## 📅 近期日程

| 日期 | 事項 |
|---|---|
| 10/05 | 預計上線新報表（未驗證） |

## 🎯 我要做

1. [ ] **跟進舊的甲題目又出現了** (更新 10-09)

<!-- ═══════════ 停讀邊界 ═══════════ -->

## 🤖 系統維護

- [ ] `foo_sync.py` 讀 CSV 會亂碼，未修 (更新 10-06)
"""
PENDING = """## 一、要你決定

1. **`bar_tool.py` 要不要停用** (更新 10-08)

## 二、要你動手（只有你能做）

（目前沒有）
"""
VETO = """| 比對字樣（正規表示式） | 否決日 | 原話 |
|---|---|---|
| `舊的甲題目` | 2026-09-30 | 這題不存在 |
"""
LOGROW = "| 2026-10-07 | ① | `bar_tool.py` 壞了 | 略 | 略 | 無對應閘門 | 待審 | Sonnet／medium |\n"


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {detail}"))
    if not cond:
        FAILED.append(name)


def run(vault, *extra):
    env = dict(os.environ, ENGRAM_VAULT=str(vault))
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(SCRIPT), *extra], capture_output=True, text=True, encoding="utf-8", env=env)
    return r.returncode, r.stdout + r.stderr


def put(vault, rel, text):
    p = vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        # A 全空白範本：直接用 repo 內的範本檔
        a = Path(tmp) / "blank"
        for rel in ["CHANGELOG.md", "TASKS.md", "HOME.md", "99-memory/否決題目.md", "02-日常運作/待辦追蹤/系統待拍板.md"]:
            (a / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(VAULT_SRC / rel, a / rel)
        code, out = run(a, "--today", "2026-10-30")
        check("空白範本：exit 0（沒有候選）", code == 0, out)
        check("空白範本：報告列出略過的來源（修正 log、TASKS明細、proposals）", "## 略過" in out and "TASKS明細" in out and "proposals" in out and "修正log" in out, out)
        check("空白範本：不把範本裡的範例列當成否決題目", "否決題目 0 條" in out, out)
        check("空白範本：CHANGELOG 沒有日期行時說明比對略過", "無從比對" in out, out)

        # B 沒有 CHANGELOG -> exit 2
        b = Path(tmp) / "nolog"
        put(b, "TASKS.md", TASKS)
        code, out = run(b)
        check("沒有 CHANGELOG.md：exit 2 並說明", code == 2 and "CHANGELOG" in out, out)

        # C 一筆 fixture
        c = Path(tmp) / "fixture"
        put(c, "CHANGELOG.md", CHANGELOG)
        put(c, "TASKS.md", TASKS)
        put(c, "HOME.md", "# home\n")
        put(c, "02-日常運作/待辦追蹤/系統待拍板.md", PENDING)
        put(c, "99-memory/否決題目.md", VETO)
        put(c, "10-操作手冊/修正log/2026-10_修正log.md",
            "| 日期 | 觸發 | 發生什麼 | 原本 | 改成 | 閘門 | 狀態 | 模型／檔位 |\n|---|---|---|---|---|---|---|---|\n" + LOGROW)
        out_json = Path(tmp) / "c.json"
        code, out = run(c, "--today", "2026-10-30", "--json", str(out_json))
        check("fixture：exit 1（有候選）", code == 1, out)
        check("fixture：🤖 在停讀邊界以下仍被掃到，且對到 CHANGELOG 10-12 已修的行", "TASKS.md:" in out and "`foo_sync.py`" in out and "L3（2026-10-12）" in out, out)
        check("fixture：系統待拍板一、二段的條目被當成未結宣稱，並對到 10-15 核可停用", "系統待拍板.md:" in out and "L5（2026-10-15）" in out, out)
        check("fixture：否決題目回流（TASKS 裡又出現）", "## 否決題目回流" in out and "舊的甲題目" in out, out)
        check("fixture：日期已過仍寫預計／未驗證", "## 日期已過仍寫預計／未驗證" in out and "10/05" in out, out)
        check("fixture：修正 log 狀態欄「待審」被當成未結宣稱，並對到 10-15 核可停用", "2026-10_修正log.md:" in out and "未結宣稱 4 筆" in out, out)
        items = json.loads(out_json.read_text(encoding="utf-8"))
        check("--json：候選有 id、where、claim、evidence", items and all({"id", "where", "claim", "evidence"} <= set(i) for i in items), str(items))
        check("--json：evidence 帶 CHANGELOG 行號與全行", any("CHANGELOG L3:" in e and "已修好" in e for i in items for e in i["evidence"]), str(items))
        check("fixture：宣稱日當天的 CHANGELOG 不算證據（10-05 那行沒有結案字詞也不該列）", "L4（2026-10-05）" not in out, out)

        # D --out 寫報告
        rep = Path(tmp) / "r.md"
        run(c, "--today", "2026-10-30", "--out", str(rep))
        check("--out：報告檔寫出", rep.is_file() and "# 狀態對帳" in rep.read_text(encoding="utf-8"))

    print(f"\n{'全部通過' if not FAILED else '失敗 ' + str(len(FAILED)) + ' 項：' + '、'.join(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
