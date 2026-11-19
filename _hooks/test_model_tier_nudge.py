import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# 使用虛構人物測試人名條件。
_words = json.load(open(os.path.join(HERE, "tier_words.example.json"), encoding="utf-8"))
_words["person"] = "王經理"
_words_file = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False)
json.dump(_words, _words_file, ensure_ascii=False)
_words_file.close()
os.environ["ENGRAM_TIER_WORDS"] = _words_file.name
import atexit
atexit.register(lambda: os.unlink(_words_file.name))
import model_tier_nudge as m  # noqa: E402

HIT = [
    "王經理為什麼突然要切割舊產品線跟新產品線？背後在盤算什麼",
    "王經理這樣講的政治意圖是什麼",
    "陳經理一直規避問題，是認知有誤還是刻意？",  # 無人名但含規避/認知有誤，靠 DIAG 不到，見下方 MISS_KNOWN
    "接班的順序我該怎麼排",
    "要不要接這個職位",
    "王經理這個站位你怎麼看",
    "王經理一直面試高階主管，有何用意",
    # 2026-10-24 召回率實測後補：打錯的人名、沒點名的「政治」、診斷某人意圖、人格判讀
    "王經理這樣面試高階主管，用意到底是什麼？",
    "這場我覺得很政治，你也解讀一下各方想做的事",
    "診斷一下這位客戶窗口的發言、意圖",
    "我覺得他有一點否定型人格，標準一直變",
]
MISS = [
    "幫我把這份會議記錄的格式整理一下",
    "更新 TASKS 並寫 CHANGELOG",
    "王經理月會報告第 3 頁的數字重算一次",  # 有人名但無動機詞
    "新產品定價方案幫我發想三個版本",
    "x" * 700 + "王經理 動機 政治",  # 動機詞在 HEAD 之外（貼上的長文）
    "這段要改嗎？ <pasted_content id=\"a\"> 去留 動用例外 王經理 政治 </pasted_content>",  # 貼上內容不計
]
# 已知漏判：只靠人名以外的語意（單句 regex 抓不到）。記錄在案，不假裝覆蓋。
MISS_KNOWN = ["陳經理一直規避問題，是認知有誤還是刻意？"]
# 組織決策題（2026-10-22 使用者 要求擴充）：決策問法＋組織對象＋拆合動作同時出現
HIT_ORG = [
    "明年那個發想，針對甲部門拆不拆二個組織，我覺得可以跑B和C耶",
    "部門甲 要不要拆成兩個二級部門",
    "A team 跟 B team 該不該分開成兩個二級",
    "要不要把 部門乙 和 部門甲 合併成一個事業單位",
    "協理的分管範圍是否要重組",
]
MISS_ORG = [
    "這份報表要不要加一欄部門",
    "要不要把這支腳本拆成兩個檔案",
    "幫我整理各部門的員額表，分開列出",
    "團隊週報幫我合併成一份",  # 無決策問法
    "x" * 700 + "部門甲 要不要拆成兩個二級",  # 在 HEAD 之外
]
# 已知誤判：報表版面的問法剛好湊齊三件事。記錄在案，寧可多攔一次，不收窄到漏掉真正的組織題。
HIT_ORG_KNOWN_FALSE_POSITIVE = ["部門報表是否要獨立一頁"]
# 已知誤判（2026-10-24）：「人格」單字就命中，談測驗工具也會被攔一次；代價只是多一句提醒。
HIT_KNOWN_FALSE_POSITIVE = ["人格特質測驗的結果幫我整理成表"]


