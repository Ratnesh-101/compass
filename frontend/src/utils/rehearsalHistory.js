// Pure formatting and state helpers for the Week Rehearsal accuracy & history section.

import { formatDayLabel, formatOddsRange, formatPercent } from './rehearsal.js'

export const MIN_CALIBRATION_PREDICTIONS = 20

export function getAccuracySectionState({ loading, error, historyData }) {
  if (loading && !historyData) return 'loading'
  if (error && !historyData) return 'error'
  if (!historyData) return 'empty'

  const summary = historyData.calibration_summary || {}
  const forecasts = Array.isArray(historyData.forecasts) ? historyData.forecasts : []
  const totalForecasts = Number(historyData.total_forecasts ?? forecasts.length)
  const resolvedPredictions = Number(summary.resolved_predictions ?? 0)

  if (summary.enough_data) return 'ready'
  if (totalForecasts === 0 && resolvedPredictions === 0 && forecasts.length === 0) {
    return 'empty'
  }
  return 'insufficient'
}

export function formatBrierScore(score) {
  if (score === null || score === undefined || score === '') return null
  const num = Number(score)
  if (!Number.isFinite(num)) return null
  return num.toFixed(3)
}

export function describeBucketCalibration(bucket) {
  const count = Number(bucket?.count ?? 0)
  if (!Number.isFinite(count) || count <= 0) {
    return { symbol: '·', label: 'No data', tone: 'neutral' }
  }
  const pred = Number(bucket.predicted_miss_rate)
  const actual = Number(bucket.actual_miss_rate)
  if (!Number.isFinite(pred) || !Number.isFinite(actual)) {
    return { symbol: '·', label: 'No data', tone: 'neutral' }
  }
  const diffPct = Math.round((actual - pred) * 100)
  if (Math.abs(diffPct) <= 5) {
    return { symbol: '✓', label: 'Well calibrated', tone: 'good' }
  }
  if (diffPct > 5) {
    return { symbol: '▲', label: `+${diffPct}% more misses than predicted`, tone: 'warn' }
  }
  return { symbol: '▼', label: `${Math.abs(diffPct)}% fewer misses than predicted`, tone: 'good' }
}

export function formatCalibrationBuckets(buckets = []) {
  if (!Array.isArray(buckets)) return []
  return buckets.map((b) => {
    const count = Number(b?.count ?? 0)
    return {
      label: b?.label || 'Bucket',
      count,
      predictedPctText: count > 0 ? formatPercent(b?.predicted_miss_rate) : '—',
      actualPctText: count > 0 ? formatPercent(b?.actual_miss_rate) : '—',
      calibration: describeBucketCalibration(b),
    }
  })
}

export function formatForecastOutcome(forecast) {
  if (!forecast?.resolved_at || !forecast?.outcome) {
    return { symbol: '…', label: 'Pending deadlines', tone: 'pending' }
  }
  const scored = Number(forecast.outcome.scored_tasks ?? 0)
  const met = Number(forecast.outcome.met_count ?? 0)
  const missed = Number(forecast.outcome.missed_count ?? 0)
  if (scored === 0) {
    return { symbol: '–', label: 'Excluded (moved or deleted)', tone: 'neutral' }
  }
  if (missed === 0) {
    return { symbol: '✓', label: `All met (${met}/${scored})`, tone: 'good' }
  }
  return { symbol: '!', label: `${missed} of ${scored} missed`, tone: 'bad' }
}

export function formatRecentForecastRows(forecasts = []) {
  if (!Array.isArray(forecasts)) return []
  return forecasts.map((f, idx) => {
    const dateKey = f?.forecast_local_date || String(f?.created_at || '').slice(0, 10)
    const { fullLabel } = formatDayLabel(dateKey)
    const odds = formatOddsRange(
      f?.wilson_90,
      f?.predicted_all_met_probability,
      { source: f?.calibration_source || 'prior' }
    )
    const taskCount = Number(f?.task_count ?? (Array.isArray(f?.per_task_predictions) ? f.per_task_predictions.length : 0))
    const sourceLabel = f?.calibration_source === 'history' ? 'History' : 'Priors'
    return {
      key: f?.id ?? `forecast-${idx}-${dateKey}`,
      dateText: fullLabel || dateKey,
      dateIso: dateKey,
      oddsText: odds.text,
      sourceLabel,
      taskCount,
      outcome: formatForecastOutcome(f),
    }
  })
}
