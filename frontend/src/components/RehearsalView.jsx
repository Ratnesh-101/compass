import React, { useState, useMemo, useCallback } from 'react'
import { Play, AlertTriangle, Calendar, RefreshCw } from 'lucide-react'
import DarkModeToggle from './DarkModeToggle'
import { SkeletonRegion, SkeletonBlock, SkeletonText } from './Skeleton'
import RehearsalSummaryCards from './rehearsal/RehearsalSummaryCards'
import RehearsalTimeline from './rehearsal/RehearsalTimeline'
import RehearsalRiskList from './rehearsal/RehearsalRiskList'
import RehearsalOptionsPanel from './rehearsal/RehearsalOptionsPanel'
import { runWeekRehearsal, fetchRehearsalOptions } from '../api/client'
import {
  DEFAULT_REHEARSAL_CONSTRAINTS,
  buildConstraintsPayload,
  formatOddsRange,
  formatBreakDaySummary,
  groupSampleBlocksByDay,
  formatUnplacedSampleTasks,
  formatTaskRiskList,
  getRehearsalViewState,
  isWeekUnsafe,
  PRIOR_ESTIMATE_LABEL,
} from '../utils/rehearsal'

export default function RehearsalView({ isDarkMode, onToggleDarkMode, onNavigateToTimeline }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [constraints, setConstraints] = useState(DEFAULT_REHEARSAL_CONSTRAINTS)
  const [optionsData, setOptionsData] = useState(null)
  const [optionsLoading, setOptionsLoading] = useState(false)
  const [optionsError, setOptionsError] = useState(null)
  const [optionsStale, setOptionsStale] = useState(false)

  const handleRunRehearsal = useCallback(async () => {
    setLoading(true)
    setError(null)
    setOptionsData(null)
    setOptionsError(null)
    setOptionsStale(false)
    try {
      const result = await runWeekRehearsal({ runs: 200, seed: 42 })
      setData(result)
    } catch (err) {
      setError(err?.message || 'Could not complete the rehearsal. Please try again.')
    } finally {
      setLoading(false)
    }
  }, [])

  const handleChangeConstraints = useCallback((nextConstraints) => {
    setConstraints(nextConstraints)
    setOptionsStale(true)
  }, [])

  const handleFindFixes = useCallback(async () => {
    setOptionsLoading(true)
    setOptionsError(null)
    try {
      const result = await fetchRehearsalOptions({
        runs: data?.runs || 200,
        seed: data?.seed ?? 42,
        constraints: buildConstraintsPayload(constraints),
      })
      setOptionsData(result)
      setOptionsStale(false)
    } catch (err) {
      setOptionsError(err?.message || 'Could not search for fix options. Please try again.')
    } finally {
      setOptionsLoading(false)
    }
  }, [data, constraints])

  const viewState = useMemo(() => getRehearsalViewState({ loading, error, data }), [loading, error, data])

  const odds = useMemo(
    () => (data ? formatOddsRange(data.wilson_90, data.all_deadlines_met_probability, data.calibration) : null),
    [data]
  )
  const breakSummary = useMemo(
    () => (data ? formatBreakDaySummary(data.most_likely_break_day, data.break_day_probabilities) : null),
    [data]
  )
  const timelineDays = useMemo(() => {
    if (!data) return []
    return groupSampleBlocksByDay(
      data.horizon_days,
      data.sample_timeline?.scheduled,
      data.break_day_probabilities,
      data.most_likely_break_day,
      data.timezone || 'UTC'
    )
  }, [data])
  const unplacedTasks = useMemo(
    () => (data ? formatUnplacedSampleTasks(data.sample_timeline?.unassigned) : []),
    [data]
  )
  const riskList = useMemo(
    () => (data ? formatTaskRiskList(data.per_task_miss_probability) : []),
    [data]
  )

  return (
    <div style={{ flex: 1, overflowY: 'auto', background: 'var(--bg-app)', padding: '24px' }}>
      <div style={{ maxWidth: '1200px', margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '18px' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px' }}>
          <div>
            <h1 style={{ fontSize: '26px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
              Week Rehearsal
            </h1>
            <p className="helper-text" style={{ marginTop: '4px' }}>
              Stress-test the next 7 days against your saved working hours, calendar blocks, and deadlines.
            </p>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
            <button
              id="btn-rehearse-week"
              type="button"
              onClick={handleRunRehearsal}
              disabled={loading}
              className="btn-primary-amber"
              aria-busy={loading}
              style={{ minHeight: '44px', minWidth: '44px', opacity: loading ? 0.75 : 1 }}
            >
              {loading ? <RefreshCw size={16} strokeWidth={1.8} className="animate-spin" aria-hidden="true" /> : <Play size={16} strokeWidth={1.8} aria-hidden="true" />}
              <span>{loading ? 'Rehearsing…' : 'Rehearse my week'}</span>
            </button>
            <DarkModeToggle id="rehearsal-theme-toggle" isDarkMode={isDarkMode} onToggleDarkMode={onToggleDarkMode} />
          </div>
        </div>

        {viewState === 'idle' && (
          <section
            aria-label="Rehearsal introduction"
            style={{
              background: 'var(--bg-card)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-card)',
              padding: '28px 24px',
              display: 'flex',
              flexDirection: 'column',
              gap: '10px',
            }}
          >
            <h2 style={{ fontSize: '16px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
              Preview where your week might break before it happens
            </h2>
            <p style={{ color: 'var(--text-secondary)', maxWidth: '640px' }}>
              Runs 200 deterministic simulations over your open tasks and saved schedule preferences using a{' '}
              <strong>{PRIOR_ESTIMATE_LABEL}</strong> of task overruns until 15 task events are recorded. Nothing on your schedule is modified.
            </p>
          </section>
        )}

        {viewState === 'loading' && (
          <SkeletonRegion label="Running 200 week simulations" className="sk-tab">
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '14px' }}>
              <div className="sk-card"><SkeletonText lines={3} /></div>
              <div className="sk-card"><SkeletonText lines={3} /></div>
            </div>
            <div className="sk-card" style={{ marginTop: '14px' }}>
              <SkeletonBlock width="45%" height={18} />
              <div style={{ height: '12px' }} />
              <SkeletonText lines={4} />
            </div>
          </SkeletonRegion>
        )}

        {viewState === 'error' && (
          <section
            role="alert"
            style={{
              background: 'var(--danger-bg)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-card)',
              padding: '18px 20px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: '12px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', color: 'var(--danger-text)' }}>
              <AlertTriangle size={18} strokeWidth={1.8} aria-hidden="true" />
              <span style={{ fontWeight: '500' }}>{error}</span>
            </div>
            <button
              type="button"
              onClick={handleRunRehearsal}
              className="btn-secondary"
              style={{ minHeight: '44px', minWidth: '44px' }}
            >
              Try again
            </button>
          </section>
        )}

        {viewState === 'empty' && (
          <section
            role="status"
            style={{
              background: 'var(--bg-card)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-card)',
              padding: '32px 24px',
              textAlign: 'center',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: '10px',
            }}
          >
            <Calendar size={28} strokeWidth={1.8} style={{ color: 'var(--text-muted)' }} aria-hidden="true" />
            <h2 style={{ fontSize: '16px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
              No open tasks to rehearse
            </h2>
            <p className="helper-text" style={{ maxWidth: '460px' }}>
              You currently have no open tasks. Add tasks with deadlines or durations in your Timeline, then run a rehearsal.
            </p>
            {onNavigateToTimeline && (
              <button
                type="button"
                onClick={onNavigateToTimeline}
                className="btn-secondary"
                style={{ minHeight: '44px', marginTop: '6px' }}
              >
                Open Timeline
              </button>
            )}
          </section>
        )}

        {viewState === 'ready' && data && odds && breakSummary && (
          <>
            <RehearsalSummaryCards data={data} odds={odds} breakSummary={breakSummary} />

            {data.tasks_truncated && data.truncation_note && (
              <div role="note" className="helper-text" style={{ padding: '10px 14px', background: 'var(--bg-card-soft)', border: '1px solid var(--border)', borderRadius: 'var(--radius-card)' }}>
                {data.truncation_note}
              </div>
            )}

            <RehearsalTimeline data={data} timelineDays={timelineDays} unplacedTasks={unplacedTasks} />

            <RehearsalRiskList riskList={riskList} />

            {isWeekUnsafe(data) && (
              <RehearsalOptionsPanel
                data={data}
                constraints={constraints}
                onChangeConstraints={handleChangeConstraints}
                onFindFixes={handleFindFixes}
                optionsData={optionsData}
                loading={optionsLoading}
                error={optionsError}
                stale={optionsStale}
              />
            )}
          </>
        )}
      </div>
    </div>
  )
}