class Classify(unittest.TestCase):
    def test_hits(self):
        for t in HIT:
            if t in MISS_KNOWN:
                continue
            self.assertIsNotNone(m.classify([t]), t)

    def test_misses(self):
        for t in MISS:
            self.assertIsNone(m.classify([t]), t)

    def test_known_miss_is_really_a_miss(self):
        for t in MISS_KNOWN:
            self.assertIsNone(m.classify([t]), "若已能命中，請從 MISS_KNOWN 移除")

    def test_org_decision_hits(self):
        for t in HIT_ORG:
            self.assertIn("組織", m.classify([t]) or "", t)

    def test_org_decision_misses(self):
        for t in MISS_ORG:
            self.assertIsNone(m.classify([t]), t)

    def test_org_known_false_positive_is_documented(self):
        for t in HIT_ORG_KNOWN_FALSE_POSITIVE:
            self.assertIsNotNone(m.classify([t]), "若已不再誤判，請從 HIT_ORG_KNOWN_FALSE_POSITIVE 移除")

    def test_known_false_positive_is_documented(self):
        for t in HIT_KNOWN_FALSE_POSITIVE:
            self.assertIsNotNone(m.classify([t]), "若已不再誤判，請從 HIT_KNOWN_FALSE_POSITIVE 移除")

    def test_org_followup_pointer_inherits(self):
        prev = "針對 部門甲 要不要拆成兩個二級組織，幫我發想"
        self.assertIsNotNone(m.classify([prev, "那再跑一次"]))

    def test_same_topic_pointer_uses_previous_turns(self):
        prev = "王經理為什麼突然要切割舊產品線，背後在盤算什麼"
        self.assertIsNotNone(m.classify([prev, "那再跑一次", "同問題再說明"]))

    def test_long_new_topic_does_not_inherit(self):
        prev = "王經理為什麼突然要切割舊產品線，背後在盤算什麼"
        new_topic = "關於 mod，你發想一下我這個專案，可以做什麼 mod 加快我的工作效率，或是專案的優化，請列出候選並排序"
        self.assertIsNone(m.classify([prev, new_topic]))

    def test_agent_message_is_not_a_user_turn(self):
        prev = "王經理為什麼突然要切割舊產品線，背後在盤算什麼"
        note = "Another Claude session sent a message: <agent-message from=\"x\"> 王經理 動機 </agent-message>"
        # 本輪是回報或通知：不攔截；回報夾在中間時，前面的人類題仍可被指回句承接
        self.assertIsNone(m.classify([prev, note]))
        self.assertIsNone(m.classify([note]))
        self.assertIsNotNone(m.classify([prev, note, "同問題再說明"]))

    def test_old_turns_expire(self):
        prev = "王經理為什麼突然要切割舊產品線，背後在盤算什麼"
        self.assertIsNone(m.classify([prev, "整理格式", "更新 TASKS", "寫 CHANGELOG"]))


def run_hook(prompt, model, history=()):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"}  # 模擬 Windows 預設編碼
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        for h in history:
            f.write(json.dumps({"type": "user", "message": {"content": h}}, ensure_ascii=False) + "\n")
        f.write(json.dumps({"type": "assistant", "message": {"model": model, "content": []}}) + "\n")
        path = f.name
    try:
        p = subprocess.run(
            [sys.executable, os.path.join(HERE, "model_tier_nudge.py")],
            input=json.dumps({"prompt": prompt, "transcript_path": path}, ensure_ascii=False).encode("utf-8"),
            capture_output=True, env=env,
        )
        return p.returncode, p.stdout.decode("utf-8")
    finally:
        os.unlink(path)


class Downgrade(unittest.TestCase):
    BASIC = ["幫我把這 20 個檔改檔名", "更新 TASKS 那一行", "格式整理一下這份表", "批次改名資料夾裡的圖", "這幾份 md 轉檔成 html"]
    NOT_BASIC = ["幫我整理這份逐字稿", "整理給王經理的報告", "整理一下你對這題的看法", "王經理要我更新 TASKS，他背後在盤算什麼"]

    def test_basic_hits(self):
        for t in self.BASIC:
            self.assertTrue(m.is_basic(t), t)

    def test_judgment_or_plain_tidy_is_not_basic(self):
        for t in self.NOT_BASIC:
            self.assertFalse(m.is_basic(t), t)

    def test_typed_after_paste_counts(self):
        # 2026-11-10：使用者 先打來源、貼上、再打用途；貼上區塊本身仍不算
        P = '<pasted_content id="a">\n一段回覆 改檔名 王經理 盤算\n</pasted_content id="a">'
        self.assertTrue(m.is_basic(f"這是另一個 session 的回覆\n{P}\n幫我更新 TASKS"))
        self.assertFalse(m.is_basic(f"這是另一個 session 的回覆\n{P}\n幫我看一下"))
        self.assertIsNotNone(m.classify([f"這是王經理在群組講的\n{P}\n他背後在盤算什麼"]))
        self.assertIsNone(m.classify([f"這是群組對話\n{P}\n幫我看一下"]))
        self.assertFalse(m.is_basic('前面\n<pasted_content id="b">\n改檔名 沒收尾'))

    def test_opus_basic_injects_downgrade(self):
        rc, out = run_hook("幫我把這 20 個檔改檔名", "claude-opus-5-5")
        self.assertEqual(rc, 0)
        self.assertIn("降檔提醒", out)

    def test_fable_basic_injects_downgrade(self):
        self.assertIn("降檔提醒", run_hook("更新 TASKS 那一行", "claude-fable-5-2")[1])

    def test_sonnet_basic_silent(self):
        self.assertEqual(run_hook("更新 TASKS 那一行", "claude-sonnet-5-5"), (0, ""))

    def test_opus_transcript_tidy_silent(self):
        self.assertEqual(run_hook("幫我整理這份逐字稿", "claude-opus-5-5"), (0, ""))

    def test_fable_judgment_hit_does_not_upgrade(self):
        self.assertEqual(run_hook("王經理為什麼突然要切割，背後在盤算什麼", "claude-fable-5-2"), (0, ""))


