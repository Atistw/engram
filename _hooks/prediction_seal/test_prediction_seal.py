"""prediction_seal 測試：全部用暫存目錄與自造的封存資料，不碰你的真實 seals.jsonl、不寫 ~/.claude。

執行（在任何目錄都可以）：python -I -X utf8 _hooks/prediction_seal/test_prediction_seal.py
最後一行印「通過數/總數 PASS」。
"""
import contextlib, importlib, io, json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "prediction_seal.py"
tmp = Path(tempfile.mkdtemp(prefix="pseal_"))
STORE, ERR = tmp / "seals.jsonl", tmp / "err"
CFG = tmp / "cfg.json"  # 預設不存在＝show
base = {k: v for k, v in os.environ.items() if k not in ("ENGRAM_VAULT", "PSEAL_STORE", "PSEAL_ERRDIR", "PSEAL_CONFIG")}
env = dict(base, PSEAL_STORE=str(STORE), PSEAL_ERRDIR=str(ERR), PSEAL_CONFIG=str(CFG), PYTHONUTF8="1")
results = []


def run(args, stdin=None, e=None):
    p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT)] + args, input=stdin, capture_output=True, env=e or env)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"))


# 0 自造一份封存資料當 fixture（取代真實資料）：命中、分歧、文字回覆、守門題各一
FIX = tmp / "fixture.jsonl"
envf = dict(env, PSEAL_STORE=str(FIX), PSEAL_ERRDIR=str(tmp / "errf"))
def fseal(q, rec, *extra):
    return run(["seal", "--q", q, "--opt", "A=甲", "--opt", "B=乙", "--rec", rec, *extra], e=envf)[1].strip()
i1 = fseal("要先寫週報還是先回信？", "A"); run(["settle", "--id", i1, "--answer", "A"], e=envf)
i2 = fseal("這個工具值得導入嗎？", "A"); run(["settle", "--id", i2, "--answer", "B"], e=envf)
i3 = fseal("報告要分兩份嗎？", "B"); run(["settle", "--id", i3, "--quote", "我有別的想法"], e=envf)
fseal("〔守門〕要不要答應這個對外承諾？", "A", "--role", "守門")
REAL = FIX

# 1 fixture 複本 verify
shutil.copy(REAL, STORE)
rc, out, _ = run(["verify"]); check("1 fixture 雜湊鏈完整", rc == 0 and "完整" in out, out)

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
          f"import subprocess,sys\nfor _ in range(15): subprocess.run([sys.executable,'-X','utf8',r'{SCRIPT}','seal','--q','併發？','--opt','A=a','--opt','B=b','--rec','A'])"],
          env=env2) for _ in range(2)]
[p.wait() for p in procs]
rows = [json.loads(l) for l in STORE2.read_text(encoding="utf-8").splitlines() if l.strip()]
prevs = [r["prev"] for r in rows]
check("3a 併發 30 筆都寫入", len(rows) == 30, len(rows))
check("3b prev 無重複", len(prevs) == len(set(prevs)), len(prevs) - len(set(prevs)))
rc, out, _ = run(["verify"], e=env2)
check("3c 併發後雜湊鏈完整", rc == 0, out)
check("3d 鎖檔已清", not (tmp / "c.jsonl.lock").exists())

# 4 文字選擇題解析
sys.path.insert(0, str(SCRIPT.parent))
os.environ.pop("ENGRAM_VAULT", None)
os.environ.update(PSEAL_STORE=str(tmp / "p.jsonl"), PSEAL_ERRDIR=str(ERR), PSEAL_CONFIG=str(CFG))
ps = importlib.import_module("prediction_seal")
msg = ("**下一步選項**\n\n- A（推薦）：先修封存的三個問題，再重跑審查。理由是地基。\n"
       "- B：直接重跑審查，封存另案修。\n\n最強反對理由：會斷資料。\n")
r = ps.parse_text_question(msg)
check("4a 「A（推薦）：」格式抓得到", r is not None and r[2] == "A" and set(r[1]) == {"A", "B"}, r)
r2 = ps.parse_text_question("- **A（推薦）**：甲\n- **B**：乙\n")
check("4b 粗體加括號也抓得到", r2 is not None and r2[2] == "A", r2)
r3 = ps.parse_text_question("- A：甲（推薦）\n- B：乙\n")
check("4c 推薦寫在選項後也可用", r3 is not None and r3[2] == "A", r3)
check("4d 一般段落不誤判", ps.parse_text_question("A：這是說明\n沒有第二個選項") is None)

