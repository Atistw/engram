#!/usr/bin/env python3
"""UserPromptSubmit hook：答前檔位攔截。

matcher：無。做什麼：檢查本輪與前兩輪；為什麼：避免高判斷題重跑。
怎麼關：從 settings.json 移除本 hook。

本輪或前兩輪的使用者訊息開頭命中「高判斷題」，且主模型不是 Opus，
就在回答前注入指示，避免先用低檔答一次、再建議升級、升級後重跑。
只看每則訊息前 HEAD 字元，避免貼上的逐字稿裡滿是人名造成誤判。
"""
import json
import os
import re
import sys

HEAD = 600
LOOKBACK = 3  # 本輪 + 前兩則使用者訊息
TAIL_BYTES = 400_000

# 明確指定的詞表優先，否則先找本機設定，再找公開範例。
HERE = os.path.dirname(os.path.abspath(__file__))
def words_path():
    override = os.environ.get("ENGRAM_TIER_WORDS")
    if override:
        return override
    local = os.path.join(HERE, "tier_words.json")
    return local if os.path.exists(local) else os.path.join(HERE, "tier_words.example.json")


def _load_words(path=None):
    path = path or words_path()
    try:
        with open(path, encoding="utf-8") as f:
            w = json.load(f)
        g = lambda k: w[k]
        near = f"(?:{g('org_obj')}).{{0,12}}(?:{g('org_act')})|(?:{g('org_act')}).{{0,12}}(?:{g('org_obj')})"
        return {
            "basic": re.compile(g("basic")),
            "person_motive": re.compile(f"(?=.*(?:{g('person')}))(?=.*(?:{g('motive')}))", re.S) if g("person") else None,
            "diag": re.compile(g("diag")),
            "org": re.compile(f"(?=.*(?:{g('org_q')}))(?=.*(?:{near}))", re.S),
        }
    except Exception as error:
        print(f"詞表讀取失敗：{error}", file=sys.stderr)
        return None


WORDS = _load_words()


def _model_of(e):
    """主 session 的模型：assistant 的 model，或啟動時寫的 model 附件。其他回空字串。"""
    if e.get("isSidechain"):
        return ""
    if e.get("type") == "assistant":
        m = (e.get("message") or {}).get("model") or ""
    elif e.get("type") == "attachment" and (e.get("attachment") or {}).get("type") == "model":
        m = ((e.get("attachment") or {}).get("identity") or {}).get("modelId") or ""
    else:
        return ""
    return "" if m == "<synthetic>" else m


def _entries(raw):
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            yield e


def user_texts(transcript_path):
    """回傳最近的使用者純文字訊息（舊到新）與目前主模型。

    2026-11-10 修：新 session 第一輪還沒有 assistant，以前讀到空字串就不給降檔提醒、
    還會在 Opus 上誤發檔位攔截。改成退回讀 model 附件；開頭的 API 請求紀錄很大，
    附件常落在尾段之外，尾段找不到模型就整份再讀一次（同 dispatch_model_gate.py）。
    """
    texts, model = [], ""
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, 2)
            start = max(0, f.tell() - TAIL_BYTES)
            f.seek(start)
            raw = f.read().decode("utf-8", errors="ignore")
            for e in _entries(raw):
                model = _model_of(e) or model
                msg = e.get("message") or {}
                if e.get("type") == "user" and isinstance(msg.get("content"), str):
                    c = msg["content"]
                    if not c.lstrip().startswith("<"):
                        texts.append(c)
            if not model and start > 0:
                f.seek(0)
                for e in _entries(f.read().decode("utf-8", errors="ignore")):
                    model = _model_of(e) or model
    except (OSError, TypeError):
        pass
    return texts, model


# 非人類輸入：subagent 回報、系統通知不算使用者訊息
NOISE = re.compile(r"Another Claude session sent a message|<agent-message|SYSTEM NOTIFICATION|<task-notification")
# 指回前文的短句：本輪沒有自己的主題時，才承接前兩輪
POINTER = re.compile(r"同(?:一)?(?:題|問題)|再(?:跑|說|問|來)(?:一)?(?:次|遍)?|剛(?:剛|才)|上面|那題|這題|繼續|所以呢|然後呢")
POINTER_MAX = 40


PASTED = re.compile(r"<pasted_content\b.*?</pasted_content[^>]*>", re.S)


def _head(p):
    """使用者 自己打的字：拿掉貼上區塊，區塊前、後打的都留（2026-11-10：他習慣先打來源、貼上、再打用途）。
    沒收尾的貼上區塊從開頭起整段不算。與 effort-tier、modes、usage-band 同一規則。"""
    return PASTED.sub("\n", p).split("<pasted_content", 1)[0][:HEAD]


def _hit(p):
    if WORDS is None:
        return None
    head = _head(p)
    if WORDS["person_motive"] and WORDS["person_motive"].search(head):
        return "政治敏感人物動機推理"
    if WORDS["diag"].search(head):
        return "複雜人事診斷／接班／決策憲法題"
    if WORDS["org"].search(head):
        return "組織拆分／合併／歸屬／編制決策（牽動人事）"
    return None


def is_pointer(p):
    head = _head(p).strip()
    return len(head) <= POINTER_MAX or bool(POINTER.search(head))


def classify(prompts):
    """prompts：舊到新。本輪自己命中就算；本輪是短句或指回前文時，才承接前兩輪。"""
    # 本輪是 subagent 回報或系統通知：只是在轉述結果，不攔截
    if not prompts or NOISE.search(prompts[-1][:200]):
        return None
    prompts = [p for p in prompts if not NOISE.search(p[:200])]
    hit = _hit(prompts[-1])
    if hit:
        return hit
    if is_pointer(prompts[-1]):
        for p in reversed(prompts[-LOOKBACK:-1]):
            hit = _hit(p)
            if hit:
                return hit
    return None


def build_message(reason, model):
    return (f"🧭 檔位攔截：本輪命中「{reason}」，目前主模型 {model or '未知'}。"
            "請升級到高階模型，或派高階子代理；報告列出想讀沒讀的資料及原因。")


def is_basic(prompt):
    """本輪開頭是純機械活，且不是高判斷題、不是系統通知。"""
    if WORDS is None or not prompt or NOISE.search(prompt[:200]) or _hit(prompt):
        return False
    return bool(WORDS["basic"].search(_head(prompt)))


def build_downgrade(model):
    return (
        f"🪙 降檔提醒：本輪是機械活，目前主模型 {model}。"
        "交給 Sonnet 子代理做（Agent 加 model: \"sonnet\"，純分類計數用 \"haiku\"），主 session 只驗收結果；"
        "一兩個指令就做完的小事直接做，不必派。"
    )


def main():
    # Windows 預設 cp950，stdin/stdout 一律明確用 UTF-8
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except ValueError:
        return
    current = data.get("prompt") or ""
    texts, model = user_texts(data.get("transcript_path") or "")
    # 轉錄檔此時可能已含本輪，也可能尚未寫入；用本輪 prompt 為準並去重
    prior = [t for t in texts if t != current]
    reason = classify(prior + [current])
    low = model.lower()
    if reason and "opus" not in low and "fable" not in low:
        sys.stdout.buffer.write((build_message(reason, model) + "\n").encode("utf-8"))
    elif not reason and re.search(r"opus|fable", low) and is_basic(current):
        sys.stdout.buffer.write((build_downgrade(model) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
