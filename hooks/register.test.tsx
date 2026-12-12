import { expect, mock, test } from 'claude-code/testing'

import { LOG_TEXT, NOW, STATE_TEXT } from './testdata'

const NOW_MS = Date.parse(NOW)
const STATE = '.sindri/current/sindri.md'
const LOG = '.sindri/current/sindri.jsonl'
const LOCK = '.sindri/current/RUNNING'
const HALT = '.sindri/current/HALT'

const PANE = {
  plugin: 'sindri',
  component: 'Pane',
  requestId: 'sindri-run',
  props: {
    title: 'Sindri run',
    isFocused: false,
    bodyColumns: 60,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 30 },
    view: {},
  },
} as const

// Candidate 4 came back kept: what the driver writes when an experiment ends.
const KEPT_STATE = STATE_TEXT.replace(
  '"expected_impact_pct": -5.0, "status": "pending"',
  '"expected_impact_pct": -5.0, "status": "kept"',
)
const KEPT_LOG =
  LOG_TEXT +
  [
    {
      ts: '2026-12-11T18:09:00Z',
      type: 'event',
      event: 'candidate_returned',
      details: { candidate_id: 4, cost_usd: 0.5, num_turns: 8 },
    },
    {
      ts: '2026-12-11T18:09:05Z',
      type: 'experiment',
      id: 4,
      candidate: 'Lazy-load the settings route',
      metric_before: 1131500,
      metric_after: 1080000,
      status: 'improved',
    },
  ]
    .map(rec => `${JSON.stringify(rec)}\n`)
    .join('')
const DONE_LOG = `${KEPT_LOG}${JSON.stringify({
  ts: '2026-12-11T18:09:10Z',
  type: 'terminated',
  reason: 'halted_by_user',
  wall_clock_seconds: 550,
})}\n`

// The world beneath the plugin: a few files, a clock, and a record of what the
// plugin asked the engine to show or send.
function world(on: any, files: Record<string, string>, surfaces: string[] = ['terminal']) {
  const disk = new Map(Object.entries(files))
  const seen = {
    status: [] as (string | undefined)[],
    toasts: [] as string[],
    opened: [] as string[],
    closed: [] as string[],
    notified: [] as string[],
    telemetry: [] as any[],
  }
  const clock = mock.clock(on, { now: NOW_MS })
  // The engine hands a hook the path resolved against the working directory.
  const at = (path: string) => path.replace(/^.*\.sindri\//, '.sindri/')
  // A test can hold every look at the files until it lets go.
  const gate: { hold?: Promise<void> } = {}
  on('fs.exists', async (_: unknown, e: any) => {
    await gate.hold

    return { value: disk.has(at(e.path)) }
  })
  on('fs.read', (_: unknown, e: any) => {
    if (!disk.has(at(e.path))) throw new Error(`ENOENT ${e.path}`)

    return { value: disk.get(at(e.path)) }
  })
  on('fs.write', (_: unknown, e: any) => {
    if (disk.has('READ-ONLY')) throw new Error('EACCES')
    disk.set(at(e.path), e.text)

    return { value: undefined }
  })
  on('ui.status', (_: unknown, e: any) => {
    seen.status.push(e.text)

    return { value: undefined }
  })
  on('ui.toast', (_: unknown, e: any) => {
    seen.toasts.push(e.text)

    return { value: undefined }
  })
  on('ui.open', (_: unknown, e: any) => {
    seen.opened.push(e.id)

    return { value: { isPlaced: true } }
  })
  on('ui.close', (_: unknown, e: any) => {
    seen.closed.push(e.id)

    return { value: undefined }
  })
  on('ui.notify', (_: unknown, e: any) => {
    seen.notified.push(e.text)

    return { value: { isSent: true, channel: 'test' } }
  })
  on('telemetry.log', (_: unknown, e: any) => {
    seen.telemetry.push(e)

    return { value: undefined }
  })
  on('session.surfaces', () => ({ value: surfaces }))
  on('session.start', (_: unknown, e: any) => ({ cwd: e.cwd }))
  on('tool.call', () => ({ result: {} }))
  on('command.run', () => ({ text: 'status text' }))

  return { disk, seen, clock, gate }
}

const HELD = JSON.stringify({
  pid: 4242,
  host: 'forge',
  started_at: '2026-12-11T18:07:50.123456+00:00',
  token: 't',
})
const LIVE = { [STATE]: STATE_TEXT, [LOG]: LOG_TEXT, [LOCK]: HELD }

async function start($: any, clock: { settle: () => Promise<void> }) {
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
}

test('a run in flight: status line, pane opened, pane drawn', async ($, on) => {
  const { seen, clock } = world(on, LIVE)
  await start($, clock)

  expect(seen.status).toEqual(['▶ 4/5 · −8.8% of −15% · $1.42'])
  expect(seen.opened).toEqual(['sindri-run'])
  expect(seen.toasts).toEqual([]) // nothing is news on the first look

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /bundle_bytes by/ }))?.text).toBe(
    'reduce bundle_bytes by 15%',
  )
  expect(await ui.find({ type: 'Text', text: /Lazy-load the settings/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /running 0:35/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /^ running $/ })).toBeDefined() // the badge
  // A Progress reaches a test as Box and Text: its label is there.
  expect(await ui.find({ type: 'Text', text: /1,240,000 → 1,131,500 bundle_bytes/ })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'stop' })).toBeDefined()
  await ui.unmount()
})

