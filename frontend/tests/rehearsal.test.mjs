import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

if (!globalThis.localStorage) {
  const store = new Map()
  globalThis.localStorage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, val) => store.set(key, String(val)),
    removeItem: (key) => store.delete(key),
    clear: () => store.clear(),
  }
}
if (!globalThis.window) {
  globalThis.window = { location: { hostname: 'localhost', pathname: '/', search: '' } }
}

const here = path.dirname(fileURLToPath(import.meta.url))
const readSrc = (rel) => fs.readFileSync(path.join(here, '..', 'src', rel), 'utf8')

const {
  PRIOR_ESTIMATE_LABEL,
  formatPercent,
  formatOddsRange,
  formatBreakDaySummary,
  groupSampleBlocksByDay,
  formatTaskRiskList,
  getRehearsalViewState,
} = await import('../src/utils/rehearsal.js')
const { parseLocation, buildUrl } = await import('../src/router.js')
const client = await import('../src/api/client.js')

test('formatPercent and formatOddsRange format Wilson 90% intervals with prior label', () => {
  assert.equal(formatPercent(0.424), '42%')
  assert.equal(formatPercent(null), '—')

  const range = formatOddsRange({ low: 0.376, high: 0.524 }, 0.45)
  assert.equal(range.text, '38–52%')
  assert.equal(range.lowPct, 38)
  assert.equal(range.highPct, 52)
  assert.equal(range.pointPct, 45)
  assert.equal(range.label, PRIOR_ESTIMATE_LABEL)
  assert.equal(range.label, 'prior-based estimate')

  const certain = formatOddsRange({ low: 0.996, high: 1.0 }, 1.0)
  assert.equal(certain.text, '100%')
})

test('formatBreakDaySummary handles both break and clear weeks', () => {
  const clear = formatBreakDaySummary(null, { '2026-12-07': 0 })
  assert.equal(clear.hasBreak, false)
  assert.equal(clear.dateKey, null)
  assert.equal(clear.badgeText, 'All 7 days clear')

  const broken = formatBreakDaySummary('2026-12-10', { '2026-12-10': 0.42 })
  assert.equal(broken.hasBreak, true)
  assert.equal(broken.dateKey, '2026-12-10')
  assert.equal(broken.dayLabel, 'Thu, Dec 10')
  assert.equal(broken.probText, '42%')
})

test('groupSampleBlocksByDay groups by local timezone day, sorts chronologically, and flags break day', () => {
  const horizon = ['2026-12-07', '2026-12-08', '2026-12-09']
  // 2026-12-07T20:00:00Z is 2026-12-08T01:30:00+05:30 in Asia/Kolkata
  const blocks = [
    {
      task_id: 2,
      title: 'Late IST block',
      domain: 'code',
      priority: 'high',
      duration_minutes: 60,
      scheduled_start: '2026-12-07T20:00:00Z',
      scheduled_end: '2026-12-07T21:00:00Z',
      has_deadline: true,
    },
    {
      task_id: 1,
      title: 'Earlier IST block',
      domain: 'hackathon',
      priority: 'urgent',
      duration_minutes: 90,
      scheduled_start: '2026-12-07T19:00:00Z',
      scheduled_end: '2026-12-07T20:30:00Z',
      has_deadline: true,
    },
  ]

  const grouped = groupSampleBlocksByDay(
    horizon,
    blocks,
    { '2026-12-07': 0, '2026-12-08': 0.55, '2026-12-09': 0.1 },
    '2026-12-08',
    'Asia/Kolkata'
  )

  assert.equal(grouped.length, 3)
  assert.equal(grouped[0].blocks.length, 0)
  assert.equal(grouped[1].isBreakDay, true)
  assert.equal(grouped[1].breakProbText, '55%')
  assert.equal(grouped[1].blocks.length, 2)
  assert.equal(grouped[1].blocks[0].title, 'Earlier IST block')
  assert.equal(grouped[1].blocks[1].title, 'Late IST block')
  assert.equal(grouped[2].isBreakDay, false)
})

test('formatTaskRiskList sorts highest risk first with text labels', () => {
  const list = formatTaskRiskList([
    { task_id: 1, title: 'Safe Task', domain: 'general', priority: 'low', duration_minutes: 30, miss_probability: 0.0 },
    { task_id: 2, title: 'Critical Task', domain: 'hackathon', priority: 'urgent', duration_minutes: 180, due_date: '2026-12-10', miss_probability: 0.72 },
    { task_id: 3, title: 'Borderline Task', domain: 'code', priority: 'medium', duration_minutes: 90, miss_probability: 0.25 },
  ])

  assert.deepEqual(list.map((t) => t.taskId), [2, 3, 1])
  assert.equal(list[0].riskLabel, 'High risk')
  assert.equal(list[0].missPctText, '72%')
  assert.equal(list[1].riskLabel, 'Moderate risk')
  assert.equal(list[2].riskLabel, 'On track')
})

test('getRehearsalViewState distinguishes loading, error, idle, empty, and ready', () => {
  assert.equal(getRehearsalViewState({ loading: true, error: 'x', data: null }), 'loading')
  assert.equal(getRehearsalViewState({ loading: false, error: 'Boom', data: null }), 'error')
  assert.equal(getRehearsalViewState({ loading: false, error: null, data: null }), 'idle')
  assert.equal(getRehearsalViewState({ loading: false, error: null, data: { total_open_tasks: 0, considered_tasks: 0 } }), 'empty')
  assert.equal(getRehearsalViewState({ loading: false, error: null, data: { total_open_tasks: 2, considered_tasks: 2 } }), 'ready')
})

test('Rehearsal route, nav, lazy loading, and API client wiring', () => {
  assert.equal(parseLocation('/rehearsal', '').tab, 'rehearsal')
  assert.equal(parseLocation('/', '?tab=rehearsal').tab, 'rehearsal')
  assert.equal(buildUrl('rehearsal'), '/rehearsal')
  assert.equal(typeof client.runWeekRehearsal, 'function')

  const appSrc = readSrc('App.jsx')
  assert.match(appSrc, /React\.lazy\(\(\) => import\('\.\/components\/RehearsalView'\)\)/)

  const sidebarSrc = readSrc('components/Sidebar.jsx')
  assert.match(sidebarSrc, /key:\s*'rehearsal'/)

  const mobileSrc = readSrc('components/MobileNavBar.jsx')
  assert.match(mobileSrc, /mobile-tab-rehearsal/)

  const viewSrc = readSrc('components/RehearsalView.jsx')
  assert.match(viewSrc, /Rehearse my week/)
  assert.match(viewSrc, /No open tasks/)
  assert.match(viewSrc, /PRIOR_ESTIMATE_LABEL/)
})
