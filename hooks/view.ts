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

/**
 * What the pane shows beside a candidate. The mark and the colour already say
 * kept or reverted, so the words give way to how far the metric moved.
 */
export function paneOutcome(row: ViewRow): string {
  if (row.status !== 'kept' && row.status !== 'reverted') return outcome(row)
  if (row.before === null || row.after === null) return row.status
  const moved = row.before ? ((row.after - row.before) / row.before) * 100 : 0
  const parts = [`${num(row.before)} → ${num(row.after)}`, signedPct(roundHalfUp(moved, 2)).padStart(6)]
  if (row.cost_usd !== null) parts.push(`$${row.cost_usd.toFixed(2)}`)

  return parts.join('   ')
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

export type Tone = 'plain' | 'dim' | 'good' | 'bad' | 'active' | 'strong' | 'brand'

/** A run of text in one tone. A badge is drawn as a filled label. */
export type Span = { text: string; tone: Tone; isBadge?: true }

/**
 * One piece of the pane, top to bottom. A text line has a left part and a
 * right part, pushed to the two edges; a bar is the surface's own progress
 * bar, which takes two rows (its label, then the bar).
 */
export type Line = (
  | { kind: 'text'; key: string; left: Span[]; right: Span[] }
  | { kind: 'bar'; key: string; label: string; figure: string; value: number; tone: Tone }
  | { kind: 'gap'; key: string }
) & {
  /** Drawn inside the card at the top: a rounded frame with a cell of padding. */
  isCard?: true
}

/** What the card's frame and padding take: cells across, rows down. */
export const CARD_COLUMNS = 4
export const CARD_ROWS = 2

function clip(text: string, width: number): string {
  const chars = Array.from(text)

  return chars.length <= width ? text : `${chars.slice(0, Math.max(1, width - 1)).join('')}…`
}

function size(spans: Span[]): number {
  return spans.reduce((n, span) => n + Array.from(span.text).length, 0)
}

/** The rows a line takes when drawn. */
export function lineRows(line: Line): number {
  return line.kind === 'bar' ? 2 : 1
}

/** A line as plain text: what a reader without colour gets. */
export function lineText(line: Line): string {
  if (line.kind === 'gap') return ''
  if (line.kind === 'bar') return `${line.label} ${line.figure}`
  const left = line.left.map(span => span.text).join('')
  const right = line.right.map(span => span.text).join('')

  return left !== '' && right !== '' ? `${left}  ${right}` : left + right
}

/** The cells a line needs across. */
export function lineWidth(line: Line): number {
  return Array.from(lineText(line)).length
}

const TONE: Record<RowStatus, Tone> = {
  kept: 'good',
  reverted: 'dim',
  errored: 'bad',
  check_failed: 'bad',
  running: 'active',
  pending: 'dim',
}

// How a candidate's name reads: the one in flight stands out, the ones that
// came to nothing (and the ones not tried yet) step back.
const NAME_TONE: Record<RowStatus, Tone> = {
  kept: 'plain',
  reverted: 'dim',
  errored: 'plain',
  check_failed: 'plain',
  running: 'strong',
  pending: 'dim',
}

// Past this a row's name and its outcome sit too far apart to read as one row.
const MAX_WIDTH = 96

// Left and right on one line when they fit, the right part on a line of its
// own when they do not.
function fit(key: string, left: Span[], right: Span[], width: number): Line[] {
  if (right.length === 0 || size(left) + 2 + size(right) <= width) {
    return [{ kind: 'text', key, left, right }]
  }

  return [
    { kind: 'text', key, left, right: [] },
    { kind: 'text', key: `${key}-more`, left: right, right: [] },
  ]
}

function badge(view: RunView): Span[] {
  const time: Span = { text: ` ${clock(view.elapsed_seconds)}`, tone: 'dim' }
  if (view.state === 'running') return [{ text: ' running ', tone: 'active', isBadge: true }, time]
  if (view.state === 'idle') return [{ text: ' paused ', tone: 'dim', isBadge: true }, time]
  const reason = String(view.reason ?? '').replace(/_/g, ' ')

  return [
    { text: ' finished ', tone: view.progress >= 1 ? 'good' : 'dim', isBadge: true },
    { text: ` ${reason} ·`, tone: 'dim' },
    time,
  ]
}

// `✔ 1 kept   ✗ 1 reverted   · 2 pending`, broken between counts when the pane
// is narrow, with the cost at the right edge of the last line.
function counts(view: RunView, width: number): Line[] {
  const parts: Span[] = [
    { text: `✔ ${view.kept} kept`, tone: view.kept > 0 ? 'good' : 'dim' },
    { text: `✗ ${view.reverted} reverted`, tone: 'dim' },
  ]
  if (view.errored > 0) parts.push({ text: `! ${view.errored} errored`, tone: 'bad' })
  if (view.pending > 0) parts.push({ text: `· ${view.pending} pending`, tone: 'dim' })

  const SEP = '   '
  const lines: Span[][] = [[]]
  for (const part of parts) {
    const line = lines[lines.length - 1]!
    if (line.length > 0 && size(line) + SEP.length + size([part]) > width) {
      lines.push([part])
    } else {
      if (line.length > 0) line.push({ text: SEP, tone: 'plain' })
      line.push(part)
    }
  }

  const cost: Span[] =
    view.cost_usd > 0 ? [{ text: `$${view.cost_usd.toFixed(2)}`, tone: 'dim' }] : []
  const out: Line[] = lines
    .slice(0, -1)
    .map((left, i): Line => ({ kind: 'text', key: `counts-${i}`, left, right: [] }))

  return [...out, ...fit(`counts-${lines.length - 1}`, lines[lines.length - 1]!, cost, width)]
}

/**
 * The pane, fitted to the room it was given. A candidate takes one line with
 * its outcome at the right edge when the pane is wide enough for every name;
 * else two lines while they fit; else one clipped line; and a window around
 * the running candidate when even that is too many.
 */
export function paneLines(view: RunView, columns: number, rows: number): Line[] {
  const width = Math.max(24, Math.min(columns, MAX_WIDTH))
  const figure = `${signedPct(view.delta_pct)} of ${target(view)}`
  const measure = `${num(view.baseline)} → ${num(view.current)} ${view.metric}`
  // The card: the name, the goal, the bar and the counts, in a rounded frame.
  const inner = width - CARD_COLUMNS
  const top: Line[] = [
    ...fit('title', [{ text: 'Sindri', tone: 'brand' }], badge(view), inner),
    { kind: 'text', key: 'goal', left: [{ text: clip(view.goal, inner), tone: 'strong' }], right: [] },
    {
      kind: 'bar',
      key: 'bar',
      label: clip(measure, Math.max(4, inner - Array.from(figure).length - 1)),
      figure,
      value: view.progress,
      tone: 'good',
    },
    ...counts(view, inner),
  ]
  const used = (lines: Line[]) =>
    lines.reduce((n, line) => n + lineRows(line), 0) +
    (lines.some(line => line.isCard) ? CARD_ROWS : 0)
  const BUTTONS = 2 // a blank row and the row of buttons
  // The blank rows go first when the pane is short.
  const isAiry = rows - used(top) - CARD_ROWS - BUTTONS - 3 >= Math.min(view.rows.length, 6)
  const at = top.findIndex(line => line.kind === 'bar')
  const stacked: Line[] = isAiry
    ? [
        ...top.slice(0, at),
        { kind: 'gap', key: 'gap-top' },
        top[at]!,
        { kind: 'gap', key: 'gap-bar' },
        ...top.slice(at + 1),
      ]
    : top
  const card = stacked.map((line): Line => ({ ...line, isCard: true }))
  const head: Line[] = isAiry ? [...card, { kind: 'gap', key: 'gap-rows' }] : card

  const room = Math.max(3, rows - used(head) - BUTTONS)
  const idWidth = Math.max(...view.rows.map(row => String(row.id).length), 1)
  const lead = (row: ViewRow): Span[] => [
    { text: MARK[row.status], tone: TONE[row.status] },
    { text: ` ${String(row.id).padStart(idWidth)}  `, tone: 'dim' },
  ]
  const leadWidth = idWidth + 4
  const tail = (row: ViewRow): Span[] => {
    const what = paneOutcome(row)

    return what === '' ? [] : [{ text: what, tone: TONE[row.status] }]
  }

  // Wide enough, the outcomes line up in a column of their own after the
  // longest name, so the rows read as a table.
  const nameWidth = Math.max(...view.rows.map(row => Array.from(row.name).length), 1)
  const outcomeWidth = Math.max(...view.rows.map(row => Array.from(paneOutcome(row)).length), 0)
  const isWide =
    view.rows.length <= room && leadWidth + nameWidth + 2 + outcomeWidth <= width
  const isTwoLine =
    !isWide && view.rows.reduce((n, row) => n + (paneOutcome(row) === '' ? 1 : 2), 0) <= room

  let shown = view.rows
  let before = 0
  let after = 0
  if (!isWide && !isTwoLine && view.rows.length > room) {
    const focus = Math.max(
      0,
      view.rows.findIndex(row => row.status === 'running' || row.status === 'pending'),
    )
    const count = Math.max(1, room - 2)
    // Keep the one before it in sight when there is room for two.
    const keep = count > 1 ? 1 : 0
    const start = Math.max(0, Math.min(focus - keep, view.rows.length - count))
    shown = view.rows.slice(start, start + count)
    before = start
    after = view.rows.length - start - shown.length
  }

  const note = (key: string, text: string): Line => ({
    kind: 'text',
    key,
    left: [{ text, tone: 'dim' }],
    right: [],
  })
  const body: Line[] = []
  if (before > 0) body.push(note('earlier', `… ${before} earlier`))
  for (const row of shown) {
    const name = (space: number): Span => ({
      text: clip(row.name, Math.max(4, space)),
      tone: NAME_TONE[row.status],
    })
    if (isWide) {
      const what = tail(row)
      const pad = ' '.repeat(nameWidth - Array.from(row.name).length + 2)
      body.push({
        kind: 'text',
        key: `row-${row.id}`,
        left: [...lead(row), name(width), ...(what.length > 0 ? [{ text: pad, tone: 'plain' as Tone }, ...what] : [])],
        right: [],
      })
    } else if (isTwoLine) {
      body.push({
        kind: 'text',
        key: `row-${row.id}`,
        left: [...lead(row), name(width - leadWidth)],
        right: [],
      })
      const what = paneOutcome(row)
      if (what !== '') {
        body.push({
          kind: 'text',
          key: `out-${row.id}`,
          left: [
            {
              text: clip(`${' '.repeat(leadWidth)}${what}`, width),
              tone: TONE[row.status] === 'good' ? 'dim' : TONE[row.status],
            },
          ],
          right: [],
        })
      }
    } else {
      // No room for the figures: the word alone says how it ended.
      const word =
        row.status === 'pending'
          ? ''
          : row.status === 'running'
            ? paneOutcome(row)
            : row.status === 'check_failed'
              ? 'checks failed'
              : row.status
      const taken = word === '' ? 0 : Array.from(word).length + 2
      body.push({
        kind: 'text',
        key: `row-${row.id}`,
        left: [...lead(row), name(width - leadWidth - taken)],
        right: word === '' ? [] : [{ text: word, tone: TONE[row.status] }],
      })
    }
  }
  if (after > 0) body.push(note('later', `… ${after} more`))

  return [...head, ...body]
}

/** The one line under the prompt. Claude Code writes `sindri:` before it. */
export function statusLine(view: RunView): string {
  const change = `${signedPct(view.delta_pct)} of ${target(view)}`
  const cost = view.cost_usd > 0 ? ` · $${view.cost_usd.toFixed(2)}` : ''
  const total = view.rows.length
  if (view.state === 'finished') {
    return `✔ ${view.reason} · ${change} · ${view.kept} kept${cost}`
  }
  if (view.state === 'running') {
    const at = view.rows.findIndex(row => row.status === 'running') + 1
    // Between experiments nothing is in flight: say how many are done.
    const where = at > 0 ? `${at}/${total}` : `${total - view.pending}/${total} done`

    return `▶ ${where} · ${change}${cost}`
  }

  return `⏸ ${total - view.pending}/${total} done · ${change}${cost}`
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
