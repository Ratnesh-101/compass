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
  DEFAULT_REHEARSAL_CONSTRAINTS,
  formatCalibrationLabel,
  formatPercent,
  formatOddsRange,
  formatBreakDaySummary,
  groupSampleBlocksByDay,
  formatUnplacedSampleTasks,
  formatTaskRiskList,
  oddsCaveat,
  formatMinutesShort,
  buildDurationNotes,
  REHEARSAL_ASSUMPTIONS_TEXT,
  createIdlePlaybackState,
  startPlaybackState,
  stepPlaybackState,
  pausePlaybackState,
  resumePlaybackState,
  getPlaybackAnnouncement,
  getRehearsalViewState,
  isWeekUnsafe,
  normalizeHHMM,
  buildConstraintsPayload,
  formatLiftPercent,
  formatOptionCards,
  getOptionsPanelState,
} = await import('../src/utils/rehearsal.js')
const { parseLocation, buildUrl } = await import('../src/router.js')
const client = await import('../src/api/client.js')

test('formatPercent and formatOddsRange format 90% ranges with the plain-language prior label', () => {
  assert.equal(formatPercent(0.424), '42%')
  assert.equal(formatPercent(null), '—')

  const range = formatOddsRange({ low: 0.376, high: 0.524 }, 0.45)
  assert.equal(range.text, '38–52%')
  assert.equal(range.lowPct, 38)
  assert.equal(range.highPct, 52)
  assert.equal(range.pointPct, 45)
  assert.equal(range.label, PRIOR_ESTIMATE_LABEL)
  // Still says plainly that the overrun model is not learned from the student yet.
  assert.equal(range.label, 'typical overruns, not your history yet')
  assert.equal(oddsCaveat(range), '')

  const certain = formatOddsRange({ low: 0.996, high: 1.0 }, 1.0)
  assert.equal(certain.text, '100%')
  assert.match(oddsCaveat(certain), /not certain/)
})