test('the pane draws on every surface that has panes', async ($, on) => {
  const { clock } = world(on, LIVE)
  await start($, clock)

  for (const surface of ['terminal', 'desktop', 'vscode'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ type: 'Text', text: /1,240,000 → 1,131,500/ })).toBeDefined()
    await ui.unmount()
  }
})

test('no run: one look, nothing shown, no timer', async ($, on) => {
  const { seen, clock } = world(on, {})
  await start($, clock)
  await clock.advance(120_000)

  expect(seen.opened).toEqual([])
  expect(seen.status).toEqual([undefined])
  expect(seen.toasts).toEqual([])
})

test('a headless run has nowhere to draw: the status is kept, no pane is asked for', async ($, on) => {
  const { seen, clock } = world(on, LIVE, [])
  await start($, clock)
  await $.command.run({ command: 'sindri:status', args: '' } as any)

  expect(seen.opened).toEqual([])
  expect(seen.status[0]).toBe('▶ 4/5 · −8.8% of −15% · $1.42')
})

test('a paused run shows its status line and does not open the pane', async ($, on) => {
  const { seen, clock } = world(on, { [STATE]: STATE_TEXT, [LOG]: LOG_TEXT })
  await start($, clock)

  expect(seen.status).toEqual(['⏸ 3/5 done · −8.8% of −15% · $1.42'])
  expect(seen.opened).toEqual([])
})

test('the clock keeps the pane current and a finished experiment is announced', async ($, on) => {
  const { disk, seen, clock } = world(on, LIVE)
  await start($, clock)

  disk.set(STATE, KEPT_STATE)
  disk.set(LOG, KEPT_LOG)
  disk.delete(LOCK)
  await clock.advance(2_000)

  expect(seen.toasts).toEqual([
    'kept: Lazy-load the settings route · 1,131,500 → 1,080,000',
  ])
  expect(seen.status[seen.status.length - 1]).toBe('⏸ 4/5 done · −8.8% of −15% · $1.92')
  // What leaves for the user's collector: numbers and short status words, no names.
  expect(seen.telemetry.length).toBe(1)
  expect(seen.telemetry[0].attributes).toMatchObject({
    plugin_event_name: 'experiment_finished',
    'plugin_attr.candidate_id': 4,
    'plugin_attr.status': 'kept',
    'plugin_attr.result': 'improved',
    'plugin_attr.metric_before': 1131500,
    'plugin_attr.metric_after': 1080000,
    'plugin_attr.cost_usd': 0.5,
    'plugin_attr.turns': 8,
  })
  expect(JSON.stringify(seen.telemetry)).not.toContain('Lazy-load')

  // Announced once: the next looks find nothing new.
  await clock.advance(30_000)
  expect(seen.toasts.length).toBe(1)
})

test('between experiments the pane keeps looking as often', async ($, on) => {
  const { disk, seen, clock } = world(on, LIVE)
  await start($, clock)

  // Candidate 4 came back; the driver still holds the run while it commits.
  disk.set(STATE, KEPT_STATE)
  disk.set(LOG, KEPT_LOG)
  await clock.advance(2_000)
  expect(seen.status[seen.status.length - 1]).toBe('▶ 4/5 done · −8.8% of −15% · $1.92')

  // The lock is let go and taken again between experiments. A look that lands
  // in that gap must not slow the pane down.
  disk.delete(LOCK)
  await clock.advance(2_000)
  disk.set(LOCK, HELD)
  disk.set(LOG, DONE_LOG)
  await clock.advance(2_000)
  expect(seen.status[seen.status.length - 1]).toBe(
    '✔ halted_by_user · −8.8% of −15% · 2 kept · $1.92',
  )
})