# 5 Stop hook：wrap_up 封存被文字版取代、問句沿用 ask、猜測補記、systemMessage 顯示錯誤一次
STORE3 = tmp / "h.jsonl"; ERR3 = tmp / "err3"; ERR3.mkdir()
(ERR3 / f"prediction_seal_{ps.now():%Y-%m-%d}.txt").write_text("2026-01-01T00:00:00+08:00\tprompt\tJSONDecodeError: test\n", encoding="utf-8")
env3 = dict(env, PSEAL_STORE=str(STORE3), PSEAL_ERRDIR=str(ERR3))
post = {"session_id": "S1", "tool_input": {"ask": "〔守門〕下一步先做哪個？", "actions": [{"label": "A 先修", "message": "A：先修"}, {"label": "B 直接寫", "message": "B：直接寫"}]}}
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
check("5c 問句沿用 ask、角色為守門", tseal["question"].startswith("〔守門〕") and tseal["role"] == "守門", tseal["question"])
check("5d 猜測補記 B", any(r["kind"] == "guess" and r["guess"] == "B" for r in rows), kinds)
sm = json.loads(out)["systemMessage"] if out.strip() else ""
check("5e systemMessage 顯示未看過的錯誤、輸出純 ASCII", "1 筆錯誤" in sm, out)
p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "stop"], input=json.dumps(stop).encode(), capture_output=True, env=env3)
check("5f 同一筆錯誤不重複顯示、同題不重封", p.stdout.strip() == b"" and [json.loads(l)["kind"] for l in STORE3.read_text(encoding="utf-8").splitlines()].count("seal") == 2, p.stdout)

# 6 一步出錯不拖累其他步
ps.STORE = tmp / "iso.jsonl"; ps.ERRDIR = tmp / "err6"; ps.SHOWN = ps.ERRDIR / "shown.txt"
ps.seal("要先做哪個？", {"A": "a", "B": "b"}, "A", source="wrap_up", session="S2")
orig = ps.stop_seal_text
ps.stop_seal_text = lambda t, s: (_ for _ in ()).throw(RuntimeError("boom"))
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

# 8 壞行留著不修：只警告一次，不每輪重記
STORE8, ERR8 = tmp / "n.jsonl", tmp / "err8"
shutil.copy(REAL, STORE8)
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
r = ask_and_answer("D:/data/x.md 這個檔看一下")
check("9b 「D:/路徑」不當成 D", r["kind"] == "settle" and r["answer"] is None, r)
r = ask_and_answer("B")
check("9c 單一字母照舊", r["answer"] == "B", r)

# 10 機率、沒找到反對理由、文字回覆、雜訊
reply = ("這份提案要改哪幾件？\n"
         "- **A 三件一起改（約 70%）（推薦）**：一次測完。\n"
         "- **B 只改反對理由（約 10%）**\n"
         "- **其他（約 20%）**：照最近的紀錄，你常會再追問。\n")
p10 = ps.parse_probs(reply, {"A": "a", "B": "b"})
check("10a 選項行與「其他」的機率都讀到", p10 == {"A": 70, "B": 10, "其他": 20}, p10)
p10b = ps.parse_probs("說明文字\n<!-- 猜你選 A=60 B=15 其他=25 -->", {"A": "a", "B": "b"})
check("10b 隱藏模式讀 HTML 註解", p10b == {"A": 60, "B": 15, "其他": 25}, p10b)
check("10c 題目沒有的字母不收、少於兩個不算", ps.parse_probs("- C 甲（約 50%）\n- A 乙（約 50%）", {"A": "a", "B": "b"}) is None)

ps.STORE = tmp / "p10.jsonl"; ps.ERRDIR = tmp / "err10"; ps.SHOWN = ps.ERRDIR / "shown.txt"; ps.CONFIG = tmp / "cfg10.json"
def stop_with(text, sess):
    t = tmp / f"t_{sess}.jsonl"
    t.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}) + "\n", encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        ps.hook_stop({"session_id": sess, "transcript_path": str(t)})
    return [r for r in ps.load() if r.get("id") == ps.latest_open(sess)["id"]] if ps.latest_open(sess) else []
ps.seal("下一步？", {"A": "A 甲", "B": "B 乙"}, "A", source="wrap_up", session="P1")
rs = stop_with(reply + "\n最強反對理由：沒找到會改變選擇的理由\n", "P1")
kinds = [r["kind"] for r in rs]
check("10d Stop 記下機率", any(r["kind"] == "probs" and r["probs"]["A"] == 70 for r in rs), kinds)
check("10e 寫「沒找到」：記 noobj、不記 lint", "noobj" in kinds and "lint" not in kinds, kinds)
ps.CONFIG.write_text('{"probs": "off"}', encoding="utf-8")
ps.seal("再一題？", {"A": "A 甲", "B": "B 乙"}, "A", source="wrap_up", session="P2")
check("10f 開關 off 不記機率", not any(r["kind"] == "probs" for r in stop_with(reply, "P2")))
check("10g 開關 off 不提醒機率", "約 N%" not in ps.role_nudge("題？"))
ps.CONFIG.write_text('{"probs": "hidden"}', encoding="utf-8")
check("10h 開關 hidden 提醒寫註解", "<!-- 猜你選" in ps.role_nudge("題？"))
ps.CONFIG.unlink()
nud = ps.role_nudge("題？")
check("10i 預設 show：提醒機率與不要湊", "約 N%" in nud and "不要湊" in nud, nud)