def run_first_turn(prompt, model, pad=0):
    """新 session 第一輪：只有啟動時的 model 附件，沒有 assistant；pad 模擬開頭很大的 API 請求紀錄。"""
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        f.write(json.dumps({"type": "attachment", "isSidechain": False,
                            "attachment": {"type": "model", "identity": {"modelId": model}}}) + "\n")
        if pad:
            f.write(json.dumps({"type": "api-request-blob", "blob": "x" * pad}) + "\n")
        path = f.name
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, "model_tier_nudge.py")],
                           input=json.dumps({"prompt": prompt, "transcript_path": path}, ensure_ascii=False).encode("utf-8"),
                           capture_output=True)
        return p.returncode, p.stdout.decode("utf-8")
    finally:
        os.unlink(path)


class FirstTurn(unittest.TestCase):
    """2026-11-10 驗收：新 session 第一輪讀不到主模型，降檔提醒沒出現。"""

    def test_opus_first_turn_basic_injects_downgrade(self):
        self.assertIn("降檔提醒", run_first_turn("幫我把這 20 個檔改檔名", "claude-opus-5-5")[1])

    def test_attachment_beyond_tail(self):
        self.assertIn("降檔提醒", run_first_turn("幫我把這 20 個檔改檔名", "claude-opus-5-5", pad=m.TAIL_BYTES + 50_000)[1])

    def test_opus_first_turn_judgment_no_false_upgrade(self):
        # 以前讀到空字串會當成「不是 Opus」而誤發檔位攔截
        self.assertEqual(run_first_turn("王經理為什麼突然要切割，背後在盤算什麼", "claude-opus-5-5"), (0, ""))

    def test_sonnet_first_turn_judgment_injects(self):
        self.assertIn("檔位攔截", run_first_turn("王經理為什麼突然要切割，背後在盤算什麼", "claude-sonnet-5-5")[1])

    def test_later_assistant_wins_and_synthetic_ignored(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
            for e in ({"type": "attachment", "attachment": {"type": "model", "identity": {"modelId": "claude-opus-5-5"}}},
                      {"type": "assistant", "message": {"model": "claude-sonnet-5-5"}},
                      {"type": "assistant", "message": {"model": "<synthetic>"}},
                      {"type": "assistant", "isSidechain": True, "message": {"model": "claude-opus-5-5"}}, 5):
                f.write(json.dumps(e) + "\n")
            path = f.name
        try:
            self.assertEqual(m.user_texts(path)[1], "claude-sonnet-5-5")
        finally:
            os.unlink(path)


class EndToEnd(unittest.TestCase):
    def test_sonnet_hit_injects(self):
        rc, out = run_hook("王經理為什麼突然要切割，背後在盤算什麼", "claude-sonnet-5-5")
        self.assertEqual(rc, 0)
        self.assertIn("檔位攔截", out)
        self.assertIn("claude-sonnet-5-5", out)
        self.assertIn("想讀沒讀", out)  # A/B 後的 brief 範本要隨提示帶出
        self.assertIn("高階", out)  # 公開版不依賴私人外派設定

    def test_opus_hit_silent(self):
        rc, out = run_hook("王經理為什麼突然要切割，背後在盤算什麼", "claude-opus-5-5")
        self.assertEqual((rc, out), (0, ""))

    def test_sonnet_miss_silent(self):
        rc, out = run_hook("整理格式", "claude-sonnet-5-5")
        self.assertEqual((rc, out), (0, ""))

    def test_history_pointer(self):
        rc, out = run_hook("同問題再跑一次", "claude-sonnet-5-5",
                           history=["王經理這樣講的政治意圖是什麼"])
        self.assertIn("檔位攔截", out)

    def test_bad_stdin_does_not_crash(self):
        p = subprocess.run([sys.executable, os.path.join(HERE, "model_tier_nudge.py")],
                           input="not json", capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_missing_transcript(self):
        p = subprocess.run([sys.executable, os.path.join(HERE, "model_tier_nudge.py")],
                           input=json.dumps({"prompt": "王經理的政治意圖", "transcript_path": "Z:/none"}),
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0)


class SharedCases(unittest.TestCase):
    """tier_words_cases.json 是三端共用題（hook 與 effort-tier mod 都逐題跑）。"""

    def test_shared_cases(self):
        with open(os.path.join(HERE, "tier_words_cases.json"), encoding="utf-8") as f:
            cases = json.load(f)
        self.assertGreaterEqual(len(cases), 20)
        for c in cases:
            t = c["text"]
            got = "high" if m.classify([t]) else ("basic" if m.is_basic(t) else "none")
            self.assertEqual(got, c["expect"], t)

    def test_mod_fixtures_match_canonical(self):
        # effort-tier 的測試不能 import 資料夾外的檔，所以 mod 內放 .ts 複本；這裡確保複本與正本一致。
        mod = os.path.join(HERE, "..", "my-mods", "effort-tier", "hooks")
        for name, fix in (("tier_words.json", "tier_words.fixture.ts"), ("tier_words_cases.json", "tier_words_cases.fixture.ts")):
            fp = os.path.join(mod, fix)
            if not os.path.exists(fp):
                self.skipTest("沒有 effort-tier mod（另一台電腦未安裝）")
            with open(fp, encoding="utf-8") as f:
                body = f.read().split("export default ", 1)[1]
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                self.assertEqual(json.loads(body), json.load(f), fix)

    def test_known_scattered_false_positive(self):
        # 規格原文的「報表要不要按部門分開」：部門與分開相鄰，三條件湊齊，現行規則會判 high（已知誤判，寧可多攔）。
        self.assertIsNotNone(m.classify(["這份報表要不要按部門分開"]))


class PublicWords(unittest.TestCase):
    def test_empty_person_does_not_match_motive_alone(self):
        words = m._load_words(os.path.join(HERE, "tier_words.example.json"))
        self.assertIsNone(words["person_motive"])
        with unittest.mock.patch.object(m, "WORDS", words):
            self.assertIsNone(m.classify(["這件事情背後的動機是什麼"]))

    def test_priority_override_local_example(self):
        with tempfile.TemporaryDirectory() as d:
            with unittest.mock.patch.object(m, "HERE", d), unittest.mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(m.words_path(), os.path.join(d, "tier_words.example.json"))
                with open(os.path.join(d, "tier_words.json"), "w") as f:
                    f.write("{}")
                self.assertEqual(m.words_path(), os.path.join(d, "tier_words.json"))
                os.environ["ENGRAM_TIER_WORDS"] = "custom.json"
                self.assertEqual(m.words_path(), "custom.json")


class MissingWords(unittest.TestCase):
    """tier_words.json 不存在或壞掉時：放行、不注入、exit 0。"""

    def _run(self, words_text):
        import shutil
        d = tempfile.mkdtemp()
        old = os.environ.pop("ENGRAM_TIER_WORDS", None)
        try:
            shutil.copy(os.path.join(HERE, "model_tier_nudge.py"), d)
            if words_text is not None:
                with open(os.path.join(d, "tier_words.json"), "w", encoding="utf-8") as f:
                    f.write(words_text)
            with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
                f.write(json.dumps({"type": "assistant", "message": {"model": "claude-sonnet-5-5", "content": []}}) + "\n")
                tp = f.name
            try:
                for prompt in ("王經理為什麼突然要切割，背後在盤算什麼", "更新 TASKS 那一行"):
                    p = subprocess.run([sys.executable, os.path.join(d, "model_tier_nudge.py")],
                                       input=json.dumps({"prompt": prompt, "transcript_path": tp}, ensure_ascii=False).encode("utf-8"),
                                       capture_output=True)
                    self.assertEqual((p.returncode, p.stdout), (0, b""), prompt)
            finally:
                os.unlink(tp)
        finally:
            shutil.rmtree(d)
            if old is not None:
                os.environ["ENGRAM_TIER_WORDS"] = old

    def test_file_missing(self):
        self._run(None)

    def test_file_corrupt(self):
        self._run("{not json")

    def test_regex_invalid(self):
        self._run(json.dumps({"person": "(", "motive": "x", "diag": "x", "org_q": "x", "org_obj": "x", "org_act": "x", "basic": "x"}))


if __name__ == "__main__":
    unittest.main()
