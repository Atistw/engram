#!/usr/bin/env python3
# 預測封存 hook 包裝檔。三份（pseal_prompt.py、pseal_post.py、pseal_stop.py）內容相同，靠檔名決定模式：
#   pseal_prompt.py → UserPromptSubmit；pseal_post.py → PostToolUse（matcher mcp__ccd_turn__wrap_up）；pseal_stop.py → Stop。
# 分三個檔，是讓每個事件各掛一支、互不覆蓋。邏輯都在同資料夾的 prediction_seal.py。
# 啟用：把三支註冊進 ~/.claude/settings.json（片段見同資料夾 README.md），開新 session。
# 封存檔寫在庫根的 99-memory/預測封存/；庫根預設從本檔位置往上找，找不到就設環境變數 ENGRAM_VAULT。
import os
import runpy
import sys
from datetime import datetime
from pathlib import Path

mode = Path(__file__).stem.replace("pseal_", "")
sys.argv = ["prediction_seal.py", "hook", mode]
try:
    runpy.run_path(str(Path(__file__).resolve().parent / "prediction_seal.py"), run_name="__main__")
except SystemExit:
    pass
except Exception as e:
    # 找不到腳本等錯誤：寫錯誤檔，不印字（UserPromptSubmit 印的字會進對話），照常放行
    try:
        d = Path(os.environ.get("PSEAL_ERRDIR") or Path.home() / ".claude" / "mod-errors")
        d.mkdir(parents=True, exist_ok=True)
        with (d / f"prediction_seal_{datetime.now():%Y-%m-%d}.txt").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')} wrapper-{mode} {type(e).__name__}: {e}\n")
    except Exception:
        pass
