# GPT 外派執行

透過 Pi 的 openai-codex 登入將任務交給 GPT，可選純文字、唯讀、網頁或程式工作區模式。

## 前提

Node.js 20 以上。先執行 `npx @agegr/pi-web@latest`，在 Pi 裡用 `/login` 登入 ChatGPT 訂閱。預設從 Windows 的 npx 快取找 Pi；也可將 `GPT_PI_CLI` 設為 Pi CLI 的檔案路徑。

## 執行

```bash
node gpt-delegate.mjs --tier sol --task task.txt --out result.txt
node gpt-delegate.mjs --tier terra --task task.txt --tools code --copy input.txt --out result.txt
```

`--tools read` 需搭配 `--allow`；`--tools web` 可用 `--web-allow` 限制網域。額度閘可用 `--force` 略過。完整選項見程式開頭註解。

## 安全與驗證

code 模式的攔截是防誤操作，**不是安全沙箱**：執行的程式仍可能越界。輸出一律當 B 級參考，須自行查證；唯讀模式是指示加事後稽核，不是強制隔離。

```bash
node --test gpt-delegate.test.mjs
```

作者在 Windows 實跑；macOS/Linux 未驗。
