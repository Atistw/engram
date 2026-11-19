# Antigravity 外派執行

透過 Google Antigravity CLI（`agy`）將任務交給模型，支援純文字、檔案副本、程式及網頁模式，並保留執行紀錄與稽核回報。

## 前提

Node.js 20 以上；安裝 Antigravity CLI 並登入 Google 帳號，確保 `agy` 可執行。

## 執行

在本目錄執行：

```bash
node agy-delegate.mjs --help
node agy-delegate.mjs --task examples/rewrite-task.md --input examples/input.txt
node agy-delegate.mjs --task examples/code-task.md --input examples/code --tools code --allow-command 'node --test code/calc.test.mjs'
```

`examples/code` 刻意包含錯誤，供外派修正，不是正式函式庫。執行後檢查狀態、warnings 及完整 receipt，不能只看結束碼。

## 安全與驗證

code 模式的攔截是防誤操作，**不是安全沙箱**；輸出當 B 級參考，須自行查證。網頁內容也可能包含惡意指令。

```bash
node --test *.test.mjs
```

作者在 Windows 實跑；macOS/Linux 未驗。