r = ask_and_answer("方案 B")
check("10j 「方案 B」記成 B", r["answer"] == "B", r)
r = ask_and_answer("你這方案過得了審查？")
check("10k 文字回覆記「文字」", r["kind"] == "settle" and r["result"] == "文字", r)
subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "post"], input=json.dumps(dict(post, session_id="Q")).encode(), capture_output=True, env=env9)
for noise in ("<system-reminder>\nThe session finished</system-reminder>", "Another Claude session sent a message:\n<agent-message>"):
    subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "hook", "prompt"], input=json.dumps({"session_id": "Q", "prompt": noise}).encode(), capture_output=True, env=env9)
last = [json.loads(l) for l in STORE9.read_text(encoding="utf-8").splitlines()][-1]
check("10l 系統訊息、其他 session 訊息不對帳", last["kind"] == "seal", last["kind"])

# 10m 報表：準度與「沒選列出的選項」都列得出來
ps.settle(ps.latest_open("P1")["id"], None, quote="我有別的想法")
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    ps.cmd_report()
rep = buf.getvalue()
check("10m 報表列準度與文字回覆", "機率準度" in rep and "沒選列出的選項" in rep and "寫沒找到 1 題" in rep, rep)
rc, out, _ = run(["report"], e=dict(env, PSEAL_STORE=str(REAL)))
check("10n fixture 報表不當掉、列文字回覆", rc == 0 and "文字回覆 1" in out, out[-300:])

# 11 一般與守門、代做
ps.STORE = tmp / "p11.jsonl"
r11 = ps.seal("要先修分類嗎？", {"A": "A 修", "B": "B 不修"}, "A", source="wrap_up", session="M1")
check("11a 沒標角色記「一般」", r11["role"] == "一般", r11["role"])
nud = ps.role_nudge("要先修分類嗎？")
check("11b 一般題不提守門", "守門" not in nud and "不要湊" in nud, nud)
check("11c 守門題提醒不可代做", "不可代做" in ps.role_nudge("〔守門〕要不要換人？"))
ps.append({"kind": "probs", "id": r11["id"], "ts": ps.now().isoformat(), "probs": {"A": 30, "B": 50, "其他": 20}})
check("11d 猜測取最高機率", ps.state()[r11["id"]]["guess"] == "B", ps.state()[r11["id"]]["guess"])
with contextlib.redirect_stdout(io.StringIO()):
    ps.hook_prompt({"session_id": "M1", "prompt": "你決定"})
s11 = ps.state()[r11["id"]]
check("11e 「你決定」記代做、答案＝猜測", s11["result"] == "代做" and s11["answer"] == "B", (s11["result"], s11["answer"]))
r12 = ps.seal("照推薦嗎？", {"A": "A 甲", "B": "B 乙"}, "A", source="wrap_up", session="M2")
with contextlib.redirect_stdout(io.StringIO()):
    ps.hook_prompt({"session_id": "M2", "prompt": "照你推薦的"})
check("11f 「照你推薦的」不算代做", ps.state()[r12["id"]]["result"] == "文字", ps.state()[r12["id"]]["result"])
env11 = dict(env, PSEAL_STORE=str(ps.STORE))
rc, out, _ = run(["override", "--id", r11["id"], "--answer", "A", "--note", "其實要 A"], e=env11)
check("11g override 記推翻", rc == 0 and ps.state()[r11["id"]].get("overridden"), out)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    ps.cmd_report()
check("11h 報表列一般題與代做推翻", "〔一般〕" in buf.getvalue() and "代做 1 題（事後推翻 1）" in buf.getvalue(), buf.getvalue())
rc, out, _ = run(["report"], e=dict(env, PSEAL_STORE=str(REAL)))
check("11i fixture：一般與守門分開列", rc == 0 and "〔一般〕" in out and "〔守門〕" in out, out[:300])

# 12 粗體短標題的選項寫法
r12m = ps.parse_text_question("要合併嗎？\n"
                              "- **A 合併，守門保留（約 60%）（推薦）**：規則變短。\n"
                              "- **B 維持原樣（約 10%）**\n"
                              "- **其他（約 30%）**\n")
