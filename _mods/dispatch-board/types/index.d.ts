export type Item = {
  id: string
  kind: string // 'agent:Explore'、'gpt:sol'、'agy'，預估時間依同 kind 的歷史中位數
  label: string
  startedAt: number
  endedAt?: number
  status: 'running' | 'completed' | 'failed' | 'stopped'
}

export type SessionFile = {
  session: string
  where: string
  updatedAt: number
  items: Item[]
}

export type Row = {
  session: string
  where: string
  label: string
  kind: string
  status: Item['status'] | 'stale'
  elapsedMin: number
  etaMin: number | null
  isMine: boolean
}

export type Board = { rows: Row[]; loadedAt: number; error: string }

declare module 'claude-code' {
  interface PluginState {
    'dispatch-board': { board: Shaped<Board> }
  }
}
