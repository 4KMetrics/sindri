// The live run pane.
//
// Shows a sindri run inside Claude Code while the backend's loop driver works:
// a pane beside the chat, one line under the prompt, a toast per finished
// experiment, and events for the user's own OpenTelemetry collector.
//
// It only reads. `.sindri/current/` is the driver's protected state, and the
// one thing written here is the same `HALT` file `/sindri:stop` writes, on the
// person's press. In a project with no run it does one `exists` check at session
// start and nothing after.

import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, Timer } from 'claude-code'

import type { RunState, RunView } from '../types'
import {
  HALT_PATH,
  LOCK_PATH,
  LOG_PATH,
  STATE_PATH,
  buildView,
  changes,
  paneLines,
  statusLine,
  toastFor,
} from './view'
import type { Change, Tone } from './view'

const PANE = 'sindri-run'
const TITLE = 'Sindri run'
// The slash commands after which the person expects to see the run.
const RUN_COMMANDS = /^sindri:(forge|status|loop)$/
const RUN_SKILLS = /^(sindri:)?(forge|status)$/
// Any call of the plugin's launcher may have changed the run.
const LAUNCHER = /scripts\/forge\.sh/

const FAST_MS = 2000 // a driver is working the run
const SLOW_MS = 15000 // a run exists and nothing is in flight
const EAGER_MS = 90000 // how long to look fast after the launcher ran
const GRACE_MS = 10000 // how long to look fast after a driver was last seen

const EMPTY: RunState = { view: null, isHalting: false }
const run = atom({ plugin: 'sindri', key: 'run' } as const, EMPTY, {
  shape: 'run-2',
})

// What the module remembers between hooks. It starts over at a reload, which
// costs nothing: the next look rebuilds it from the files.
let isAutoOpen = true
let timer: Timer | undefined
let period = 0
let eagerUntil = 0
let looking: Promise<void> | undefined // the look in flight, if any
// The run the pane was last opened for. It opens by itself once a run: closed,
// it stays closed until the person asks for it.
let openedFor: string | undefined

function pace($: EngineInterface, ms: number): void {
  if (ms === period) return
  timer?.cancel()
  timer = undefined
  period = ms
  if (ms > 0) {
    timer = $.clock.every(ms, () => {
      void refresh($)
    })
  }
}

function announce($: EngineInterface, change: Change): void {
  const text = toastFor(change)
  $.ui.toast(text)
  if (change.kind === 'finished') {
    const { view } = change
    void $.ui.notify(text, { title: 'Sindri' }).catch(() => undefined)
    void $.telemetry
      .log({
        to: 'collector',
        event: 'run_finished',
        attributes: {
          reason: String(view.reason),
          kept: view.kept,
          reverted: view.reverted,
          errored: view.errored,
          delta_pct: view.delta_pct,
          target_pct: view.target_pct,
          cost_usd: view.cost_usd,
          elapsed_seconds: view.elapsed_seconds,
        },
      })
      .catch(() => undefined)

    return
  }
  const { row } = change
  void $.telemetry
    .log({
      to: 'collector',
      event: 'experiment_finished',
      attributes: {
        candidate_id: row.id,
        status: row.status,
        ...(row.result === null ? {} : { result: row.result }),
        ...(row.before === null ? {} : { metric_before: row.before }),
        ...(row.after === null ? {} : { metric_after: row.after }),
        ...(row.cost_usd === null ? {} : { cost_usd: row.cost_usd }),
        ...(row.turns === null ? {} : { turns: row.turns }),
      },
    })
    .catch(() => undefined)
}

// Reads the run. `undefined`: could not tell (a file mid-write), keep what is
// shown. `{ view: null }`: there is no run.
async function look($: EngineInterface): Promise<RunState | undefined> {
  try {
    if (!(await $.fs.exists(STATE_PATH))) return EMPTY
    const [stateText, hasLog, hasLock, isHalting, now] = await Promise.all([
      $.fs.read(STATE_PATH),
      $.fs.exists(LOG_PATH),
      $.fs.exists(LOCK_PATH),
      $.fs.exists(HALT_PATH),
      $.clock.now(),
    ])
    const logText = hasLog ? await $.fs.read(LOG_PATH) : ''
    // The lock comes and goes between experiments: gone by the time it is
    // read is the same as not there.
    const lockText = hasLock ? await $.fs.read(LOCK_PATH).catch(() => undefined) : undefined
    const view = buildView(stateText, logText, now, lockText)

    return view === undefined ? undefined : { view, isHalting }
  } catch {
    return undefined
  }
}

