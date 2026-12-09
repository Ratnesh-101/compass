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
  MIN_CALIBRATION_PREDICTIONS,
  getAccuracySectionState,
  formatBrierScore,
  describeBucketCalibration,
  formatCalibrationBuckets,
  formatForecastOutcome,
  formatRecentForecastRows,
} = await import('../src/utils/rehearsalHistory.js')
const client = await import('../src/api/client.js')

test('getAccuracySectionState handles loading, error, empty, insufficient, and ready honestly', () => {
  assert.equal(getAccuracySectionState({ loading: true, error: null, historyData: null }), 'loading')
  assert.equal(getAccuracySectionState({ loading: false, error: 'Failed', historyData: null }), 'error')
  assert.equal(getAccuracySectionState({ loading: false, error: null, historyData: null }), 'empty')
  assert.equal(
    getAccuracySectionState({
      loading: false,
      error: null,
      historyData: {
        total_forecasts: 0,
        forecasts: [],
        calibration_summary: { enough_data: false, resolved_predictions: 0 },
      },
    }),
    'empty'
  )
  assert.equal(
    getAccuracySectionState({
      loading: false,
      error: null,
      historyData: {
        total_forecasts: 2,
        forecasts: [{ id: 1 }],
        calibration_summary: { enough_data: false, resolved_predictions: 12 },
      },
    }),
    'insufficient'
  )
  assert.equal(
    getAccuracySectionState({
      loading: false,
      error: null,
      historyData: {
        total_forecasts: 5,
        forecasts: [{ id: 1 }],
        calibration_summary: { enough_data: true, resolved_predictions: 24, brier_score: 0.142 },
      },
    }),
    'ready'
  )
})

test('formatBrierScore, describeBucketCalibration, and formatCalibrationBuckets use text+symbol labels', () => {
  assert.equal(MIN_CALIBRATION_PREDICTIONS, 20)
  assert.equal(formatBrierScore(null), null)
  assert.equal(formatBrierScore(0.1424), '0.142')

  const well = describeBucketCalibration({ count: 10, predicted_miss_rate: 0.2, actual_miss_rate: 0.22 })
  assert.equal(well.symbol, '✓')
  assert.equal(well.label, 'Well calibrated')

  const under = describeBucketCalibration({ count: 10, predicted_miss_rate: 0.2, actual_miss_rate: 0.45 })
  assert.equal(under.symbol, '▲')
  assert.match(under.label, /\+25% more misses/)

  const over = describeBucketCalibration({ count: 10, predicted_miss_rate: 0.6, actual_miss_rate: 0.4 })
  assert.equal(over.symbol, '▼')
  assert.match(over.label, /20% fewer misses/)

  const empty = describeBucketCalibration({ count: 0, predicted_miss_rate: null, actual_miss_rate: null })
  assert.equal(empty.label, 'No data')

  const rows = formatCalibrationBuckets([
    { label: '0–25%', count: 10, predicted_miss_rate: 0.15, actual_miss_rate: 0.2 },
    { label: '25–50%', count: 0, predicted_miss_rate: null, actual_miss_rate: null },
  ])
  assert.equal(rows[0].predictedPctText, '15%')
  assert.equal(rows[0].actualPctText, '20%')
  assert.equal(rows[1].predictedPctText, '—')
  assert.equal(rows[1].actualPctText, '—')
})

test('formatForecastOutcome and formatRecentForecastRows format pending, met, missed, and excluded states', () => {
  assert.equal(formatForecastOutcome({ resolved_at: null }).label, 'Pending deadlines')
  assert.equal(
    formatForecastOutcome({ resolved_at: '2026-12-10T00:00:00Z', outcome: { scored_tasks: 0 } }).label,
    'Excluded (moved or deleted)'
  )
  assert.equal(
    formatForecastOutcome({
      resolved_at: '2026-12-10T00:00:00Z',
      outcome: { scored_tasks: 3, met_count: 3, missed_count: 0 },
    }).label,
    'All met (3/3)'
  )
  assert.equal(
    formatForecastOutcome({
      resolved_at: '2026-12-10T00:00:00Z',
      outcome: { scored_tasks: 4, met_count: 3, missed_count: 1 },
    }).label,
    '1 of 4 missed'
  )

  const rows = formatRecentForecastRows([
    {
      id: 9,
      forecast_local_date: '2026-12-08',
      predicted_all_met_probability: 0.72,
      wilson_90: { low: 0.65, high: 0.78 },
      calibration_source: 'history',
      task_count: 4,
      resolved_at: null,
      outcome: null,
    },
  ])
  assert.equal(rows.length, 1)
  assert.equal(rows[0].dateText, 'Tue, Dec 8')
  assert.equal(rows[0].oddsText, '65–78%')
  assert.equal(rows[0].sourceLabel, 'History')
  assert.equal(rows[0].taskCount, 4)
  assert.equal(rows[0].outcome.label, 'Pending deadlines')
})

test('Accuracy UI section is wired, accessible (real table, keyboard scroll, text labels), and uses history API', () => {
  assert.equal(typeof client.fetchRehearsalHistory, 'function')

  const viewSrc = readSrc('components/RehearsalView.jsx')
  assert.match(viewSrc, /RehearsalAccuracySection/)
  assert.match(viewSrc, /fetchRehearsalHistory/)

  const sectionSrc = readSrc('components/rehearsal/RehearsalAccuracySection.jsx')
  assert.match(sectionSrc, /How accurate have we been\?/)
  assert.match(sectionSrc, /Not enough data yet/)
  assert.match(sectionSrc, /<table className="rehearsal-accuracy-table">/)
  assert.match(sectionSrc, /<caption>/)
  assert.match(sectionSrc, /<th scope="col">/)
  assert.match(sectionSrc, /<th scope="row">/)
  assert.match(sectionSrc, /tabIndex=\{0\}/)
  assert.match(sectionSrc, /aria-labelledby="rehearsal-accuracy-heading"/)

  const cssSrc = readSrc('index.css')
  assert.match(cssSrc, /\.rehearsal-accuracy-table/)
  assert.match(cssSrc, /\.rehearsal-table-scroll:focus-visible/)
})
