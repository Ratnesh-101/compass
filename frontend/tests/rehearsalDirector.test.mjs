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
  mergeServerConstraints,
  removeRuleChipFromConstraints,
  stripChipFragmentFromRulesText,
  optionTouchesPreferences,
  formatConfirmChangeLines,
  formatApplyResultSummary,
} = await import('../src/utils/rehearsalDirector.js')
const { formatOptionCards, DEFAULT_REHEARSAL_CONSTRAINTS } = await import('../src/utils/rehearsal.js')
const client = await import('../src/api/client.js')

test('removeRuleChipFromConstraints and stripChipFragmentFromRulesText update rules cleanly', () => {
  const start = {
    ...DEFAULT_REHEARSAL_CONSTRAINTS,
    latestEndTime: '21:00',
    allowWeekends: false,
    allowPostpone: false,
    protectedTaskIds: [10, 12],
  }

  const afterTime = removeRuleChipFromConstraints({ kind: 'latest_end_time', value: '21:00' }, start)
  assert.equal(afterTime.latestEndTime, '22:00')
  assert.equal(afterTime.allowWeekends, false)

  const afterWeekend = removeRuleChipFromConstraints({ kind: 'allow_weekends', value: false }, afterTime)
  assert.equal(afterWeekend.allowWeekends, true)

  const afterPostpone = removeRuleChipFromConstraints({ kind: 'allow_postpone', value: false }, afterWeekend)
  assert.equal(afterPostpone.allowPostpone, true)

  const afterTask = removeRuleChipFromConstraints({ kind: 'protected_task', task_id: 10 }, afterPostpone)
  assert.deepEqual(afterTask.protectedTaskIds, [12])

  const stripped = stripChipFragmentFromRulesText(
    "nothing after 9 pm, no weekends, don't move the essay",
    { fragment: 'no weekends' }
  )
  assert.equal(stripped, "nothing after 9 pm, don't move the essay")

  const merged = mergeServerConstraints({
    latest_end_time: '21:30',
    allow_weekends: false,
    allow_postpone: true,
    protected_task_ids: [7, 9],
  })
  assert.deepEqual(merged, {
    latestEndTime: '21:30',
    allowWeekends: false,
    allowPostpone: true,
    protectedTaskIds: [7, 9],
  })
})

test('optionTouchesPreferences, formatConfirmChangeLines, and formatApplyResultSummary describe exact changes', () => {
  const opt = {
    option_id: 'opt-1',
    edit_count: 2,
    edits: [
      {
        type: 'postpone_task',
        task_id: 4,
        title: 'Essay Draft',
        old_due: '2026-12-10',
        new_due_date: '2026-12-15',
        description: 'Postpone "Essay Draft" deadline to Tue, Dec 15',
      },
      {
        type: 'add_weekend_day',
        date: '2026-12-12',
        weekday: 'Saturday',
        start_time: '09:00',
        end_time: '18:00',
        description: 'Add weekend work day on Sat, Dec 12 (09:00–18:00)',
      },
    ],
    all_deadlines_met_probability: 0.85,
    wilson_90: { low: 0.78, high: 0.91 },
    lift: 0.4,
  }

  const cards = formatOptionCards({ options: [opt], baseline: { all_deadlines_met_probability: 0.45 } })
  assert.equal(cards.length, 1)
  assert.equal(cards[0].rawEdits.length, 2)
  assert.equal(optionTouchesPreferences(cards[0]), true)

  const lines = formatConfirmChangeLines(cards[0])
  assert.equal(lines.length, 2)
  assert.match(lines[0].title, /Essay Draft/)
  assert.match(lines[0].detail, /2026-12-10.*2026-12-15/)
  assert.match(lines[1].detail, /affects future weeks too/i)

  const appliedMsg = formatApplyResultSummary({
    applied_count: 2,
    preferences_updated: true,
    summary: 'Applied 2 schedule changes.',
    undone: false,
  })
  assert.match(appliedMsg, /affects future weeks too/i)

  const undoneMsg = formatApplyResultSummary({
    undone: true,
    undoMessage: 'Rehearsal changes undone and previous values restored.',
  })
  assert.match(undoneMsg, /undone/i)
})