check("12a 粗體短標題、冒號可省都讀得到", r12m is not None and r12m[2] == "A" and set(r12m[1]) == {"A", "B"}, r12m)
check("12b 一般粗體句子不誤判成選項", ps.parse_text_question("- **A 級素材**是一手的\n- **B 級**是整理的\n") is None)

# 13 engram 版新增：分歧清單、找庫根、人名清單自填、hide 別名
rc, out, _ = run(["split", "--min-days", "0"], e=dict(env, PSEAL_STORE=str(REAL)))
check("13a split 列出分歧與文字回覆", rc == 0 and "分歧待回驗" in out and i2 in out and "我有別的想法" in out and i1 not in out, out)
FIX2 = tmp / "fixture2.jsonl"; shutil.copy(REAL, FIX2)
envx = dict(env, PSEAL_STORE=str(FIX2))
rc, out, _ = run(["outcome", "--id", i2, "--winner", "使用者", "--note", "結果出來了"], e=envx)
rc2, out2, _ = run(["split", "--min-days", "0"], e=envx)
rc3, out3, _ = run(["report"], e=envx)
check("13b outcome 記誰對後不再列、報表算進「你對」", rc == 0 and i2 not in out2 and "事後你對 1" in out3, (out, out2, out3[:200]))
rc, out, _ = run(["split", "--min-days", "3650"], e=dict(env, PSEAL_STORE=str(REAL)))
check("13c split 天數門檻：太新的不列", rc == 0 and "：0 題" in out, out)
V = tmp / "vault"; (V / "99-memory").mkdir(parents=True); (V / "_hooks" / "prediction_seal").mkdir(parents=True)
shutil.copy(SCRIPT, V / "_hooks" / "prediction_seal" / "prediction_seal.py")
envv = {k: v for k, v in env.items() if k != "PSEAL_STORE"}
p = subprocess.run([sys.executable, "-X", "utf8", str(V / "_hooks" / "prediction_seal" / "prediction_seal.py"), "seal", "--q", "找得到庫根嗎？", "--opt", "A=a", "--opt", "B=b", "--rec", "A"], capture_output=True, env=envv)
check("13d 不設 ENGRAM_VAULT：往上找到含 99-memory 的庫根", p.returncode == 0 and (V / "99-memory" / "預測封存" / "seals.jsonl").is_file(), p.stderr.decode("utf-8", "replace"))
NV = tmp / "novault" / "x"; NV.mkdir(parents=True); shutil.copy(SCRIPT, NV / "prediction_seal.py")
envn = dict(envv, PSEAL_ERRDIR=str(tmp / "errn"))
p = subprocess.run([sys.executable, "-X", "utf8", str(NV / "prediction_seal.py"), "seal", "--q", "q？", "--opt", "A=a", "--opt", "B=b", "--rec", "A"], capture_output=True, env=envn)
found_root = any((q / "99-memory").is_dir() for q in NV.parents)
check("13e 找不到庫根：seal 明確報錯要設 ENGRAM_VAULT", found_root or (p.returncode != 0 and "ENGRAM_VAULT" in p.stderr.decode("utf-8", "replace")), p.stderr.decode("utf-8", "replace")[-200:])
p = subprocess.run([sys.executable, "-X", "utf8", str(NV / "prediction_seal.py"), "hook", "post"], input=json.dumps(post).encode(), capture_output=True, env=envn)
check("13f 找不到庫根：hook 不當掉、錯誤寫進錯誤檔", p.returncode == 0 and (found_root or any((tmp / "errn").glob("prediction_seal_*.txt"))), p.stderr)
ps.CONFIG = tmp / "cfg13.json"
check("13g 人名清單預設空：提到人名不歸人事", ps.category("王經理那件事怎麼回") == "工作")
ps.CONFIG.write_text('{"probs": "show", "people": ["王經理"]}', encoding="utf-8")
check("13h config.json 填 people 後歸人事", ps.category("王經理那件事怎麼回") == "人事")
check("13i 一般人事用語仍歸人事", ps.category("接班人選要怎麼排") == "人事")
ps.CONFIG.write_text('{"probs": "hide"}', encoding="utf-8")
check("13j hide 當 hidden 的別名", ps.probs_mode() == "hidden")
rc, out, _ = run(["verify"], e=dict(env, PSEAL_STORE=str(tmp / "none.jsonl")))
check("13k 還沒有紀錄時 verify 回 0", rc == 0 and "還沒有" in out, out)

print(f"\n{sum(o for _, o in results)}/{len(results)} PASS；暫存目錄 {tmp}")
sys.exit(0 if all(o for _, o in results) else 1)