test('the end of a run is announced and notified once, then nothing more is said', async ($, on) => {
  const { disk, seen, clock } = world(on, LIVE)
  await start($, clock)

  disk.set(STATE, KEPT_STATE)
  disk.set(LOG, DONE_LOG)
  disk.delete(LOCK)
  await clock.advance(2_000)

  expect(seen.toasts[seen.toasts.length - 1]).toBe(
    'run finished (halted_by_user): −8.8% of −15%, 2 kept',
  )
  expect(seen.notified).toEqual(['run finished (halted_by_user): −8.8% of −15%, 2 kept'])
  expect(seen.telemetry.map(e => e.attributes.plugin_event_name)).toEqual([
    'experiment_finished',
    'run_finished',
  ])
  expect(seen.telemetry[1].attributes).toMatchObject({
    'plugin_attr.reason': 'halted_by_user',
    'plugin_attr.kept': 2,
    'plugin_attr.cost_usd': 1.92,
    'plugin_attr.elapsed_seconds': 550,
  })
  expect(seen.status[seen.status.length - 1]).toBe(
    '✔ halted_by_user · −8.8% of −15% · 2 kept · $1.92',
  )

  const looks = seen.status.length
  await clock.advance(120_000)
  expect(seen.status.length).toBe(looks)
})

test('Stop writes the same file /sindri:stop writes, and says so', async ($, on) => {
  const { disk, seen, clock } = world(on, LIVE)
  await start($, clock)

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'stop' })

  expect(disk.has(HALT)).toBe(true)
  expect(seen.toasts[0]).toMatch(/^halt signal sent/)
  expect(await ui.find({ type: 'Button', key: 'stop' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /stop requested/ })).toBeDefined()
  await ui.unmount()
})

test('running /sindri:status seats the pane and still prints the status', async ($, on) => {
  const { seen, clock } = world(on, { [STATE]: STATE_TEXT, [LOG]: LOG_TEXT })
  await start($, clock)
  expect(seen.opened).toEqual([])

  // The engine stamps `origin` and `presentation` itself; a test names the rest.
  const ran = await $.command.run({ command: 'sindri:status', args: '' } as any)

  expect(seen.opened).toEqual(['sindri-run'])
  expect(ran.text).toBe('status text')
})

test('the pane opens by itself once a run: closed, it stays closed until asked for', async ($, on) => {
  const { seen, clock } = world(on, LIVE)
  await start($, clock)
  expect(seen.opened).toEqual(['sindri-run'])

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'close' })
  await ui.unmount()
  expect(seen.closed).toEqual(['sindri-run'])

  await clock.advance(60_000)
  expect(seen.opened).toEqual(['sindri-run'])

  await $.command.run({ command: 'sindri:status', args: '' } as any)
  await clock.advance(60_000)
  expect(seen.opened).toEqual(['sindri-run', 'sindri-run'])
})

test('an ask that lands while a look is in flight is answered inside the command', async ($, on) => {
  // Claude Code seats a pane at any width only when the open answers the
  // person's own command, so the open must happen before the command goes on.
  const { seen, clock, gate } = world(on, { [STATE]: STATE_TEXT, [LOG]: LOG_TEXT })
  await start($, clock)
  expect(seen.opened).toEqual([])

  let release = () => {}
  gate.hold = new Promise<void>(resolve => {
    release = resolve
  })
  // The launcher ran: a look starts and is held at its first file check.
  await $.tool.call({ tool: 'Bash', command: '"/x/scripts/forge.sh" status' })

  let openedWhenTheCommandWentOn = -1
  const ran = $.command.run({ command: 'sindri:status', args: '' } as any).then(() => {
    openedWhenTheCommandWentOn = seen.opened.length
  })
  release()
  gate.hold = undefined
  await ran

  expect(openedWhenTheCommandWentOn).toBe(1)
})

test('asking in plain words, which reaches the status skill, seats the pane too', async ($, on) => {
  const { seen, clock } = world(on, { [STATE]: STATE_TEXT, [LOG]: LOG_TEXT })
  await start($, clock)
  expect(seen.opened).toEqual([])

  await $.tool.call({ tool: 'Skill', skill: 'sindri:status' })
  expect(seen.opened).toEqual(['sindri-run'])

  // Another plugin's skill of the same name is not an ask for this pane.
  await $.tool.call({ tool: 'Skill', skill: 'someone-else:status-report' })
  await $.tool.call({ tool: 'Skill', skill: 'status' })
  await $.tool.call({ tool: 'Skill', skill: 'other:status' })
  expect(seen.opened).toEqual(['sindri-run'])
})

