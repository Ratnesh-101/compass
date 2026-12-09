import React, { useMemo } from 'react'
import { RefreshCw, AlertTriangle, Info } from 'lucide-react'
import { SkeletonRegion, SkeletonText } from '../Skeleton'
import {
  MIN_CALIBRATION_PREDICTIONS,
  formatBrierScore,
  formatCalibrationBuckets,
  formatRecentForecastRows,
  getAccuracySectionState,
} from '../../utils/rehearsalHistory'

const TONE_COLORS = {
  good: { bg: 'var(--bg-card-soft)', text: 'var(--guide-green-text)' },
  warn: { bg: 'var(--bg-card-soft)', text: 'var(--amber-text)' },
  bad: { bg: 'var(--danger-bg)', text: 'var(--danger-text)' },
  pending: { bg: 'var(--bg-card-soft)', text: 'var(--text-secondary)' },
  neutral: { bg: 'var(--bg-card-soft)', text: 'var(--text-muted)' },
}

export default function RehearsalAccuracySection({
  historyData,
  loading,
  error,
  onRefresh,
}) {
  const sectionState = useMemo(
    () => getAccuracySectionState({ loading, error, historyData }),
    [loading, error, historyData]
  )
  const summary = historyData?.calibration_summary || {}
  const brierText = formatBrierScore(summary.brier_score)
  const minPredictions = Number(summary.min_predictions ?? MIN_CALIBRATION_PREDICTIONS)
  const resolvedPredictions = Number(summary.resolved_predictions ?? 0)
  const resolvedForecasts = Number(summary.resolved_forecasts ?? 0)

  const bucketRows = useMemo(
    () => formatCalibrationBuckets(summary.buckets),
    [summary.buckets]
  )
  const forecastRows = useMemo(
    () => formatRecentForecastRows(historyData?.forecasts),
    [historyData?.forecasts]
  )
  const historyAnnouncement = useMemo(() => {
    if (loading) return 'Refreshing forecast history.'
    if (error) return `Forecast history error: ${error}`
    if (sectionState === 'ready') return `Loaded ${resolvedPredictions} resolved task predictions.`
    return ''
  }, [loading, error, sectionState, resolvedPredictions])

  return (
    <section
      aria-labelledby="rehearsal-accuracy-heading"
      className="rehearsal-accuracy-section"
      style={{
        background: 'var(--bg-card)',
        border: '1px solid var(--border)',
        borderRadius: 'var(--radius-card)',
        padding: '18px 20px',
        display: 'flex',
        flexDirection: 'column',
        gap: '14px',
        minWidth: 0,
        maxWidth: '100%',
      }}
    >
      <div aria-live="polite" className="sr-only">
        {historyAnnouncement}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
        <div>
          <h2 id="rehearsal-accuracy-heading" style={{ fontSize: '16px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
            How accurate have we been?
          </h2>
          <p className="helper-text" style={{ marginTop: '3px' }}>
            Stored forecasts are scored once task deadlines pass using your task completion history.
          </p>
        </div>

        <button
          id="btn-refresh-rehearsal-history"
          type="button"
          onClick={onRefresh}
          disabled={loading}
          aria-busy={loading}
          className="btn-secondary"
          style={{ minHeight: '44px', minWidth: '44px', opacity: loading ? 0.75 : 1 }}
        >
          <RefreshCw size={15} strokeWidth={1.8} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
          <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
        </button>
      </div>

      {sectionState === 'loading' && (
        <SkeletonRegion label="Loading forecast accuracy history" className="sk-card">
          <SkeletonText lines={3} />
        </SkeletonRegion>
      )}

      {sectionState === 'error' && (
        <div
          role="alert"
          style={{
            background: 'var(--danger-bg)',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-btn)',
            padding: '12px 14px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '10px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--danger-text)', fontSize: '13.5px' }}>
            <AlertTriangle size={16} strokeWidth={1.8} aria-hidden="true" />
            <span>{error || 'Could not load forecast accuracy history.'}</span>
          </div>
          <button type="button" onClick={onRefresh} className="btn-secondary" style={{ minHeight: '44px', minWidth: '44px' }}>
            Try again
          </button>
        </div>
      )}

      {sectionState === 'empty' && (
        <div
          role="status"
          style={{
            background: 'var(--bg-card-soft)',
            border: '1px dashed var(--border)',
            borderRadius: 'var(--radius-btn)',
            padding: '16px 18px',
            display: 'flex',
            flexDirection: 'column',
            gap: '6px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontWeight: '600', fontSize: '14px', color: 'var(--text-primary)' }}>
            <Info size={16} strokeWidth={1.8} aria-hidden="true" />
            <span>Not enough data yet — no forecasts recorded</span>
          </div>
          <p className="helper-text" style={{ margin: 0 }}>
            Run a rehearsal to record today&apos;s forecast. After at least {minPredictions} task deadlines pass without being moved or deleted, we will show your Brier score and probability buckets here.
          </p>
        </div>
      )}

      {sectionState === 'insufficient' && (
        <div
          role="status"
          style={{
            background: 'var(--bg-card-soft)',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-btn)',
            padding: '14px 16px',
            display: 'flex',
            flexDirection: 'column',
            gap: '6px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
            <span style={{ fontWeight: '600', fontSize: '14px', color: 'var(--text-primary)' }}>
              Not enough data yet
            </span>
            <span className="mono" style={{ fontSize: '12.5px', fontWeight: '600', color: 'var(--text-secondary)' }}>
              {resolvedPredictions} / {minPredictions} resolved predictions
            </span>
          </div>
          <p className="helper-text" style={{ margin: 0 }}>
            We withhold calibration scores until {minPredictions} task predictions have reached their deadlines so noisy early samples do not mislead you.
          </p>
        </div>
      )}

      {sectionState === 'ready' && (
        <>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: '12px',
              padding: '12px 14px',
              background: 'var(--bg-card-soft)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-btn)',
            }}
          >
            <div>
              <div className="helper-text" style={{ fontSize: '12px', textTransform: 'uppercase', letterSpacing: '0.04em', fontWeight: '600' }}>
                Brier score
              </div>
              <div className="mono" style={{ fontSize: '24px', fontWeight: '600', color: 'var(--text-primary)' }}>
                {brierText}
              </div>
              <div className="helper-text" style={{ fontSize: '12px' }}>
                0.000 is perfect · 0.250 is a coin flip (lower is better)
              </div>
            </div>
            <div style={{ textAlign: 'left' }}>
              <div className="mono" style={{ fontSize: '14px', fontWeight: '600', color: 'var(--text-primary)' }}>
                {resolvedPredictions} resolved task predictions
              </div>
              <div className="helper-text" style={{ fontSize: '12px' }}>
                Across {resolvedForecasts} scored forecast{resolvedForecasts === 1 ? '' : 's'}
              </div>
            </div>
          </div>

          <div
            className="rehearsal-table-scroll"
            tabIndex={0}
            role="region"
            aria-label="Calibration buckets table"
          >
            <table className="rehearsal-accuracy-table">
              <caption>Predicted miss risk vs. actual miss rate</caption>
              <thead>
                <tr>
                  <th scope="col">Predicted miss risk</th>
                  <th scope="col">Predictions</th>
                  <th scope="col">Predicted miss</th>
                  <th scope="col">Actual miss</th>
                  <th scope="col">Calibration</th>
                </tr>
              </thead>
              <tbody>
                {bucketRows.map((b) => {
                  const tone = TONE_COLORS[b.calibration.tone] || TONE_COLORS.neutral
                  return (
                    <tr key={b.label}>
                      <th scope="row">{b.label}</th>
                      <td className="mono">{b.count}</td>
                      <td className="mono">{b.predictedPctText}</td>
                      <td className="mono">{b.actualPctText}</td>
                      <td>
                        <span
                          className="rehearsal-accuracy-badge"
                          style={{ background: tone.bg, color: tone.text }}
                        >
                          <span aria-hidden="true">{b.calibration.symbol}</span>{' '}
                          <span>{b.calibration.label}</span>
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      )}

      {forecastRows.length > 0 && (
        <div
          className="rehearsal-table-scroll"
          tabIndex={0}
          role="region"
          aria-label="Recent stored forecasts table"
        >
          <table className="rehearsal-accuracy-table">
            <caption>Recent stored forecasts (at most one per local day)</caption>
            <thead>
              <tr>
                <th scope="col">Date</th>
                <th scope="col">Predicted all-met</th>
                <th scope="col">Source</th>
                <th scope="col">Tasks</th>
                <th scope="col">Outcome</th>
              </tr>
            </thead>
            <tbody>
              {forecastRows.map((row) => {
                const tone = TONE_COLORS[row.outcome.tone] || TONE_COLORS.neutral
                return (
                  <tr key={row.key}>
                    <th scope="row">{row.dateText}</th>
                    <td className="mono">{row.oddsText}</td>
                    <td>{row.sourceLabel}</td>
                    <td className="mono">{row.taskCount}</td>
                    <td>
                      <span
                        className="rehearsal-accuracy-badge"
                        style={{ background: tone.bg, color: tone.text }}
                      >
                        <span aria-hidden="true">{row.outcome.symbol}</span>{' '}
                        <span>{row.outcome.label}</span>
                      </span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
