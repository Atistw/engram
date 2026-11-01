export type Ping = { at: number; cacheRead: number; isOk: boolean; note: string }

declare module 'claude-code' {
  interface PluginState {
    'cache-keepalive': {
      // 主對話最後一次送出請求（turn 結束或保活成功）的時間
      lastActivityAt: number | null
      // 詢問中：到這個時間沒按就自動保活
      askUntil: number | null
      // 這個對話拒絕過就不再發動
      isDeclined: boolean
      lastPing: Ping | null
      // 計時器最近一次跳動時間，與最近一次略過的原因（/keepalive status 顯示）
      tickAt: number | null
      tickNote: string | null
    }
  }
}
