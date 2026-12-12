import { expect, test } from 'claude-code/testing'

import { EXPECTED, FORMAT_CASES, LOG_TEXT, NOW, STATE_TEXT } from './testdata'
import {
  bar,
  buildView,
  changes,
  clock,
  num,
  lineRows,
  lineText,
  lineWidth,
  paneLines,
  signedPct,
  statusLine,
  toastFor,
} from './view'

const NOW_MS = Date.parse(NOW)
// What the driver writes while it works: who holds the run, and since when.
const LOCK_TEXT = JSON.stringify({
  pid: 4242,
  host: 'forge',
  started_at: '2026-12-11T18:07:50.123456+00:00',
  token: 't',
})
const live = () => buildView(STATE_TEXT, LOG_TEXT, NOW_MS, LOCK_TEXT)!

test('the view equals the fixture the Python view is held to', async () => {
  expect(buildView(STATE_TEXT, LOG_TEXT, NOW_MS, LOCK_TEXT)).toEqual(EXPECTED)
})

test('without the lock nothing is running', async () => {
  const view = buildView(STATE_TEXT, LOG_TEXT, NOW_MS, undefined)!

  expect(view.state).toBe('idle')
  expect(view.rows.map(row => row.status)).toEqual([
    'kept',
    'reverted',
    'check_failed',
    'pending',
    'pending',
  ])
  expect(view.pending).toBe(2)
})

test('a terminated run is finished, with its recorded duration', async () => {
  const done = JSON.stringify({
    type: 'terminated',
    reason: 'pool_empty',
    wall_clock_seconds: 470,
  })
  const view = buildView(STATE_TEXT, `${LOG_TEXT}${done}\n`, NOW_MS + 3_600_000, LOCK_TEXT)!

  expect([view.state, view.reason, view.elapsed_seconds]).toEqual([
    'finished',
    'pool_empty',
    470,
  ])
  expect(view.rows.some(row => row.status === 'running')).toBe(false)
})

test('an unreadable state file gives no view', async () => {
  expect(buildView('half a fi', LOG_TEXT, NOW_MS, LOCK_TEXT)).toBeUndefined()
  expect(buildView('---\n{"goal": ', LOG_TEXT, NOW_MS, LOCK_TEXT)).toBeUndefined()
})

test('numbers, percents, clocks and bars read as the Python side prints them', async () => {
  for (const [value, text] of FORMAT_CASES.num) expect(num(value as number)).toBe(text)
  for (const [value, text] of FORMAT_CASES.signed_pct) {
    expect(signedPct(value as number)).toBe(text)
  }
  for (const [value, text] of FORMAT_CASES.clock) expect(clock(value as number)).toBe(text)
  for (const [value, text] of FORMAT_CASES.bar) expect(bar(value as number)).toBe(text)
})

test('the status line says where the run is', async () => {
  expect(statusLine(live())).toBe('▶ 4/5 · −8.8% of −15% · $1.42')
  expect(statusLine(buildView(STATE_TEXT, LOG_TEXT, NOW_MS, undefined)!)).toBe(
    '⏸ 3/5 done · −8.8% of −15% · $1.42',
  )
})

test('a wide pane gives each candidate one line, its outcome in a column of its own', async () => {
  const lines = paneLines(live(), 96, 30)
  const text = lines.map(lineText)

  expect(text[0]).toBe('Sindri   running  8:25')
  expect(text[1]).toBe('reduce bundle_bytes by 15%')
  expect(lines.filter(line => line.isCard).map(line => line.key)).toContain('counts-0')
  const progress = lines.find(line => line.kind === 'bar')
  expect(progress).toMatchObject({
    label: '1,240,000 → 1,131,500 bundle_bytes',
    figure: '−8.8% of −15%',
    value: 0.5833,
  })
  expect(text).toContain('✔ 1 kept   ✗ 1 reverted   ! 1 errored   · 2 pending  $1.42')
  const first = text.find(line => line.startsWith('✔ 1  '))!
  const fourth = text.find(line => line.startsWith('▶ 4  '))!
  expect(first).toBe('✔ 1  Replace moment with date-fns   1,240,000 → 1,131,500    −8.8%   $0.62')
  expect(fourth.indexOf('running 0:35')).toBe(first.indexOf('1,240,000'))
  expect(text[text.length - 1]).toBe('· 5  Tree-shake the charts package')
})

