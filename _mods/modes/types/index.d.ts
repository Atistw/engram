export type Sel = { talk: string; work: string }

declare module 'claude-code' {
  interface PluginState {
    'modes': { sel: Sel }
  }
}
