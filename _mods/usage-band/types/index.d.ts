export type Snap = {
  usd: number | null
  input: number
  cache: number
  output: number
  ctx: number | null
  limits: { name: string; pct: number; reset: string }[]
}

export type Gpt = {
  plan: string
  limits: { name: string; pct: number; reset: string }[]
} | { error: string }

export type AgyBucket = { window: string; remaining: number; reset: string }
export type AgyGroup = { name: string; buckets: AgyBucket[] }
export type Agy = { groups: AgyGroup[] } | { error: string; blocked?: boolean }

declare module 'claude-code' {
  interface PluginState {
    'usage-band': { snap: Snap | null; gpt: Gpt | null; agy: Agy | null }
  }
}
