import React, { useState, useMemo, useCallback } from 'react'
import { Play, AlertTriangle, CheckCircle2, Calendar, Clock, RefreshCw } from 'lucide-react'
import DarkModeToggle from './DarkModeToggle'
import { SkeletonRegion, SkeletonBlock, SkeletonText } from './Skeleton'
import { runWeekRehearsal } from '../api/client'
import {
  formatOddsRange,
  formatBreakDaySummary,
  groupSampleBlocksByDay,
  formatTaskRiskList,
  getRehearsalViewState,
  PRIOR_ESTIMATE_LABEL,
} from '../utils/rehearsal'

const RISK_STYLES = {
  high: { bg: 'var(--danger-bg)', text: 'var(--danger-text)', prefix: '!' },
  medium: { bg: 'var(--bg-card-soft)', text: 'var(--amber-text)', prefix: '~' },
  low: { bg: 'var(--bg-card-soft)', text: 'var(--text-secondary)', prefix: '·' },
  clear: { bg: 'var(--bg-card-soft)', text: 'var(--guide-green-text)', prefix: '✓' },
}

export default function RehearsalView({ isDarkMode, onToggleDarkMode, onNavigateToTimeline }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const handleRunRehearsal = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const result = await runWeekRehearsal({ runs: 200, seed: 42 })
      setData(result)
    } catch (err) {
      setError(err?.message || 'Could not complete the rehearsal. Please try again.')
    } finally {
      setLoading(false)
    }
  }, [])

  const viewState = useMemo(() => getRehearsalViewState({ loading, error, data }), [loading, error, data])

  const odds = useMemo(
    () => (data ? formatOddsRange(data.wilson_90, data.all_deadlines_met_probability) : null),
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
  const riskList = useMemo(
    () => (data ? formatTaskRiskList(data.per_task_miss_probability) : []),
    [data]
  )

  return (
    <div style={{ flex: 1, overflowY: 'auto', background: 'var(--bg-app)', padding: '24px' }}>
      <div style={{ maxWidth: '1200px', margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '18px' }}>
        {/* Header */}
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

        {/* Idle State */}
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
              <strong>{PRIOR_ESTIMATE_LABEL}</strong> of task overruns. Nothing on your schedule is modified.
            </p>
          </section>
        )}

        {/* Loading State */}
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

        {/* Error State */}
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

        {/* Empty State */}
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

        {/* Ready State */}
        {viewState === 'ready' && data && odds && breakSummary && (
          <>
            {/* Summary Cards */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '14px' }}>
              <section
                aria-label="Deadline odds summary"
                style={{
                  background: 'var(--bg-card)',
                  border: '1px solid var(--border)',
                  borderRadius: 'var(--radius-card)',
                  padding: '18px 20px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '8px',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
                  <span className="helper-text" style={{ fontWeight: '600', textTransform: 'uppercase', letterSpacing: '0.04em', fontSize: '12px' }}>
                    All deadlines met
                  </span>
                  <span
                    style={{
                      fontSize: '12px',
                      fontWeight: '600',
                      padding: '2px 8px',
                      borderRadius: 'var(--radius-chip)',
                      background: 'var(--bg-card-soft)',
                      border: '1px solid var(--border)',
                      color: 'var(--amber-text)',
                    }}
                  >
                    {odds.label}
                  </span>
                </div>
                <div className="mono" style={{ fontSize: '28px', fontWeight: '600', color: 'var(--text-primary)' }}>
                  {odds.text}
                </div>
                <p className="helper-text">
                  90% Wilson interval across {data.runs} runs ({data.considered_tasks} task{data.considered_tasks === 1 ? '' : 's'}, {data.timezone}).
                </p>
              </section>

              <section
                aria-label="Most likely break day"
                style={{
                  background: breakSummary.hasBreak ? 'var(--danger-bg)' : 'var(--bg-card)',
                  border: breakSummary.hasBreak ? '2px solid var(--danger-text)' : '1px solid var(--border)',
                  borderRadius: 'var(--radius-card)',
                  padding: '18px 20px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '8px',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', flexWrap: 'wrap' }}>
                  <span className="helper-text" style={{ fontWeight: '600', textTransform: 'uppercase', letterSpacing: '0.04em', fontSize: '12px', color: breakSummary.hasBreak ? 'var(--danger-text)' : 'var(--text-muted)' }}>
                    Break day outlook
                  </span>
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: '5px',
                      fontSize: '12px',
                      fontWeight: '600',
                      padding: '2px 8px',
                      borderRadius: 'var(--radius-chip)',
                      background: 'var(--bg-card)',
                      border: '1px solid var(--border)',
                      color: breakSummary.hasBreak ? 'var(--danger-text)' : 'var(--guide-green-text)',
                    }}
                  >
                    {breakSummary.hasBreak ? <AlertTriangle size={13} strokeWidth={1.8} aria-hidden="true" /> : <CheckCircle2 size={13} strokeWidth={1.8} aria-hidden="true" />}
                    <span>{breakSummary.badgeText}</span>
                  </span>
                </div>
                <div style={{ fontSize: '22px', fontWeight: '600', color: breakSummary.hasBreak ? 'var(--danger-text)' : 'var(--text-primary)' }}>
                  {breakSummary.dayLabel}
                </div>
                <p className="helper-text" style={{ color: breakSummary.hasBreak ? 'var(--danger-text)' : 'var(--text-muted)' }}>
                  {breakSummary.hasBreak
                    ? `${breakSummary.probText} of simulated weeks hit their first missed deadline here.`
                    : 'No simulated run hit a deadline miss in the next 7 days.'}
                </p>
              </section>
            </div>

            {data.tasks_truncated && data.truncation_note && (
              <div role="note" className="helper-text" style={{ padding: '10px 14px', background: 'var(--bg-card-soft)', border: '1px solid var(--border)', borderRadius: 'var(--radius-card)' }}>
                {data.truncation_note}
              </div>
            )}

            {/* Static 7-Day Sample Timeline */}
            <section
              aria-label="Sample 7-day timeline"
              style={{
                background: 'var(--bg-card)',
                border: '1px solid var(--border)',
                borderRadius: 'var(--radius-card)',
                padding: '18px 20px',
                display: 'flex',
                flexDirection: 'column',
                gap: '14px',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                <div>
                  <h2 style={{ fontSize: '15px', fontWeight: '600', margin: 0 }}>
                    Sample 7-Day Timeline ({data.sample_timeline?.is_failing_run ? 'representative failing run' : 'sample feasible run'})
                  </h2>
                  <p className="helper-text" style={{ marginTop: '2px' }}>
                    Static preview from run #{(data.sample_timeline?.run_index ?? 0) + 1} showing where work lands before a break.
                  </p>
                </div>
              </div>

              <div className="rehearsal-week-grid">
                {timelineDays.map((day) => (
                  <article
                    key={day.dateKey}
                    aria-label={`${day.fullLabel}${day.isBreakDay ? ', Break day' : ''}`}
                    style={{
                      background: day.isBreakDay ? 'var(--danger-bg)' : 'var(--bg-card-soft)',
                      border: day.isBreakDay ? '2px dashed var(--danger-text)' : '1px solid var(--border)',
                      borderRadius: 'var(--radius-card)',
                      padding: '12px',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: '8px',
                      minWidth: 0,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: '6px' }}>
                      <div>
                        <div style={{ fontSize: '13px', fontWeight: '600', color: day.isBreakDay ? 'var(--danger-text)' : 'var(--text-primary)' }}>
                          {day.weekday}
                        </div>
                        <div style={{ fontSize: '12px', color: day.isBreakDay ? 'var(--danger-text)' : 'var(--text-muted)' }}>
                          {day.dateShort}
                        </div>
                      </div>
                      {day.isBreakDay ? (
                        <span
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '4px',
                            fontSize: '11px',
                            fontWeight: '600',
                            padding: '2px 6px',
                            borderRadius: '4px',
                            background: 'var(--bg-card)',
                            border: '1px solid var(--danger-text)',
                            color: 'var(--danger-text)',
                          }}
                        >
                          <AlertTriangle size={11} strokeWidth={2} aria-hidden="true" />
                          <span>Break ({day.breakProbText})</span>
                        </span>
                      ) : day.breakProb > 0 ? (
                        <span className="helper-text" style={{ fontSize: '11px' }}>
                          {day.breakProbText} break
                        </span>
                      ) : null}
                    </div>

                    {day.blocks.length === 0 ? (
                      <p className="helper-text" style={{ fontSize: '12px', marginTop: '4px' }}>
                        No blocks placed
                      </p>
                    ) : (
                      <ul style={{ listStyle: 'none', display: 'flex', flexDirection: 'column', gap: '6px', margin: 0, padding: 0 }}>
                        {day.blocks.map((block, idx) => (
                          <li
                            key={`${block.taskId ?? 'b'}-${idx}`}
                            style={{
                              background: 'var(--bg-card)',
                              border: '1px solid var(--border)',
                              borderRadius: '6px',
                              padding: '7px 8px',
                              display: 'flex',
                              flexDirection: 'column',
                              gap: '3px',
                            }}
                          >
                            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', minWidth: 0 }}>
                              <span className={`domain-swatch swatch-${block.domain || 'general'}`} aria-hidden="true" />
                              <span style={{ fontSize: '12.5px', fontWeight: '600', color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                {block.title}
                              </span>
                            </div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '4px', fontSize: '11.5px', color: 'var(--text-muted)' }}>
                              <Clock size={11} strokeWidth={1.8} aria-hidden="true" />
                              <span>{block.timeLabel}</span>
                              <span>({block.durationMinutes}m)</span>
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                  </article>
                ))}
              </div>
            </section>

            {/* Per-Task Risk List */}
            <section
              aria-label="Per-task miss risk"
              style={{
                background: 'var(--bg-card)',
                border: '1px solid var(--border)',
                borderRadius: 'var(--radius-card)',
                padding: '18px 20px',
                display: 'flex',
                flexDirection: 'column',
                gap: '12px',
              }}
            >
              <h2 style={{ fontSize: '15px', fontWeight: '600', margin: 0 }}>Task Risk Breakdown</h2>
              <ul style={{ listStyle: 'none', display: 'flex', flexDirection: 'column', gap: '8px', margin: 0, padding: 0 }}>
                {riskList.map((task) => {
                  const rs = RISK_STYLES[task.riskLevel] || RISK_STYLES.clear
                  return (
                    <li
                      key={task.taskId}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        flexWrap: 'wrap',
                        gap: '10px',
                        padding: '10px 12px',
                        borderRadius: '6px',
                        background: 'var(--bg-card-soft)',
                        border: '1px solid var(--border)',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
                        <span className={`domain-swatch swatch-${task.domain || 'general'}`} aria-hidden="true" />
                        <div style={{ minWidth: 0 }}>
                          <div style={{ fontSize: '13.5px', fontWeight: '600', color: 'var(--text-primary)' }}>
                            {task.title}
                          </div>
                          <div className="helper-text" style={{ fontSize: '12px' }}>
                            Due: {task.dueLabel} · Est. {task.durationMinutes}m
                          </div>
                        </div>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <span
                          style={{
                            fontSize: '12px',
                            fontWeight: '600',
                            padding: '3px 8px',
                            borderRadius: 'var(--radius-chip)',
                            background: rs.bg,
                            color: rs.text,
                            border: '1px solid var(--border)',
                          }}
                        >
                          {rs.prefix} {task.riskLabel}
                        </span>
                        <span className="mono" style={{ fontSize: '13px', fontWeight: '600', color: 'var(--text-primary)', minWidth: '42px', textAlign: 'right' }}>
                          {task.missPctText} miss
                        </span>
                      </div>
                    </li>
                  )
                })}
              </ul>
            </section>
          </>
        )}
      </div>
    </div>
  )
}