test('formatBreakDaySummary handles both break and clear weeks', () => {
  const clear = formatBreakDaySummary(null, { '2026-12-07': 0 })
  assert.equal(clear.hasBreak, false)
  assert.equal(clear.dateKey, null)
  assert.equal(clear.badgeText, 'No misses in simulations')
  assert.equal(clear.dayLabel, 'No missed deadlines simulated')

  const broken = formatBreakDaySummary('2026-12-10', { '2026-12-10': 0.42 })
  assert.equal(broken.hasBreak, true)
  assert.equal(broken.dateKey, '2026-12-10')
  assert.equal(broken.dayLabel, 'Thu, Dec 10')
  assert.equal(broken.probText, '42%')
  assert.equal(broken.badgeText, 'At risk')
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

test('formatTaskRiskList lists tasks not due this week separately instead of as high risk', () => {
  const list = formatTaskRiskList([
    { task_id: 7, title: 'Semester Essay', due_date: '2026-12-30', miss_probability: 0, not_due_this_week: true, unplaced_probability: 0.6 },
    { task_id: 8, title: 'Backlog', miss_probability: 0, not_due_this_week: true, unplaced_probability: 0 },
    { task_id: 9, title: 'Lab Report', due_date: '2026-12-09', miss_probability: 0.2 },
  ])

  assert.deepEqual(list.map((t) => t.taskId), [9, 8, 7])
  assert.equal(list[0].riskLabel, 'Moderate risk')
  assert.equal(list[2].riskLabel, 'Not due this week')
  assert.equal(list[2].riskLevel, 'later')
  assert.equal(list[2].notDueThisWeek, true)
  assert.equal(list[2].fitPctText, '40%')
  assert.equal(list[1].fitPctText, '100%')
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

  const timelineSrc = readSrc('components/rehearsal/RehearsalTimeline.jsx')
  assert.match(timelineSrc, /Play the week/)
  assert.match(timelineSrc, /Pause/)
  assert.match(timelineSrc, /Replay/)
  assert.match(timelineSrc, /prefers-reduced-motion: reduce/)
  assert.match(timelineSrc, /aria-live="polite"/)
  assert.match(timelineSrc, /Could not be placed in this sample run/)

  const cssSrc = readSrc('index.css')
  assert.match(cssSrc, /\.rehearsal-block-title[\s\S]*?-webkit-line-clamp:\s*2/)
})

test('formatCalibrationLabel and formatOddsRange switch honestly between prior and history', () => {
  assert.equal(formatCalibrationLabel(null), 'typical overruns, not your history yet')
  assert.equal(formatCalibrationLabel({ source: 'prior', events: 14 }), 'typical overruns, not your history yet')
  assert.equal(formatCalibrationLabel({ source: 'history', events: 22 }), 'from your last 22 task events')

  const histOdds = formatOddsRange({ low: 0.4, high: 0.6 }, 0.5, { source: 'history', events: 18 })
  assert.equal(histOdds.label, 'from your last 18 task events')
  assert.equal(formatCalibrationLabel({ source: 'history', events: 40, tasks_with_outcome: 16 }), 'from 16 of your past tasks')
})

test('groupSampleBlocksByDay preserves part/parts and formatUnplacedSampleTasks formats unplaced entries', () => {
  const grouped = groupSampleBlocksByDay(
    ['2026-12-07'],
    [
      {
        task_id: 42,
        title: 'Long Build',
        domain: 'code',
        duration_minutes: 120,
        part: 2,
        parts: 5,
        scheduled_start: '2026-12-07T09:00:00Z',
        scheduled_end: '2026-12-07T11:00:00Z',
      },
    ],
    {},
    null,
    'UTC'
  )
  assert.equal(grouped[0].blocks[0].part, 2)
  assert.equal(grouped[0].blocks[0].parts, 5)

  const unplaced = formatUnplacedSampleTasks([
    {
      task_id: 42,
      title: 'Long Build',
      domain: 'code',
      duration_minutes: 240,
      due_date: '2026-12-08',
      parts: 5,
      unplaced_parts: [4, 5],
      reason: 'Cannot be scheduled before deadline with current calendar load.',
    },
  ])
  assert.equal(unplaced.length, 1)
  assert.equal(unplaced[0].partSummary, 'Parts 4, 5 of 5')
  assert.equal(unplaced[0].durationMinutes, 240)
  assert.equal(unplaced[0].dueLabel, 'Tue, Dec 8')
})

test('Story-run playback reveals day by day, stops on break day, supports pause/resume, and respects reduced motion', () => {
  const days = [
    { dateKey: '2026-12-07', fullLabel: 'Mon, Dec 7', isBreakDay: false, breakProbText: '0%' },
    { dateKey: '2026-12-08', fullLabel: 'Tue, Dec 8', isBreakDay: false, breakProbText: '0%' },
    { dateKey: '2026-12-09', fullLabel: 'Wed, Dec 9', isBreakDay: true, breakProbText: '64%' },
    { dateKey: '2026-12-10', fullLabel: 'Thu, Dec 10', isBreakDay: false, breakProbText: '10%' },
  ]

  const idle = createIdlePlaybackState(days)
  assert.equal(idle.status, 'idle')
  assert.equal(idle.visibleCount, 4)

  // Step-by-step playback stops with emphasis on break day (index 2)
  let st = startPlaybackState(days, false)
  assert.equal(st.status, 'playing')
  assert.equal(st.currentIndex, 0)
  assert.equal(st.visibleCount, 1)

  st = stepPlaybackState(st, days, false)
  assert.equal(st.status, 'playing')
  assert.equal(st.currentIndex, 1)
  assert.equal(st.visibleCount, 2)

  // Pause & resume mid-playback
  st = pausePlaybackState(st)
  assert.equal(st.status, 'paused')
  assert.match(getPlaybackAnnouncement(st, days), /Paused on day 2 of 4/)
  st = resumePlaybackState(st, days, false)
  assert.equal(st.status, 'playing')

  // Next step hits break day -> stops
  st = stepPlaybackState(st, days, false)
  assert.equal(st.status, 'stopped')
  assert.equal(st.currentIndex, 2)
  assert.equal(st.visibleCount, 3)
  assert.match(getPlaybackAnnouncement(st, days), /Stopped on Wed, Dec 9: riskiest day \(64% of simulated weeks first missed a deadline here\)/)

  // Reduced motion: shows everything at once and highlights break day immediately
  const reduced = startPlaybackState(days, true)
  assert.equal(reduced.status, 'stopped')
  assert.equal(reduced.currentIndex, 2)
  assert.equal(reduced.visibleCount, 4)

  // Clear week (no break day): steps through all days and stops at end
  const clearDays = days.map((d) => ({ ...d, isBreakDay: false }))
  let clearSt = startPlaybackState(clearDays, false)
  clearSt = stepPlaybackState(clearSt, clearDays, false)
  clearSt = stepPlaybackState(clearSt, clearDays, false)
  clearSt = stepPlaybackState(clearSt, clearDays, false)
  assert.equal(clearSt.status, 'stopped')
  assert.equal(clearSt.visibleCount, 4)
  assert.match(getPlaybackAnnouncement(clearSt, clearDays), /Finished revealing all 4 days/)
})

test('Week 4 constraint payload, unsafe week detection, and option card formatting', () => {
  assert.equal(isWeekUnsafe(null), false)
  assert.equal(isWeekUnsafe({ all_deadlines_met_probability: 1.0, most_likely_break_day: null }), false)
  assert.equal(isWeekUnsafe({ all_deadlines_met_probability: 0.45, most_likely_break_day: '2026-12-10' }), true)
  assert.equal(isWeekUnsafe({ all_deadlines_met_probability: 0.95, most_likely_break_day: null }), true)

  assert.equal(normalizeHHMM('21:30'), '21:30')
  assert.equal(normalizeHHMM('99:99', '22:00'), '22:00')
  assert.equal(formatLiftPercent(0.384), '+38%')

  const payload = buildConstraintsPayload({
    ...DEFAULT_REHEARSAL_CONSTRAINTS,
    latestEndTime: '21:00',
    allowWeekends: false,
    allowPostpone: true,
    protectedTaskIds: [5, 5, 12],
  })
  assert.deepEqual(payload, {
    latest_end_time: '21:00',
    protected_task_ids: [5, 12],
    allow_weekends: false,
    allow_postpone: true,
  })

  assert.equal(getOptionsPanelState({ loading: true, error: null, optionsData: null }), 'loading')
  assert.equal(getOptionsPanelState({ loading: false, error: 'Fail', optionsData: null }), 'error')
  assert.equal(getOptionsPanelState({ loading: false, error: null, optionsData: null }), 'idle')
  assert.equal(getOptionsPanelState({ loading: false, error: null, optionsData: { options: [] } }), 'empty')
  assert.equal(getOptionsPanelState({ loading: false, error: null, optionsData: { options: [{ option_id: 'opt-1' }] } }), 'ready')

  const cards = formatOptionCards({
    calibration: { source: 'prior', events: 0 },
    baseline: { all_deadlines_met_probability: 0.35, wilson_90: { low: 0.28, high: 0.43 } },
    options: [
      {
        option_id: 'opt-1',
        edit_count: 1,
        edits: [{ type: 'add_evening_block', description: 'Add weekday evening block on Tue, Dec 8 (18:00–21:00)' }],
        all_deadlines_met_probability: 0.80,
        wilson_90: { low: 0.73, high: 0.86 },
        lift: 0.45,
        most_likely_break_day: null,
        break_day_probabilities: {},
      },
    ],
  })
  assert.equal(cards.length, 1)
  assert.equal(cards[0].beforeOddsText, '28–43%')
  assert.equal(cards[0].afterOdds.text, '73–86%')
  assert.equal(cards[0].liftText, '+45%')
  assert.equal(cards[0].breakSummary.hasBreak, false)
})

test('Week 4 Rehearsal options UI, API client, and responsive accessibility wiring', () => {
  assert.equal(typeof client.fetchRehearsalOptions, 'function')

  const viewSrc = readSrc('components/RehearsalView.jsx')
  assert.match(viewSrc, /RehearsalOptionsPanel/)
  assert.match(viewSrc, /isWeekUnsafe\(data\)/)
  assert.match(viewSrc, /fetchRehearsalOptions/)

  const panelSrc = readSrc('components/rehearsal/RehearsalOptionsPanel.jsx')
  assert.match(panelSrc, /Find fixes/)
  assert.match(panelSrc, /Latest finish time/)
  assert.match(panelSrc, /Weekends allowed/)
  assert.match(panelSrc, /Postponing allowed/)
  assert.match(panelSrc, /Don't move/)
  assert.match(panelSrc, /No change within your rules helps/)
  assert.match(panelSrc, /Nothing is applied yet/)
  assert.match(panelSrc, /aria-pressed/)
  assert.match(panelSrc, /aria-live="polite"/)

  const cssSrc = readSrc('index.css')
  assert.match(cssSrc, /\.rehearsal-constraints-grid/)
  assert.match(cssSrc, /\.rehearsal-options-grid/)
  assert.match(cssSrc, /\.rehearsal-protect-btn[\s\S]*?min-height:\s*44px/)
  assert.match(cssSrc, /@media \(max-width:\s*640px\)[\s\S]*?\.rehearsal-constraints-grid/)
})

test('Week 7 sample week wiring, include_demo parity, focus movement, aria-live, and 360px mobile safety', () => {
  assert.equal(typeof client.loadRehearsalSampleWeek, 'function')

  const apiSrc = readSrc('api/rehearsalApi.js')
  assert.match(apiSrc, /\/api\/rehearsal\/sample/)

  const appSrc = readSrc('App.jsx')
  assert.match(appSrc, /<RehearsalView[\s\S]*?isDemoActive=\{isDemoActive\}/)
  assert.match(appSrc, /<RehearsalView[\s\S]*?onSampleLoaded=/)

  const viewSrc = readSrc('components/RehearsalView.jsx')
  assert.match(viewSrc, /Load a sample week/)
  assert.match(viewSrc, /loadRehearsalSampleWeek/)
  assert.match(viewSrc, /includeDemo:\s*Boolean\(includeDemo\)/)
  assert.match(viewSrc, /DemoDataBanner/)
  assert.match(viewSrc, /resultsRef/)
  assert.match(viewSrc, /aria-live="polite"/)
  assert.match(viewSrc, /aria-live="assertive"/)
  assert.match(viewSrc, /role="region"/)
  assert.match(viewSrc, /rehearsal-page/)

  const summarySrc = readSrc('components/rehearsal/RehearsalSummaryCards.jsx')
  assert.match(summarySrc, /<h2[\s\S]*?All deadlines met/)
  assert.match(summarySrc, /<h2[\s\S]*?Riskiest day/)
  assert.doesNotMatch(summarySrc, /Wilson/)
  assert.match(summarySrc, /REHEARSAL_ASSUMPTIONS_TEXT/)

  const cssSrc = readSrc('index.css')
  assert.match(cssSrc, /\.rehearsal-page[\s\S]*?overflow-x:\s*hidden/)
  assert.match(cssSrc, /\.rehearsal-summary-grid[\s\S]*?minmax\(min\(260px,\s*100%\),\s*1fr\)/)
})


test('Timeline explains blocks that are longer or shorter than the estimate', () => {
  assert.equal(formatMinutesShort(120), '2h')
  assert.equal(formatMinutesShort(133), '2h13')
  assert.equal(formatMinutesShort(45), '45m')
  const notes = buildDurationNotes(
    [{ task_id: 1, duration_minutes: 120 }, { task_id: 2, duration_minutes: 60 }, { task_id: 3, duration_minutes: 90 }],
    [{ task_id: 1, duration_minutes: 120 }, { task_id: 1, duration_minutes: 13 }, { task_id: 2, duration_minutes: 60 }],
    [{ task_id: 3, duration_minutes: 70 }],
  )
  assert.equal(notes.get(1), 'planned 2h, 2h13 in this simulated week')
  assert.equal(notes.has(2), false)
  assert.equal(notes.get(3), 'planned 1h30, 1h10 in this simulated week')

  const days = groupSampleBlocksByDay(['2026-12-07'], [
    { task_id: 1, title: 'Essay', duration_minutes: 120, scheduled_start: '2026-12-07T09:00:00Z', scheduled_end: '2026-12-07T11:00:00Z' },
  ], {}, null, 'UTC', notes)
  assert.equal(days[0].blocks[0].durationNote, 'planned 2h, 2h13 in this simulated week')
  const timelineSrc = readSrc('components/rehearsal/RehearsalTimeline.jsx')
  assert.match(timelineSrc, /block\.durationNote/)
  assert.match(timelineSrc, /longer or shorter than your estimate/)
})

test('Plain language: assumptions stated, no Wilson jargon on screen', () => {
  assert.match(REHEARSAL_ASSUMPTIONS_TEXT, /longer|more time/)
  for (const file of ['components/RehearsalView.jsx', 'components/rehearsal/RehearsalSummaryCards.jsx', 'components/rehearsal/RehearsalTimeline.jsx',
    'components/rehearsal/RehearsalOptionsPanel.jsx']) {
    assert.doesNotMatch(readSrc(file), /Wilson interval|prior-based estimate/, file)
  }
})