test('Week 5 API client exports, Dialog reuse, 44px targets, and apply/undo rerun wiring', () => {
  assert.equal(typeof client.fetchRehearsalOptions, 'function')
  assert.equal(typeof client.applyRehearsalOption, 'function')
  assert.equal(typeof client.undoRehearsalApply, 'function')

  const apiSrc = readSrc('api/rehearsalApi.js')
  assert.match(apiSrc, /rules_text/)
  assert.match(apiSrc, /\/api\/rehearsal\/apply/)
  assert.match(apiSrc, /\/api\/rehearsal\/undo/)

  const rulesBarSrc = readSrc('components/rehearsal/RehearsalRulesBar.jsx')
  assert.match(rulesBarSrc, /Tell it your rules/)
  assert.match(rulesBarSrc, /Remove rule:/)
  assert.match(rulesBarSrc, /minHeight:\s*'44px'/)

  const dialogSrc = readSrc('components/rehearsal/RehearsalApplyDialog.jsx')
  assert.match(dialogSrc, /import Dialog from '\.\.\/Dialog'/)
  assert.match(dialogSrc, /Confirm schedule changes/)
  assert.match(dialogSrc, /affects future weeks too/i)
  assert.match(dialogSrc, /Confirm and apply/)

  const panelSrc = readSrc('components/rehearsal/RehearsalOptionsPanel.jsx')
  assert.match(panelSrc, /RehearsalRulesBar/)
  assert.match(panelSrc, /Apply this fix/)

  const viewSrc = readSrc('components/RehearsalView.jsx')
  assert.match(viewSrc, /RehearsalApplyDialog/)
  assert.match(viewSrc, /applyRehearsalOption/)
  assert.match(viewSrc, /undoRehearsalApply/)
  assert.match(viewSrc, /Undo/)
  assert.match(viewSrc, /executeRehearsalRun/)

  const cssSrc = readSrc('index.css')
  assert.match(cssSrc, /\.rehearsal-rule-chip-remove[\s\S]*?min-width:\s*44px[\s\S]*?min-height:\s*44px/)
  assert.match(cssSrc, /\.rehearsal-rules-input[\s\S]*?min-height:\s*44px/)
})

test('buildHoursUpdate turns a confirmed study-hours sentence into a preferences update', async () => {
  const { buildHoursUpdate } = await import('../src/utils/rehearsalDirector.js')
  assert.deepEqual(
    buildHoursUpdate({ work_start_time: '20:00', work_end_time: '23:00', work_days: [1, 2, 3, 4, 5, 6, 7] }),
    { work_start_time: '20:00', work_end_time: '23:00', work_days: [1, 2, 3, 4, 5, 6, 7] },
  )
  // "weekends too" adds to the days the last rehearsal actually used.
  assert.deepEqual(buildHoursUpdate({ work_start_time: null, work_end_time: null, add_days: [6, 7] }, [1, 3]), { work_days: [1, 3, 6, 7] })
  assert.deepEqual(buildHoursUpdate({ work_start_time: '18:30', work_end_time: '22:00', work_days: null }), { work_start_time: '18:30', work_end_time: '22:00' })
  assert.equal(buildHoursUpdate(null), null)
})

test('Rules bar offers stated study hours for confirmation and explains anything not understood', () => {
  const src = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src', 'components', 'rehearsal', 'RehearsalRulesBar.jsx'), 'utf8')
  assert.match(src, /RehearsalHoursProposal/)
  assert.match(src, /Not understood, so nothing changed/)
  const proposal = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src', 'components', 'rehearsal', 'RehearsalHoursProposal.jsx'), 'utf8')
  assert.match(proposal, /Use these hours/)
  assert.match(proposal, /Nothing has changed yet/)
  const hours = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src', 'components', 'rehearsal', 'RehearsalStudyHours.jsx'), 'utf8')
  assert.match(hours, /whole app/)
  assert.match(hours, /past midnight are not supported/)
})
