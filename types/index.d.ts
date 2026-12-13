// The run pane's state contract: what hooks/register.tsx keeps in `$.state`.
// The shape of RunView mirrors src/sindri/core/view.py (RunView); both are held
// to tests/fixtures/run_view/expected.json.

export type RowStatus =
  | 'pending'
  | 'running'
  | 'kept'
  | 'reverted'
  | 'errored'
  | 'check_failed'

export type ViewRow = {
  id: number
  name: string
  status: RowStatus
  result: string | null
  before: number | null
  after: number | null
  cost_usd: number | null
  turns: number | null
  running_seconds: number | null
}

export type RunView = {
  run_id: string
  goal: string
  metric: string
  direction: 'reduce' | 'increase'
  target_pct: number
  branch: string
  baseline: number
  current: number
  delta_pct: number
  progress: number
  state: 'running' | 'idle' | 'finished'
  reason: string | null
  elapsed_seconds: number
  kept: number
  reverted: number
  errored: number
  pending: number
  cost_usd: number
  rows: ViewRow[]
}

// `isHalting`: the stop file is in place and the driver has not acted on it yet.
export type RunState = {
  view: RunView | null
  isHalting: boolean
  /** The run the pane was last opened for; it opens by itself once a run. */
  openedFor: string | null
}

declare module 'claude-code' {
  interface PluginState {
    sindri: { run: Shaped<RunState> }
  }
}
