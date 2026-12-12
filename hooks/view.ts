// One read-only picture of a run, derived from the two files sindri writes.
//
// This mirrors src/sindri/core/view.py: same fields, same arithmetic, same
// text. Both are tested against tests/fixtures/run_view/ (here through the
// generated hooks/testdata.ts), so a change on one side fails the other's test.
//
// Pure: no `$`, no clock. Everything outside comes in as an argument.

import type { RowStatus, RunView, ViewRow } from '../types'

export const CURRENT = '.sindri/current'
export const STATE_PATH = `${CURRENT}/sindri.md`
export const LOG_PATH = `${CURRENT}/sindri.jsonl`
export const LOCK_PATH = `${CURRENT}/RUNNING`
export const HALT_PATH = `${CURRENT}/HALT`

const DELIM = '---\n'

// Round half up, spelled out: the Python side does the identical arithmetic.
function roundHalfUp(value: number, digits: number): number {
  const scale = 10 ** digits

  return Math.floor(value * scale + 0.5) / scale
}

function isInt(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value)
}

function isNum(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function parseState(text: string): any {
  if (!text.startsWith(DELIM)) return undefined
  const end = text.indexOf(DELIM, DELIM.length)
  if (end < 0) return undefined
  try {
    return JSON.parse(text.slice(DELIM.length, end))
  } catch {
    return undefined
  }
}

// The backend writes times with microseconds; keep the three digits every
// JavaScript engine reads.
function parseTime(iso: unknown): number {
  return Date.parse(String(iso).replace(/(\.\d{3})\d+/, '$1'))
}

function seconds(fromIso: unknown, nowMs: number): number {
  const from = parseTime(fromIso)

  return Number.isFinite(from) ? Math.max(0, Math.trunc((nowMs - from) / 1000)) : 0
}

// A lock is good for twice the time one experiment may take (core/lock.py).
const STALE_AGE_MULTIPLIER = 2
const DEFAULT_TIMEOUT_SECONDS = 1800

// Whether a driver holds the run, by the lock's own rule: its age. A lock left
// behind by a killed driver stops counting when another driver would take it.
function isLockLive(lockText: string | undefined, state: any, nowMs: number): boolean {
  if (lockText === undefined) return false
  let startedAt: number
  try {
    startedAt = parseTime(JSON.parse(lockText).started_at)
  } catch {
    return false
  }
  if (!Number.isFinite(startedAt)) return false
  const timeout = isNum(state.guardrails?.timeout_per_experiment_seconds)
    ? state.guardrails.timeout_per_experiment_seconds
    : DEFAULT_TIMEOUT_SECONDS
  const age = (nowMs - startedAt) / 1000

  // A negative age is a clock that stepped back: the holder is recent.
  return age < STALE_AGE_MULTIPLIER * timeout
}

/** The run as a display needs it, or undefined when the state file is unreadable. */
export function buildView(
  stateText: string,
  logText: string,
  nowMs: number,
  /** The text of the driver's lock file, or undefined when there is none. */
  lockText: string | undefined,
): RunView | undefined {
  const state = parseState(stateText)
  if (state === undefined || !Array.isArray(state.pool)) return undefined
  const isLockHeld = isLockLive(lockText, state, nowMs)

  const baseline: number = state.baseline.value
  const current: number = isNum(state.current_best) ? state.current_best : baseline
  const deltaPct = baseline ? ((current - baseline) / baseline) * 100 : 0
  const toward = state.goal.direction === 'reduce' ? -deltaPct : deltaPct
  const progress = Math.min(1, Math.max(0, toward / state.goal.target_pct))

  const experiments = new Map<number, any>()
  const cost = new Map<number, number>()
  const turns = new Map<number, number>()
  const dispatchedAt = new Map<number, unknown>()
  let inFlight: number | undefined
  let terminated: any

  for (const line of logText.split('\n')) {
    if (line.trim() === '') continue
    let rec: any
    try {
      rec = JSON.parse(line)
    } catch {
      continue // a torn line from a crash; the Python reader skips it too
    }
    if (rec === null || typeof rec !== 'object') continue
    if (rec.type === 'experiment' && isInt(rec.id)) {
      experiments.set(rec.id, rec)
      if (inFlight === rec.id) inFlight = undefined
    } else if (rec.type === 'terminated') {
      terminated = rec
      inFlight = undefined
    } else if (rec.type === 'event') {
      const details = rec.details ?? {}
      const id = details.candidate_id
      if (!isInt(id)) continue
      if (rec.event === 'candidate_dispatched') {
        inFlight = id
        dispatchedAt.set(id, rec.ts)
      } else if (rec.event === 'candidate_returned') {
        if (isNum(details.cost_usd)) cost.set(id, (cost.get(id) ?? 0) + details.cost_usd)
        if (isInt(details.num_turns)) turns.set(id, (turns.get(id) ?? 0) + details.num_turns)
      }
    }
  }

  // A dispatch with no result only means "running" while the tick lock is held;
  // without it the driver is gone and the candidate is simply still pending.
  const runningId = isLockHeld && terminated === undefined ? inFlight : undefined

  const rows: ViewRow[] = state.pool.map((cand: any): ViewRow => {
    const exp = experiments.get(cand.id)
    const spent = cost.get(cand.id)
    const isRunning = cand.id === runningId && cand.status === 'pending'

    return {
      id: cand.id,
      name: String(cand.name),
      status: isRunning ? 'running' : (cand.status as RowStatus),
      result: exp ? String(exp.status) : null,
      before: exp ? exp.metric_before : null,
      after: exp ? exp.metric_after : null,
      cost_usd: spent === undefined ? null : roundHalfUp(spent, 2),
      turns: turns.get(cand.id) ?? null,
      running_seconds: isRunning ? seconds(dispatchedAt.get(cand.id), nowMs) : null,
    }
  })

  const count = (...statuses: RowStatus[]) =>
    rows.filter(row => statuses.includes(row.status)).length
  let total = 0
  for (const spent of cost.values()) total += spent

  return {
    run_id: String(state.run_id ?? ''),
    goal: `${state.goal.direction} ${state.goal.metric_name} by ${signedPct(state.goal.target_pct).slice(1)}`,
    metric: state.goal.metric_name,
    direction: state.goal.direction,
    target_pct: state.goal.target_pct,
    branch: state.branch,
    baseline,
    current,
    delta_pct: roundHalfUp(deltaPct, 2),
    progress: roundHalfUp(progress, 4),
    // The driver holds the lock from before an experiment until after it has
    // re-measured and committed: held is running, with or without a row in flight.
    state: terminated !== undefined ? 'finished' : isLockHeld ? 'running' : 'idle',
    reason: terminated !== undefined ? String(terminated.reason) : null,
    elapsed_seconds:
      terminated !== undefined
        ? terminated.wall_clock_seconds
        : seconds(state.started_at, nowMs),
    kept: count('kept'),
    reverted: count('reverted'),
    errored: count('errored', 'check_failed'),
    pending: count('pending', 'running'),
    cost_usd: roundHalfUp(total, 2),
    rows,
  }
}

// ---- text (the same strings src/sindri/core/view.py prints) ----

const MARK: Record<RowStatus, string> = {
  kept: '✔',
  reverted: '✗',
  errored: '!',
  check_failed: '!',
  running: '▶',
  pending: '·',
}

/** `1,234,567`, `40`, `12.5`: never scientific notation, at most 2 decimals. */
export function num(value: number): string {
  const rounded = roundHalfUp(value, 2)
  const [whole = '0', frac = ''] = Math.abs(rounded).toFixed(2).split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const rest = frac.replace(/0+$/, '')

  return `${rounded < 0 ? '-' : ''}${grouped}${rest === '' ? '' : `.${rest}`}`
}

/** `−20%`, `+3.5%`, `0%`: a real minus sign, one decimal at most. */
export function signedPct(value: number): string {
  const shown = roundHalfUp(Math.abs(value), 1).toFixed(1).replace(/\.0$/, '')
  if (shown === '0') return '0%'

  return `${value < 0 ? '−' : '+'}${shown}%`
}

/** `0:24`, `12:05`, `1:02:03`. */
export function clock(totalSeconds: number): string {
  const all = Math.max(0, Math.trunc(totalSeconds))
  const hours = Math.floor(all / 3600)
  const minutes = Math.floor((all % 3600) / 60)
  const two = (n: number) => String(n).padStart(2, '0')

  return hours > 0
    ? `${hours}:${two(minutes)}:${two(all % 60)}`
    : `${minutes}:${two(all % 60)}`
}

export function bar(progress: number, cells = 20): string {
  const filled = Math.round(Math.min(1, Math.max(0, progress)) * cells)

  return '█'.repeat(filled) + '░'.repeat(cells - filled)
}

function target(view: RunView): string {
  return signedPct(view.direction === 'reduce' ? -view.target_pct : view.target_pct)
}

export function summary(view: RunView): string {
  const lead =
    view.state === 'running'
      ? 'running'
      : view.state === 'idle'
        ? 'paused'
        : `finished (${view.reason})`
  const parts = [
    lead,
    clock(view.elapsed_seconds),
    `${view.kept} kept`,
    `${view.reverted} reverted`,
  ]
  if (view.errored > 0) parts.push(`${view.errored} errored`)
  if (view.pending > 0) parts.push(`${view.pending} pending`)
  if (view.cost_usd > 0) parts.push(`$${view.cost_usd.toFixed(2)}`)

  return parts.join(' · ')
}

export function outcome(row: ViewRow): string {
  if (row.status === 'running') return `running ${clock(row.running_seconds ?? 0)}`
  if (row.status === 'pending') return ''
  const parts: string[] = []
  if (row.before !== null && row.after !== null) {
    parts.push(`${num(row.before)} → ${num(row.after)}`)
  }
  parts.push(row.status === 'check_failed' ? 'checks failed' : row.status)
  if (row.cost_usd !== null) parts.push(`$${row.cost_usd.toFixed(2)}`)

  return parts.join(' · ')
}

// ---- what the pane, the status line and the toasts say ----

export type Tone = 'plain' | 'dim' | 'good' | 'bad' | 'active' | 'strong'
export type Line = { key: string; text: string; tone: Tone }

function clip(text: string, width: number): string {
  const chars = Array.from(text)

  return chars.length <= width ? text : `${chars.slice(0, Math.max(1, width - 1)).join('')}…`
}

const TONE: Record<RowStatus, Tone> = {
  kept: 'good',
  reverted: 'dim',
  errored: 'bad',
  check_failed: 'bad',
  running: 'active',
  pending: 'dim',
}

/**
 * The pane's body, fitted to the room it was given: two lines a candidate while
 * they fit, one line each when they do not, and a window around the running
 * candidate when even that is too many.
 */
// Breaks `a · b · c` at its dots so no line is wider than the pane. A pane
// that left the wrapping to the terminal could not count its own rows.
function wrapAtDots(text: string, width: number): string[] {
  const lines: string[] = []
  let line = ''
  for (const part of text.split(' · ')) {
    const joined = line === '' ? part : `${line} · ${part}`
    if (line !== '' && Array.from(joined).length > width) {
      lines.push(line)
      line = part
    } else {
      line = joined
    }
  }
  if (line !== '') lines.push(line)

  return lines.map(each => clip(each, width))
}

export function paneLines(view: RunView, columns: number, rows: number): Line[] {
  const width = Math.max(24, columns)
  const cells = Math.max(8, Math.min(20, width - 18))
  const head: Line[] = [
    { key: 'goal', text: clip(view.goal, width), tone: 'strong' },
    {
      key: 'metric',
      text: clip(`${num(view.baseline)} → ${num(view.current)} ${view.metric}`, width),
      tone: 'plain',
    },
    {
      key: 'bar',
      text: `${bar(view.progress, cells)} ${signedPct(view.delta_pct)} of ${target(view)}`,
      tone: view.progress >= 1 ? 'good' : 'plain',
    },
    ...wrapAtDots(summary(view), width).map(
      (text, i): Line => ({ key: `summary-${i}`, text, tone: 'dim' }),
    ),
    { key: 'gap', text: '', tone: 'plain' },
  ]

  const room = Math.max(3, rows - head.length - 2) // two rows kept for the buttons
  const isTwoLine =
    view.rows.reduce((n, row) => n + (outcome(row) === '' ? 1 : 2), 0) <= room

  let shown = view.rows
  let before = 0
  let after = 0
  if (!isTwoLine && view.rows.length > room) {
    const focus = Math.max(
      0,
      view.rows.findIndex(row => row.status === 'running' || row.status === 'pending'),
    )
    const size = Math.max(1, room - 2)
    // Keep the one before it in sight when there is room for two.
    const lead = size > 1 ? 1 : 0
    const start = Math.max(0, Math.min(focus - lead, view.rows.length - size))
    shown = view.rows.slice(start, start + size)
    before = start
    after = view.rows.length - start - shown.length
  }

  const body: Line[] = []
  if (before > 0) body.push({ key: 'earlier', text: `… ${before} earlier`, tone: 'dim' })
  for (const row of shown) {
    const title = `${MARK[row.status]} ${row.id} ${row.name}`
    const what = outcome(row)
    if (isTwoLine) {
      body.push({ key: `row-${row.id}`, text: clip(title, width), tone: TONE[row.status] })
      if (what !== '') {
        body.push({ key: `out-${row.id}`, text: clip(`    ${what}`, width), tone: 'dim' })
      }
    } else {
      const word = row.status === 'check_failed' ? 'checks failed' : row.status
      const tail = row.status === 'pending' ? '' : `  ${row.status === 'running' ? what : word}`
      body.push({
        key: `row-${row.id}`,
        text: `${clip(title, Math.max(8, width - Array.from(tail).length))}${tail}`,
        tone: TONE[row.status],
      })
    }
  }
  if (after > 0) body.push({ key: 'later', text: `… ${after} more`, tone: 'dim' })

  return [...head, ...body]
}

/** The one line under the prompt. */
export function statusLine(view: RunView): string {
  const change = `${signedPct(view.delta_pct)} of ${target(view)}`
  const cost = view.cost_usd > 0 ? ` · $${view.cost_usd.toFixed(2)}` : ''
  const total = view.rows.length
  if (view.state === 'finished') {
    return `sindri ✔ ${view.reason} · ${change} · ${view.kept} kept${cost}`
  }
  if (view.state === 'running') {
    const at = view.rows.findIndex(row => row.status === 'running') + 1
    // Between experiments nothing is in flight: say how many are done.
    const where = at > 0 ? `${at}/${total}` : `${total - view.pending}/${total} done`

    return `sindri ▶ ${where} · ${change}${cost}`
  }

  return `sindri ⏸ ${total - view.pending}/${total} done · ${change}${cost}`
}

export type Change =
  | { kind: 'experiment'; row: ViewRow }
  | { kind: 'finished'; view: RunView }

/** What happened between two looks at the same run. Nothing across runs. */
export function changes(before: RunView | null, after: RunView): Change[] {
  if (before === null || before.run_id !== after.run_id) return []
  const was = new Map(before.rows.map(row => [row.id, row.status]))
  const out: Change[] = []
  for (const row of after.rows) {
    const old = was.get(row.id)
    const isDone = row.status !== 'pending' && row.status !== 'running'
    if (isDone && (old === 'pending' || old === 'running')) out.push({ kind: 'experiment', row })
  }
  if (before.state !== 'finished' && after.state === 'finished') {
    out.push({ kind: 'finished', view: after })
  }

  return out
}

export function toastFor(change: Change): string {
  if (change.kind === 'finished') {
    const { view } = change

    return `run finished (${view.reason}): ${signedPct(view.delta_pct)} of ${target(view)}, ${view.kept} kept`
  }
  const { row } = change
  const what = row.status === 'check_failed' ? 'checks failed' : row.status
  const moved =
    row.before !== null && row.after !== null ? ` · ${num(row.before)} → ${num(row.after)}` : ''

  return `${what}: ${row.name}${moved}`
}
