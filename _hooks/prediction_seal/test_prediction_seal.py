"""prediction_seal 地基修正測試：全部用暫存封存檔與暫存錯誤目錄，不碰真實資料。"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / 'prediction_seal.py'
LOCAL_LEDGER = HERE / 'seals.jsonl'
LEDGER_LABEL = '真實資料複本' if LOCAL_LEDGER.is_file() else '合成舊帳本'


def copy_test_ledger(destination):
    if LOCAL_LEDGER.is_file():
        shutil.copy(LOCAL_LEDGER, destination)
        return
    # 無本機帳本時保留既有斷言，用有雜湊鏈的舊角色與舊版 settle 資料驗證。
    rows = []
    prev = ''
    for i, role in enumerate(('代言', '幕僚')):
        sid = f'fixture-{i}'
        stamp = '2026-10-29T12:00:00+08:00'
        for row in (
            dict(kind='seal', id=sid, ts=stamp, source='wrap_up', role=role, cat='工作',
                 question='要怎麼做？', options={'A': '先完成測試', 'B': '晚點再做'}, rec='A'),
            dict(kind='settle', id=sid, ts=stamp, answer=None, result='文字', quote='另闢做法'),
        ):
            row['prev'] = prev
            body = json.dumps(row, ensure_ascii=False, sort_keys=True).encode('utf-8')
            prev = row['hash'] = hashlib.sha256(body).hexdigest()[:16]
            rows.append(json.dumps(row, ensure_ascii=False))
    destination.write_text('\n'.join(rows) + '\n', encoding='utf-8')


work = tempfile.TemporaryDirectory(prefix='pseal_')
tmp = Path(work.name)
STORE, ERR = tmp / "seals.jsonl", tmp / "err"
copy_test_ledger(STORE)
env = dict(os.environ, PSEAL_STORE=str(STORE), PSEAL_ERRDIR=str(ERR),
           PSEAL_CONFIG=str(tmp / 'config.json'), PYTHONUTF8='1')
results = []


def run(args, stdin=None):
    p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT)] + args, input=stdin, capture_output=True, env=env)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def check(name, ok, detail=""):
    results.append((name, ok, detail))


# 1 真實資料複本 verify
rc, out, _ = run(["verify"]); check("1 複本雜湊鏈完整", rc == 0 and "完整" in out, out)

# 2 半行寫入：load 跳過、verify 報壞行、新紀錄不黏在殘行後
with STORE.open("a", encoding="utf-8") as f:
    f.write('{"kind": "seal", "id": "broken')
rc, out, _ = run(["seal", "--q", "測試題？", "--opt", "A=甲", "--opt", "B=乙", "--rec", "A"])
check("2a 有殘行時仍能封存", rc == 0, out)
rc, out, _ = run(["verify"])
check("2b verify 標出壞行並回 1", rc == 1 and "不是完整 JSON" in out and "被改過" not in out, out)
last = STORE.read_text(encoding="utf-8").splitlines()[-1]
check("2c 新紀錄獨立成行", json.loads(last)["question"] == "測試題？", last[:80])
errs = (ERR / next(iter(os.listdir(ERR)))).read_text(encoding="utf-8") if ERR.exists() else ""
check("2d 壞行有記錯（tab 分隔）", "load\t" in errs, errs[:200])
rc, out, _ = run(["report"]); check("2e report 不當掉", rc == 0, out[-200:])

# 3 併發：兩個行程各寫 15 筆，prev 不重複
STORE2 = tmp / "c.jsonl"
env2 = dict(env, PSEAL_STORE=str(STORE2))
procs = [subprocess.Popen([sys.executable, "-X", "utf8", "-c",
          f"import subprocess,sys\nfor _ in range(15): subprocess.run([sys.executable,'-X','utf8',r'{SCRIPT}','seal','--q','併發？','--opt','A=a','--opt','B=b','--rec','A'], capture_output=True, check=True)"],
          env=env2) for _ in range(2)]
[p.wait() for p in procs]
rows = [json.loads(l) for l in STORE2.read_text(encoding="utf-8").splitlines() if l.strip()]
prevs = [r["prev"] for r in rows]
check("3a 併發 30 筆都寫入", len(rows) == 30, len(rows))
check("3b prev 無重複", len(prevs) == len(set(prevs)), len(prevs) - len(set(prevs)))
p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "verify"], capture_output=True, env=env2)
check("3c 併發後雜湊鏈完整", p.returncode == 0, p.stdout.decode("utf-8", "replace"))
check("3d 鎖檔已清", not (tmp / "c.jsonl.lock").exists())

# 4 文字選擇題解析（本 session 實際收尾訊息格式）
with patch.dict(os.environ, PSEAL_STORE=str(tmp / 'p.jsonl'), PSEAL_ERRDIR=str(ERR),
                PSEAL_CONFIG=str(tmp / 'config.json')):
    import prediction_seal as ps
msg = ("**下一步選項**\n\n- A（推薦）：先修封存的三個問題，再寫縮小版 v2 重跑抗辯。理由是地基。\n"
       "- B：直接寫縮小版 v2 重跑抗辯，封存另案修。\n\n最強反對理由：會斷資料。\n")
r = ps.parse_text_question(msg)
check("4a 「A（推薦）：」格式抓得到", r is not None and r[2] == "A" and set(r[1]) == {"A", "B"}, r)
r2 = ps.parse_text_question("- **A（推薦）**：甲\n- **B**：乙\n")
check("4b 粗體加括號也抓得到", r2 is not None and r2[2] == "A", r2)
r3 = ps.parse_text_question("- A：甲（推薦）\n- B：乙\n")
check("4c 舊格式仍可用", r3 is not None and r3[2] == "A", r3)
check("4d 一般段落不誤判", ps.parse_text_question("A：這是說明\n沒有第二個選項") is None)

# 5 Stop hook：wrap_up 封存被文字版取代、問句沿用 ask、猜測補記、systemMessage 顯示錯誤一次
STORE3 = tmp / "h.jsonl"; ERR3 = tmp / "err3"; ERR3.mkdir()
(ERR3 / f"prediction_seal_{ps.now():%Y-%m-%d}.txt").write_text("2026-10-29T00:00:00+08:00\tprompt\tJSONDecodeError: test\n", encoding="utf-8")
env3 = dict(env, PSEAL_STORE=str(STORE3), PSEAL_ERRDIR=str(ERR3))
post = {"session_id": "S1", "tool_input": {"ask": "〔幕僚〕下一步先做哪個？", "actions": [{"label": "A 先修", "message": "A：先修"}, {"label": "B 直接寫", "message": "B：直接寫"}]}}
p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "post"], input=json.dumps(post).encode(), capture_output=True, env=env3)
check("5a post 封存成功", p.returncode == 0 and STORE3.exists())
tr = tmp / "t.jsonl"
tr.write_text(json.dumps({"type": "user", "message": {"content": "A先做"}}) + "\n" +
              json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": msg + "\n我猜你會選 B\n"}]}}) + "\n", encoding="utf-8")
stop = {"session_id": "S1", "transcript_path": str(tr)}
p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "stop"], input=json.dumps(stop).encode(), capture_output=True, env=env3)
out = p.stdout.decode("ascii", "strict")  # 必須是純 ASCII
rows = [json.loads(l) for l in STORE3.read_text(encoding="utf-8").splitlines()]
kinds = [r["kind"] for r in rows]
check("5b 文字版取代 wrap_up", kinds.count("supersede") == 1 and kinds.count("seal") == 2, kinds)
tseal = [r for r in rows if r["kind"] == "seal"][-1]
check("5c 問句沿用 ask、角色為幕僚", tseal["question"].startswith("〔幕僚〕") and tseal["role"] == "幕僚", tseal["question"])
check("5d 猜測補記 B", any(r["kind"] == "guess" and r["guess"] == "B" for r in rows), kinds)
sm = json.loads(out)["systemMessage"] if out.strip() else ""
check("5e systemMessage 顯示未看過的錯誤、輸出純 ASCII", "1 筆錯誤" in sm, out)
p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "stop"], input=json.dumps(stop).encode(), capture_output=True, env=env3)
check("5f 同一筆錯誤不重複顯示、同題不重封", p.stdout.strip() == b"" and [json.loads(l)["kind"] for l in STORE3.read_text(encoding="utf-8").splitlines()].count("seal") == 2, p.stdout)

# 6 一步出錯不拖累其他步
ps.STORE = tmp / "iso.jsonl"; ps.ERRDIR = tmp / "err6"; ps.SHOWN = ps.ERRDIR / "shown.txt"
ps.seal("〔代言〕題？", {"A": "a", "B": "b"}, "A", source="wrap_up", session="S2")
orig = ps.stop_seal_text
ps.stop_seal_text = lambda t, s: (_ for _ in ()).throw(RuntimeError("boom"))
import io, contextlib
buf = io.StringIO()
trx = tmp / "t2.jsonl"
trx.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "我猜你會選 B，沒寫理由"}]}}) + "\n", encoding="utf-8")
with contextlib.redirect_stdout(buf):
    ps.hook_stop({"session_id": "S2", "transcript_path": str(trx)})
ps.stop_seal_text = orig
k = [r["kind"] for r in ps.load()]
check("6a 第一步爆掉，猜測與 lint 照記", "guess" in k and "lint" in k, k)
check("6b 爆掉有記錯並當輪顯示", "boom" in buf.getvalue() or "1" in buf.getvalue(), buf.getvalue()[:200])

# 7 stdin 帶 BOM 不再丟錯
ERR7 = tmp / "err7"
p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "prompt"], input=b"\xef\xbb\xbf" + json.dumps({"session_id": "none", "prompt": "A"}).encode(),
                   capture_output=True, env=dict(env, PSEAL_STORE=str(tmp / "b.jsonl"), PSEAL_ERRDIR=str(ERR7)))
check("7 BOM 開頭的 stdin 不記錯", not ERR7.exists() or not any(ERR7.iterdir()), list(ERR7.iterdir()) if ERR7.exists() else "")

# 8 壞行留著不修：只警告一次，不每輪重記（v2 抗辯 red-team 實測每輪都跳）
STORE8, ERR8 = tmp / "n.jsonl", tmp / "err8"
copy_test_ledger(STORE8)
with STORE8.open("a", encoding="utf-8") as f:
    f.write('{"kind": "seal", "id": "half\n')
env8 = dict(env, PSEAL_STORE=str(STORE8), PSEAL_ERRDIR=str(ERR8))
outs = []
for _ in range(3):
    p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "stop"], input=json.dumps({"session_id": "Z", "transcript_path": ""}).encode(), capture_output=True, env=env8)
    outs.append(p.stdout.strip())
errf = [f for f in ERR8.iterdir() if f.name.startswith("prediction_seal_20")]
nerr = sum(len(f.read_text(encoding="utf-8").splitlines()) for f in errf)
check("8a 壞行只在第一輪警告", bool(outs[0]) and outs[1] == b"" and outs[2] == b"", outs)
check("8b 壞行只記一筆錯", nerr == 1, nerr)

# 9 答案判讀：「A先做」記 A；「D:/路徑」不當成 D
STORE9 = tmp / "a.jsonl"
env9 = dict(env, PSEAL_STORE=str(STORE9), PSEAL_ERRDIR=str(tmp / "err9"))
def ask_and_answer(prompt):
    subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "post"], input=json.dumps(dict(post, session_id="Q")).encode(), capture_output=True, env=env9)
    subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "prompt"], input=json.dumps({"session_id": "Q", "prompt": prompt}).encode(), capture_output=True, env=env9)
    return [json.loads(l) for l in STORE9.read_text(encoding="utf-8").splitlines()][-1]
r = ask_and_answer("A先做\n但項目要往下做下去")
check("9a 「A先做」記成 A", r["kind"] == "settle" and r["answer"] == "A", r)
r = ask_and_answer("D:/OneDrive/x.md 這個檔看一下")
check("9b 「D:/路徑」不當成 D", r["kind"] == "settle" and r["answer"] is None, r)
r = ask_and_answer("B")
check("9c 單一字母照舊", r["answer"] == "B", r)

# 10 百分比、沒找到反對理由、文字回覆、雜訊（2026-10-29 幕僚不為反而反提案，<使用者> 選 A）
reply = ("〔代言〕這份提案要改哪幾件？\n"
         "- **A 三件一起改（約 70%）（推薦）**：一次測完。\n"
         "- **B 只改反對理由（約 10%）**\n"
         "- **其他（約 20%）**：照這兩天的紀錄，你常會再追問。\n")
p10 = ps.parse_probs(reply, {"A": "a", "B": "b"})
check("10a 選項行與「其他」的百分比都讀到", p10 == {"A": 70, "B": 10, "其他": 20}, p10)
p10b = ps.parse_probs("說明文字\n<!-- 猜你選 A=60 B=15 其他=25 -->", {"A": "a", "B": "b"})
check("10b 隱藏模式讀 HTML 註解", p10b == {"A": 60, "B": 15, "其他": 25}, p10b)
check("10c 題目沒有的字母不收、少於兩個不算", ps.parse_probs("- C 甲（約 50%）\n- A 乙（約 50%）", {"A": "a", "B": "b"}) is None)

ps.STORE = tmp / "p10.jsonl"; ps.ERRDIR = tmp / "err10"; ps.SHOWN = ps.ERRDIR / "shown.txt"; ps.CONFIG = tmp / "cfg.json"
def stop_with(text, sess):
    t = tmp / f"t_{sess}.jsonl"
    t.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}) + "\n", encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        ps.hook_stop({"session_id": sess, "transcript_path": str(t)})
    return [r for r in ps.load() if r.get("id") == ps.latest_open(sess)["id"]] if ps.latest_open(sess) else []
ps.CONFIG.write_text('{"probs": "show"}', encoding="utf-8")
ps.seal("〔幕僚〕下一步？", {"A": "A 甲", "B": "B 乙"}, "A", source="wrap_up", session="P1")
rs = stop_with(reply.replace("〔代言〕", "〔幕僚〕") + "\n最強反對理由：沒找到會改變選擇的理由\n", "P1")
kinds = [r["kind"] for r in rs]
check("10d Stop 記下百分比", any(r["kind"] == "probs" and r["probs"]["A"] == 70 for r in rs), kinds)
check("10e 幕僚題寫「沒找到」：記 noobj、不記缺反對理由", "noobj" in kinds and not any(r["kind"] == "lint" and "最強反對理由" in r["miss"] for r in rs), kinds)
ps.CONFIG.write_text('{"probs": "off"}', encoding="utf-8")
ps.seal("〔幕僚〕再一題？", {"A": "A 甲", "B": "B 乙"}, "A", source="wrap_up", session="P2")
check("10f 開關 off 不記百分比", not any(r["kind"] == "probs" for r in stop_with(reply, "P2")))
check("10g 開關 off 不提醒百分比", "約 N%" not in ps.role_nudge("〔幕僚〕題？"))
ps.CONFIG.write_text('{"probs": "hidden"}', encoding="utf-8")
check("10h 開關 hidden 提醒寫註解", "<!-- 猜你選" in ps.role_nudge("〔幕僚〕題？"))
ps.CONFIG.unlink()
nud = ps.role_nudge("〔幕僚〕題？")
check("10i 預設 off：不提百分比、提效益與反證與不要湊", "約 N%" not in nud and "效益" in nud and "反證" in nud and "不要湊" in nud, nud)

r = ask_and_answer("方案 B")
check("10j 「方案 B」記成 B", r["answer"] == "B", r)
r = ask_and_answer("我有別的想法")
check("10k 文字回覆記「文字」", r["kind"] == "settle" and r["result"] == "文字", r)
subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "post"], input=json.dumps(dict(post, session_id="Q")).encode(), capture_output=True, env=env9)
for noise in ("<system-reminder>\nThe session finished</system-reminder>", "Another Claude session sent a message:\n<agent-message>"):
    subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "prompt"], input=json.dumps({"session_id": "Q", "prompt": noise}).encode(), capture_output=True, env=env9)
last = [json.loads(l) for l in STORE9.read_text(encoding="utf-8").splitlines()][-1]
check("10l 系統訊息、其他 session 訊息不對帳", last["kind"] == "seal", last["kind"])

# 10m 報表：準度與「沒選我列的選項」都列得出來
ps.settle(ps.latest_open("P1")["id"], None, quote="我有別的想法")
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    ps.cmd_report()
rep = buf.getvalue()
check("10m 報表列準度與文字回覆", "百分比準度" in rep and "沒選我列的選項" in rep and "寫沒找到 1 題" in rep, rep)
rc, out, _ = run(["report"])
check(f"10n {LEDGER_LABEL}報表不當掉", rc == 0 and "文字回覆" in out, out[-300:])

# 11 代言與幕僚合併、代做（2026-10-29 <使用者> 選 A）
ps.STORE = tmp / "p11.jsonl"
r11 = ps.seal("要先修分類嗎？", {"A": "A 修", "B": "B 不修"}, "A", source="wrap_up", session="M1")
check("11a 沒標角色記「一般」", r11["role"] == "一般", r11["role"])
nud = ps.role_nudge("要先修分類嗎？")
check("11b 沒標角色不再警告", "角色標籤" not in nud and "不要湊" in nud, nud)
check("11c 守門題提醒不可代做", "不可代做" in ps.role_nudge("〔守門〕要不要換人？"))
ps.append({"kind": "probs", "id": r11["id"], "ts": ps.now().isoformat(), "probs": {"A": 30, "B": 50, "其他": 20}})
check("11d 猜測取最高百分比", ps.state()[r11["id"]]["guess"] == "B", ps.state()[r11["id"]]["guess"])
with contextlib.redirect_stdout(io.StringIO()):
    ps.hook_prompt({"session_id": "M1", "prompt": "你決定"})
s11 = ps.state()[r11["id"]]
check("11e 「你決定」記代做、答案＝猜測", s11["result"] == "代做" and s11["answer"] == "B", (s11["result"], s11["answer"]))
r12 = ps.seal("照推薦嗎？", {"A": "A 甲", "B": "B 乙"}, "A", source="wrap_up", session="M2")
with contextlib.redirect_stdout(io.StringIO()):
    ps.hook_prompt({"session_id": "M2", "prompt": "照你推薦的"})
check("11f 「照你推薦的」不算代做", ps.state()[r12["id"]]["result"] == "文字", ps.state()[r12["id"]]["result"])
env11 = dict(env, PSEAL_STORE=str(ps.STORE))
p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "override", "--id", r11["id"], "--answer", "A", "--note", "其實要 A"], capture_output=True, env=env11)
check("11g override 記推翻", p.returncode == 0 and ps.state()[r11["id"]].get("overridden"), p.stdout.decode("utf-8", "replace"))
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    ps.cmd_report()
check("11h 報表列一般題與代做推翻", "〔一般〕" in buf.getvalue() and "代做 1 題（事後推翻 1）" in buf.getvalue(), buf.getvalue())
rc, out, _ = run(["report"])
check(f"11i {LEDGER_LABEL}：舊代言幕僚併進一般", rc == 0 and "〔一般〕" in out and "〔幕僚〕" not in out and "〔代言〕" not in out, out[:300])

# 12 粗體短標題的選項寫法（10-29「代言和幕僚要合併嗎」沒 wrap_up、文字版也讀不到，整題沒封存）
r12m = ps.parse_text_question("〔代言〕代言和幕僚要合併嗎？\n"
                              "- **A 合併，守門保留（約 60%）（推薦）**：規則變短。\n"
                              "- **B 維持三個角色（約 10%）**\n"
                              "- **其他（約 30%）**\n")
check("12a 粗體短標題、冒號可省都讀得到", r12m is not None and r12m[2] == "A" and set(r12m[1]) == {"A", "B"}, r12m)
check("12b 一般粗體句子不誤判成選項", ps.parse_text_question("- **A 級素材**是一手的\n- **B 級**是整理的\n") is None)

class LegacyTests(unittest.TestCase):
    pass


def legacy_case(name, ok, detail):
    def test(self):
        self.assertTrue(ok, f'{name}: {detail}')
    return test


for i, case in enumerate(results, 1):
    setattr(LegacyTests, f'test_{i:02}', legacy_case(*case))
work.cleanup()


class AdjudicationTests(unittest.TestCase):
    options = {'A': '**現在看**，約 45%。推薦…', 'B': '延後看', 'D': '等待資料'}

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix='pseal_test_')
        self.addCleanup(work.cleanup)
        store = Path(work.name) / 'seals.jsonl'
        patcher = patch.object(ps, 'STORE', store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ask(self, prompt, options=None, guess='A'):
        s = ps.seal('怎麼做？', options or self.options, 'A', session='new', guess=guess)
        ps.hook_prompt({'session_id': 'new', 'prompt': prompt})
        raw = ps.load()[-1]
        self.assertEqual(raw['kind'], 'settle')
        read = ps.state()[s['id']]
        self.assertEqual((read['answer'], read['result']), (raw['answer'], raw['result']))
        return read

    def test_option_prefix(self):
        self.assertEqual(self.ask(' **現在看** ')['answer'], 'A')
        self.assertIsNone(self.ask('現在看，但是有條件')['answer'])
        self.assertEqual(self.ask('> **先做設定**，後跑', {'A': '先做設定（推薦）稍後再說', 'B': '先跑檢查'})['answer'], 'A')
        opts = {'A': '排每週一上午', 'B': '排每週二上午'}
        self.assertEqual(self.ask('排每週一', opts)['answer'], 'A')
        opts['B'] = '排每週一下午'
        self.assertIsNone(self.ask('排每週一', opts)['answer'])
        self.assertEqual(self.ask('排每週一上午先試', opts)['answer'], 'A')

    def test_option_tail_annotations(self):
        for suffix in ('（推薦，約 45%）', '（推薦）', '，約 45%', '約 45%',
                       '**（推薦，約 45%）**', '**（推薦）**', '**，約 45%**', '**約 45%**',
                       '(推薦, 約 45％)', '（推薦，約 45%）：補充說明'):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.ask('現在看', {'A': '**現在看**' + suffix, 'B': '延後看'})['answer'], 'A')
        self.assertEqual(self.ask('現在看', {'A': '**現在看（推薦，約 45%）**', 'B': '延後看'})['answer'], 'A')

    def test_multi_and_calibration(self):
        for p in ('AB做，C是什麼？', 'AB做', 'A+B', 'A+B。', 'A和B', 'A 和 B', 'A、B', 'A、B先做'):
            with self.subTest(prompt=p):
                s = self.ask(p, guess='B')
                self.assertEqual((s['answer'], s['result']), ('AB', '命中'))
        s = self.ask('A+B，先做', guess='D')
        self.assertEqual((s['answer'], s['result']), ('AB', '未中'))
        s['probs'] = {'A': 30, 'B': 30, 'D': 30, '其他': 10}
        skip = self.ask('另二家給的建議呢？')
        skip['probs'] = s['probs']
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ps.cmd_calib({s['id']: s, skip['id']: skip})
        self.assertIn('說了 3 次（平均 30%），實際發生 2 次', out.getvalue())
        self.assertIn('說了 1 次（平均 10%），實際發生 0 次', out.getvalue())

    def test_choice_before_question(self):
        options = {'A': '排每週一上午', 'B': '排每週二上午', 'C': '等待資料'}
        for prompt in ('A做，C是什麼？', '排每週一，這樣好嗎？', '選 A，這樣好嗎？'):
            with self.subTest(prompt=prompt):
                s = self.ask(prompt, options)
                self.assertEqual((s['answer'], s['result']), ('A', '命中'))

    def test_question_and_unmatched(self):
        for prompt in ('另二家給的建議呢？', '下一步呢?  \t', '看 https://example.org/?q=1 後再決定嗎?',
                       '看https://example.org/?q=1，好嗎?'):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.ask(prompt)['result'], '略過')
        for prompt in ('好', 'D:/x', 'ABacus', 'A+C先做', '真的可行嗎？補一下背景',
                       '看 https://example.org/?q=1', '看 https://example.org/path?  ',
                       '第一階段已完成，第二階段進行中'):
            with self.subTest(prompt=prompt):
                s = self.ask(prompt)
                self.assertEqual((s['answer'], s['result']), (None, '文字'))

    def test_multi_rejects_lowercase_and_english_suffixes(self):
        options = {'A': '現在看', 'B': '延後看', 'C': '等待資料', 'D': '取消'}
        for prompt in ('add 一個欄位', 'bad 狀況', 'db 連線', 'cd 資料夾', 'ab做',
                       'ADD', 'CAB', 'DB連線', 'ABacus'):
            with self.subTest(prompt=prompt):
                s = self.ask(prompt, options)
                self.assertEqual((s['answer'], s['result']), (None, '文字'))

        self.assertNotEqual(ps.adjudicate('A+Bad', options)[0], '多選')
        self.assertEqual(ps.adjudicate('D+B', options), ('多選', 'BD'))
        self.assertEqual(ps.adjudicate('A+B+C', options), ('多選', 'ABC'))

    def test_read_only_rejudge(self):
        cases = [('文字', '現在看', 'A', '命中'), ('文字', 'AB做，C是什麼？', 'AB', '命中'),
                 ('文字', '另二家給的建議呢？', None, '略過'), ('文字', '好', None, '文字'),
                 ('略過', '方案 B', 'B', '未中')]
        ids = []
        for old_result, quote, _, _ in cases:
            s = ps.seal('怎麼做？', self.options, 'A')
            ids.append(s['id'])
            ps.append(dict(kind='settle', id=s['id'], quote=quote, answer=None, result=old_result))
        current_skip = self.ask('另二家給的建議呢？')
        before = hashlib.sha256(ps.STORE.read_bytes()).hexdigest()
        rejudged = []
        state = ps.state(rejudged)
        for sid, (_, _, answer, result) in zip(ids, cases):
            self.assertEqual((state[sid]['answer'], state[sid]['result']), (answer, result))
        self.assertEqual([entry[0] for entry in rejudged], ids)
        self.assertEqual(rejudged[-1], (ids[-1], '方案 B', '字母', 'B'))
        self.assertEqual(state[current_skip['id']]['result'], '略過')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ps.cmd_report()
        self.assertIn('重判：舊文字／略過→字母 2、→多選 1、→略過 1、→文字 1', out.getvalue())
        self.assertEqual(hashlib.sha256(ps.STORE.read_bytes()).hexdigest(), before)


class AskStatsTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix='pseal_stats_')
        self.addCleanup(work.cleanup)
        self.store = Path(work.name) / 'stats.jsonl'
        self.env = dict(env, PSEAL_STORE=str(self.store),
                        PSEAL_CONFIG=str(self.store.with_suffix('.config')),
                        PSEAL_ERRDIR=str(self.store.parent / 'err'))
        self.today = ps.now()

    def cli(self, *args, event=None):
        return subprocess.run([sys.executable, '-X', 'utf8', str(SCRIPT), *args],
                              input=None if event is None else json.dumps(event).encode(),
                              capture_output=True, env=self.env, timeout=10, check=True)

    def test_ask_stats_uses_existing_settle_results_and_does_not_write(self):
        with patch.object(ps, 'STORE', self.store):
            cases = [(0, 'wrap_up', 'A'), (0, 'wrap_up', 'A+B'), (0, 'wrap_up', '改走另一條路'),
                     (0, 'wrap_up', '還有別的嗎？'), (0, 'wrap_up', '你決定'), (0, 'wrap_up', None),
                     (1, 'wrap_up', '昨日另有想法'), (6, 'wrap_up', 'B'), (7, 'wrap_up', '另一條路'),
                     (-1, 'wrap_up', None), (0, 'text', '不在選項裡')]
            for i, (age, source, reply) in enumerate(cases):
                stamp = self.today - ps.timedelta(days=age)
                with patch.object(ps, 'now', return_value=stamp):
                    ps.seal('怎麼做？', {'A': '先做測試', 'B': '先做資料'}, 'A',
                            source=source, session=str(i))
                    if reply:
                        ps.hook_prompt({'session_id': str(i), 'prompt': reply})
            # 舊版「文字」依現行規則重判為字母，不應加進分子。
            entry = ps.seal('怎麼做？', {'A': '先做測試', 'B': '先做資料'}, 'A', source='wrap_up')
            ps.append(dict(kind='settle', id=entry['id'], answer=None, result='文字', quote='先做測試'))
            entry = ps.seal('怎麼做？', {'A': '先做測試', 'B': '先做資料'}, 'A', source='wrap_up')
            ps.append(dict(kind='supersede', id=entry['id']))
        before = self.store.read_bytes()
        today = self.today.date()
        output = self.cli('ask-stats').stdout.decode('utf-8')
        self.assertEqual(output.splitlines(), [
            '日期\twrap_up 封存\t已 settle\t非選項回覆比例',
            f'{today - ps.timedelta(days=6)}\t1\t1\t0/1（0.0%）',
            f'{today - ps.timedelta(days=1)}\t1\t1\t1/1（100.0%）',
            f'{today}\t8\t6\t1/6（16.7%）',
            '合計\t10\t8\t2/8（25.0%）',
        ])
        self.assertEqual(self.cli('ask-stats', '--days', '1').stdout.decode('utf-8').splitlines()[-1],
                         '合計\t8\t6\t1/6（16.7%）')
        self.assertEqual(self.store.read_bytes(), before)

    def test_ask_stats_empty(self):
        self.assertEqual(self.cli('ask-stats').stdout.decode('utf-8').splitlines()[-1],
                         '合計\t0\t0\t—')
        self.assertFalse(self.store.exists())

    def test_nudge_contains_counter_and_hook_stays_ascii(self):
        result = self.cli('hook', 'post', event=post)
        ctx = json.loads(result.stdout.decode('ascii'))['hookSpecificOutput']['additionalContext']
        expected = ('每個選項下面寫一行「反證：」（本輪讀到最不利它的一件事＋出處，'
                    '沒有就寫「反證：本輪沒讀到」）；原題外的新方向不放進選項。')
        with patch.object(ps, 'CONFIG', self.store.with_suffix('.config')):
            self.assertEqual(ps.role_nudge(post['tool_input']['ask']).splitlines()[1], expected)
        self.assertEqual(ctx.splitlines()[1], expected)


if __name__ == '__main__':
    unittest.main()
