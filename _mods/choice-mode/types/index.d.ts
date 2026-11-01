export type ChoiceState = { on: boolean }

declare module 'claude-code' {
  interface PluginState {
    'choice-mode': { state: ChoiceState }
  }
}