test('a narrower pane drops to two lines a candidate, then one, then a window', async () => {
  const two = paneLines(live(), 40, 30).map(lineText)
  expect(two).toContain('▶ 4  Lazy-load the settings route')
  expect(two).toContain('     running 0:35')

  const one = paneLines(live(), 40, 17).map(lineText)
  expect(one).toContain('✗ 2  Inline the icon sprite  reverted')
  expect(one).toContain('! 3  Drop the lodash imp…  checks failed')

  const windowed = paneLines(live(), 40, 14).map(lineText)
  expect(windowed.some(text => /^… \d+ earlier$/.test(text))).toBe(true)
  expect(windowed.some(text => text.startsWith('▶ 4'))).toBe(true)
})

test('no line is wider than the pane', async () => {
  for (const columns of [24, 32, 46, 60]) {
    for (const line of paneLines(live(), columns, 13)) {
      expect(lineWidth(line) + (line.isCard ? 4 : 0) <= Math.max(24, columns)).toBe(true)
    }
  }
})

test('changes names what finished between two looks, and nothing across runs', async () => {
  const before = buildView(STATE_TEXT, LOG_TEXT, NOW_MS, LOCK_TEXT)!
  const kept = STATE_TEXT.replace(
    '"expected_impact_pct": -5.0, "status": "pending"',
    '"expected_impact_pct": -5.0, "status": "kept"',
  )
  const after = buildView(kept, LOG_TEXT, NOW_MS, undefined)!

  const found = changes(before, after)
  expect(found.map(change => change.kind)).toEqual(['experiment'])
  expect(toastFor(found[0]!)).toBe('kept: Lazy-load the settings route')

  expect(changes(null, after)).toEqual([])
  expect(changes({ ...before, run_id: 'another' }, after)).toEqual([])
})

const FINISHED_4 = `${JSON.stringify({
  ts: '2026-12-11T18:08:20.000001Z',
  type: 'experiment',
  id: 4,
  candidate: 'Lazy-load the settings route',
  metric_before: 1131500,
  metric_after: 1131500,
  status: 'regressed',
})}\n`

test('between experiments a live driver is still running', () => {
  const view = buildView(STATE_TEXT, LOG_TEXT + FINISHED_4, NOW_MS, LOCK_TEXT)!

  expect(view.state).toBe('running')
  expect(view.rows.some(row => row.status === 'running')).toBe(false)
  expect(statusLine(view)).toBe('▶ 3/5 done · −8.8% of −15% · $1.42')
})

test('a lock left by a killed driver stops counting once it is past its age', () => {
  // The fixture allows an experiment 1800 s; the lock is good for twice that.
  const justInside = NOW_MS + (3600 - 60) * 1000
  const past = NOW_MS + 3600 * 1000
  expect(buildView(STATE_TEXT, LOG_TEXT, justInside, LOCK_TEXT)!.state).toBe('running')
  expect(buildView(STATE_TEXT, LOG_TEXT, past, LOCK_TEXT)!.state).toBe('idle')
  expect(buildView(STATE_TEXT, LOG_TEXT, NOW_MS, '{}')!.state).toBe('idle')
  expect(buildView(STATE_TEXT, LOG_TEXT, NOW_MS, 'not json')!.state).toBe('idle')
})

test('times written with microseconds, as the backend writes them, are read', () => {
  const micro = STATE_TEXT.replace('"2026-12-11T18:00:00Z"', '"2026-12-11T18:00:00.210879Z"')
  expect(micro).not.toBe(STATE_TEXT)
  expect(buildView(micro, LOG_TEXT, NOW_MS, LOCK_TEXT)!.elapsed_seconds).toBe(504)
})

test('the counts break between items on a narrow pane, and every row is counted', () => {
  const narrow = paneLines(live(), 30, 40)
  expect(narrow.filter(line => line.key.startsWith('counts')).map(lineText)).toEqual([
    '✔ 1 kept   ✗ 1 reverted',
    '! 1 errored   · 2 pending',
    '$1.42',
  ])
  // However short the pane, what is drawn fits its rows less the buttons'.
  for (const rows of [16, 20, 24]) {
    const drawn = paneLines(live(), 40, rows).reduce((n, line) => n + lineRows(line), 0) + 2
    expect(drawn <= rows - 2).toBe(true)
  }
})
