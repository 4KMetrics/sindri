import { expect, test } from 'claude-code/testing'

import { EXPECTED, FORMAT_CASES, LOG_TEXT, NOW, STATE_TEXT } from './testdata'
import {
  bar,
  buildView,
  changes,
  clock,
  num,
  paneLines,
  signedPct,
  statusLine,
  toastFor,
} from './view'

const NOW_MS = Date.parse(NOW)
const live = () => buildView(STATE_TEXT, LOG_TEXT, NOW_MS, true)!

test('the view equals the fixture the Python view is held to', async () => {
  expect(buildView(STATE_TEXT, LOG_TEXT, NOW_MS, true)).toEqual(EXPECTED)
})

test('without the lock nothing is running', async () => {
  const view = buildView(STATE_TEXT, LOG_TEXT, NOW_MS, false)!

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
  const view = buildView(STATE_TEXT, `${LOG_TEXT}${done}\n`, NOW_MS + 3_600_000, true)!

  expect([view.state, view.reason, view.elapsed_seconds]).toEqual([
    'finished',
    'pool_empty',
    470,
  ])
  expect(view.rows.some(row => row.status === 'running')).toBe(false)
})

test('an unreadable state file gives no view', async () => {
  expect(buildView('half a fi', LOG_TEXT, NOW_MS, true)).toBeUndefined()
  expect(buildView('---\n{"goal": ', LOG_TEXT, NOW_MS, true)).toBeUndefined()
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
  expect(statusLine(live())).toBe('sindri ▶ 4/5 · −8.8% of −15% · $1.42')
  expect(statusLine(buildView(STATE_TEXT, LOG_TEXT, NOW_MS, false)!)).toBe(
    'sindri ⏸ 3/5 done · −8.8% of −15% · $1.42',
  )
})

test('the pane gives each candidate two lines while they fit', async () => {
  const lines = paneLines(live(), 60, 30).map(line => line.text)

  expect(lines.slice(0, 4)).toEqual([
    'reduce bundle_bytes by 15%',
    '1,240,000 → 1,131,500 bundle_bytes',
    '████████████░░░░░░░░ −8.8% of −15%',
    'running · 8:25 · 1 kept · 1 reverted · 1 errored · 2 pending · $1.42',
  ])
  expect(lines).toContain('✔ 1 Replace moment with date-fns')
  expect(lines).toContain('    1,240,000 → 1,131,500 · kept · $0.62')
  expect(lines).toContain('▶ 4 Lazy-load the settings route')
  expect(lines).toContain('    running 0:35')
  expect(lines[lines.length - 1]).toBe('· 5 Tree-shake the charts package')
})

test('a short pane drops to one line a candidate, then to a window', async () => {
  const oneLine = paneLines(live(), 40, 13).map(line => line.text)
  expect(oneLine).toContain('✗ 2 Inline the icon sprite  reverted')
  expect(oneLine).toContain('▶ 4 Lazy-load the setting…  running 0:35')
  expect(oneLine).toContain('! 3 Drop the lodash impo…  checks failed')

  const windowed = paneLines(live(), 40, 10).map(line => line.text)
  expect(windowed.some(text => /^… \d+ earlier$/.test(text))).toBe(true)
  expect(windowed.some(text => text.startsWith('▶ 4'))).toBe(true)
})

test('no line is wider than the pane', async () => {
  for (const columns of [24, 32, 46, 60]) {
    for (const line of paneLines(live(), columns, 13)) {
      if (line.key === 'summary') continue // prose, wraps
      expect(Array.from(line.text).length <= Math.max(24, columns)).toBe(true)
    }
  }
})

test('changes names what finished between two looks, and nothing across runs', async () => {
  const before = buildView(STATE_TEXT, LOG_TEXT, NOW_MS, true)!
  const kept = STATE_TEXT.replace(
    '"expected_impact_pct": -5.0, "status": "pending"',
    '"expected_impact_pct": -5.0, "status": "kept"',
  )
  const after = buildView(kept, LOG_TEXT, NOW_MS, false)!

  const found = changes(before, after)
  expect(found.map(change => change.kind)).toEqual(['experiment'])
  expect(toastFor(found[0]!)).toBe('kept: Lazy-load the settings route')

  expect(changes(null, after)).toEqual([])
  expect(changes({ ...before, run_id: 'another' }, after)).toEqual([])
})