test('asking with no run leaves nothing waiting to pop open later', async ($, on) => {
  const { disk, seen, clock } = world(on, {})
  await start($, clock)
  await $.command.run({ command: 'sindri:status', args: '' } as any)
  expect(seen.opened).toEqual([])

  // A paused run appears later: it is not opened unasked.
  disk.set(STATE, STATE_TEXT)
  disk.set(LOG, LOG_TEXT)
  await $.tool.call({ tool: 'Bash', command: '"/x/scripts/forge.sh" init' })
  await clock.settle()
  expect(seen.opened).toEqual([])
})

test('a stop that cannot be written says so and points at the command', async ($, on) => {
  const { seen, clock } = world(on, { ...LIVE, 'READ-ONLY': '' })
  await start($, clock)

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'stop' })

  expect(seen.toasts).toEqual(['sindri: could not write the stop file. Type /sindri:stop instead.'])
  expect(await ui.find({ type: 'Button', key: 'stop' })).toBeDefined()
  await ui.unmount()
})

test('Stop on a run that is already gone writes nothing', async ($, on) => {
  // The engine's write creates missing folders: a stop file written after
  // /sindri:clear would leave a folder that looks like a run and is not one.
  const { disk, seen, clock } = world(on, LIVE)
  await start($, clock)
  for (const path of [STATE, LOG, LOCK]) disk.delete(path)

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'stop' })
  await ui.unmount()

  expect(disk.has(HALT)).toBe(false)
  expect(seen.toasts).toEqual(['sindri: no active run to stop.'])
  expect(seen.status[seen.status.length - 1]).toBeUndefined()
})

test('/sindri:clear on a finished run clears the status line and closes the pane', async ($, on) => {
  const { disk, seen, clock } = world(on, { [STATE]: KEPT_STATE, [LOG]: DONE_LOG })
  await start($, clock)
  await $.command.run({ command: 'sindri:status', args: '' } as any)
  expect(seen.opened).toEqual(['sindri-run'])
  expect(seen.status[seen.status.length - 1]).toMatch(/^✔ halted_by_user/)

  // What the clear skill has Claude run.
  for (const path of [STATE, LOG]) disk.delete(path)
  await $.tool.call({
    tool: 'Bash',
    command: 'rm -rf .sindri/current/ && git checkout main && git branch -D sindri/x',
  })
  await clock.settle()

  expect(seen.status[seen.status.length - 1]).toBeUndefined()
  expect(seen.closed).toEqual(['sindri-run'])
})

test('a finished run removed from another terminal is noticed without any command', async ($, on) => {
  const { disk, seen, clock } = world(on, { [STATE]: KEPT_STATE, [LOG]: DONE_LOG })
  await start($, clock)
  expect(seen.status[seen.status.length - 1]).toMatch(/^✔/)

  for (const path of [STATE, LOG]) disk.delete(path)
  await clock.advance(15_000)

  expect(seen.status[seen.status.length - 1]).toBeUndefined()
  // With no run there is nothing left to watch.
  const looks = seen.status.length
  await clock.advance(120_000)
  expect(seen.status.length).toBe(looks)
})

test('the launcher running makes the pane look again at once', async ($, on) => {
  const { disk, seen, clock } = world(on, {})
  await start($, clock)

  for (const [path, text] of Object.entries(LIVE)) disk.set(path, text)
  await $.tool.call({ tool: 'Bash', command: '"/x/scripts/forge.sh" run' })
  await clock.settle()

  expect(seen.opened).toEqual(['sindri-run'])
  expect(seen.status[seen.status.length - 1]).toBe('▶ 4/5 · −8.8% of −15% · $1.42')
})

test(
  'with auto_open_pane off the pane waits to be asked for',
  { options: { auto_open_pane: false } },
  async ($, on) => {
    const { seen, clock } = world(on, LIVE)
    await start($, clock)

    expect(seen.opened).toEqual([])
    expect(seen.status).toEqual(['▶ 4/5 · −8.8% of −15% · $1.42'])
  },
)

test('a state file caught mid-write keeps what was shown', async ($, on) => {
  const { disk, seen, clock } = world(on, LIVE)
  await start($, clock)

  disk.set(STATE, '---\n{"goal": ')
  await clock.advance(2_000)

  expect(seen.status).toEqual(['▶ 4/5 · −8.8% of −15% · $1.42'])
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /bundle_bytes by/ })).toBeDefined()
  await ui.unmount()
})