// Looks at the run and shows it. One look at a time: a timer's look is
// dropped while another is in flight; the person's ask waits for that one and
// then looks itself, because Claude Code seats a pane at any width only when
// the open happens inside the command that asked for it.
async function refresh($: EngineInterface, isAsked = false): Promise<void> {
  if (looking !== undefined) {
    if (!isAsked) return
    await looking
  }
  const mine = show($, isAsked)
  looking = mine
  try {
    await mine
  } finally {
    if (looking === mine) looking = undefined
  }
}

async function show($: EngineInterface, isAsked: boolean): Promise<void> {
  try {
    const next = await look($)
    if (next === undefined) return
    const before = (await read($, run)).view
    await update($, run, () => next)

    const { view } = next
    if (view === null) {
      $.ui.status(undefined)
      pace($, 0)

      return
    }
    $.ui.status(statusLine(view))
    for (const change of changes(before, view)) announce($, change)

    if (isAsked) {
      openedFor = view.run_id
      if ((await $.session.surfaces()).length > 0) {
        await $.ui.open({ id: PANE, title: TITLE })
      }
    } else if (
      isAutoOpen &&
      view.state === 'running' &&
      openedFor !== view.run_id &&
      // Nothing draws in a `claude -p` run: an open there only logs an error.
      (await $.session.surfaces()).length > 0
    ) {
      openedFor = view.run_id
      void $.ui.open({ id: PANE, title: TITLE }).catch(() => undefined)
    }

    const now = await $.clock.now()
    // The driver lets the lock go for a moment between experiments. A look
    // that lands there must not slow the pane down, so stay quick for a while
    // after every sighting of a working driver.
    if (view.state === 'running') eagerUntil = Math.max(eagerUntil, now + GRACE_MS)
    const isEager = now < eagerUntil
    pace(
      $,
      view.state === 'finished'
        ? 0
        : view.state === 'running' || isEager
          ? FAST_MS
          : SLOW_MS,
    )
  } catch {
    // A display must never break the session it sits in.
  }
}

async function stop($: EngineInterface): Promise<void> {
  try {
    await $.fs.write(HALT_PATH, '')
  } catch {
    $.ui.toast('sindri: could not write the stop file. Type /sindri:stop instead.')

    return
  }
  $.ui.toast(
    'halt signal sent. The run stops before its next experiment; one already in flight is discarded.',
  )
  await refresh($)
}

export const register: Register = (on, options) => {
  isAutoOpen = options.auto_open_pane !== false

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    void refresh($)

    return started
  })

  // The launcher just ran (init, run, record-result, archive, ...): look now,
  // and keep looking often for a while, since `run` starts in the background.
  on('tool.call', { tool: 'Bash', command: LAUNCHER }, async ($, e, next) => {
    const ran = await next(e)
    eagerUntil = (await $.clock.now()) + EAGER_MS
    void refresh($)

    return ran
  })

  // The person asked for the run by name: seat the pane whatever the width.
  on('command.run', { command: RUN_COMMANDS }, async ($, e, next) => {
    await refresh($, true)

    return next(e)
  })

  // The same ask in plain words reaches the skill through Claude.
  on('tool.call', { tool: 'Skill', skill: RUN_SKILLS }, async ($, e, next) => {
    await refresh($, true)

    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const { view, isHalting } = await read($, run)
    if (view === null) {
      return (
        <Box flexDirection="column">
          <Text dimColor>No sindri run in this project.</Text>
        </Box>
      )
    }

    const columns = e.props.bodyColumns ?? 46
    const rows = e.props.scroll?.bodyRows ?? 24
    const draw = (text: string, tone: Tone) => {
      const shown = text === '' ? ' ' : text
      if (tone === 'strong' || tone === 'active') return <Text bold>{shown}</Text>
      if (tone === 'good') return <Text color="success">{shown}</Text>
      if (tone === 'bad') return <Text color="error">{shown}</Text>
      if (tone === 'dim') return <Text dimColor>{shown}</Text>

      return <Text>{shown}</Text>
    }

    return (
      <Box flexDirection="column">
        {paneLines(view, columns, rows).map(line => draw(line.text, line.tone))}
        <Box flexDirection="row" gap={1} marginTop={1}>
          {view.state !== 'finished' && !isHalting && (
            <Button key="stop" onPress={() => stop($)}>
              Stop
            </Button>
          )}
          {view.state !== 'finished' && isHalting && (
            <Text dimColor>stop requested</Text>
          )}
          <Button key="close" dimColor onPress={() => $.ui.close({ id: PANE })}>
            Close
          </Button>
        </Box>
      </Box>
    )
  })
}
