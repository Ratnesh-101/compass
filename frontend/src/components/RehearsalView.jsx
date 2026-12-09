import React, { useState, useMemo, useCallback, useEffect, useRef } from 'react'
import { Play, AlertTriangle, Calendar, RefreshCw, RotateCcw, CheckCircle2, Sparkles } from 'lucide-react'
import DarkModeToggle from './DarkModeToggle'
import DemoDataBanner from './DemoDataBanner'
import { SkeletonRegion, SkeletonBlock, SkeletonText } from './Skeleton'
import RehearsalSummaryCards from './rehearsal/RehearsalSummaryCards'
import RehearsalTimeline from './rehearsal/RehearsalTimeline'
import RehearsalRiskList from './rehearsal/RehearsalRiskList'
import RehearsalOptionsPanel from './rehearsal/RehearsalOptionsPanel'
import RehearsalApplyDialog from './rehearsal/RehearsalApplyDialog'
import RehearsalAccuracySection from './rehearsal/RehearsalAccuracySection'
import RehearsalStudyHours from './rehearsal/RehearsalStudyHours'
import { updateSchedulingPreferences } from '../api/calendarApi'
import { useRehearsalRulesState } from './rehearsal/useRehearsalRulesState'
import {
  runWeekRehearsal,
  fetchRehearsalOptions,
  applyRehearsalOption,
  undoRehearsalApply,
  fetchRehearsalHistory,
  loadRehearsalSampleWeek,
} from '../api/client'
import {
  buildConstraintsPayload,
  formatOddsRange,
  formatBreakDaySummary,
  groupSampleBlocksByDay,
  formatUnplacedSampleTasks,
  formatTaskRiskList,
  getRehearsalViewState,
  isWeekUnsafe,
  buildDurationNotes,
  PRIOR_ESTIMATE_LABEL,
  REHEARSAL_ASSUMPTIONS_TEXT,
} from '../utils/rehearsal'
import { buildHoursUpdate, formatApplyResultSummary } from '../utils/rehearsalDirector'

export default function RehearsalView({
  isDarkMode,
  onToggleDarkMode,
  onNavigateToTimeline,
  isDemoActive = false,
  resettingDemo = false,
  onResetDemo,
  onSampleLoaded,
  hasOpenTasks = null,
}) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [sampleLoading, setSampleLoading] = useState(false)
  const [sampleError, setSampleError] = useState(null)
  const {
    constraints, optionsData, optionsLoading, setOptionsLoading, optionsError, setOptionsError,
    optionsStale, rulesText, activeChips, unparsedFragments, question, questionCandidates,
    resetOptions, resetParsedRules, applyServerOptionsResult, handleChangeConstraints,
    handleChangeRulesText, handleRemoveChip, handleSelectQuestionCandidate, handleDismissQuestion,
    hoursProposal, dismissHoursProposal,
  } = useRehearsalRulesState()
  const [hoursSaving, setHoursSaving] = useState(false)
  const [hoursError, setHoursError] = useState(null)
  const [prefsRefreshKey, setPrefsRefreshKey] = useState(0)

  const [pendingApplyCard, setPendingApplyCard] = useState(null)
  const [applyLoading, setApplyLoading] = useState(false)
  const [applyError, setApplyError] = useState(null)
  const [applyResult, setApplyResult] = useState(null)
  const [undoLoading, setUndoLoading] = useState(false)
  const [undoError, setUndoError] = useState(null)
  const [historyData, setHistoryData] = useState(null)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState(null)
  const [statusAnnouncement, setStatusAnnouncement] = useState('')

  const resultsRef = useRef(null)
  const pendingFocusRef = useRef(false)
  const wasDemoActiveRef = useRef(isDemoActive)

  const loadHistory = useCallback(async () => {
    setHistoryLoading(true)
    setHistoryError(null)
    try {
      const res = await fetchRehearsalHistory({ limit: 20 })
      setHistoryData(res)
    } catch (err) {
      setHistoryError(err?.message || 'Could not load forecast history.')
    } finally {
      setHistoryLoading(false)
    }
  }, [])

  useEffect(() => {
    loadHistory()
  }, [loadHistory])

  const executeRehearsalRun = useCallback(
    async ({ preserveApplyBanner = false, runs = 200, seed = 42, includeDemo = isDemoActive, moveFocus = true } = {}) => {
      pendingFocusRef.current = Boolean(moveFocus)
      setLoading(true)
      setError(null)
      setSampleError(null)
      resetOptions()
      if (!preserveApplyBanner) {
        setApplyResult(null)
        setUndoError(null)
      }
      setStatusAnnouncement('Running 200 week simulations.')
      try {
        const result = await runWeekRehearsal({ runs, seed, includeDemo: Boolean(includeDemo) })
        setData(result)
        if ((result?.total_open_tasks ?? 0) === 0) {
          setStatusAnnouncement('No open tasks to rehearse.')
        } else {
          const oddsInfo = formatOddsRange(result.wilson_90, result.all_deadlines_met_probability, result.calibration)
          const breakInfo = formatBreakDaySummary(result.most_likely_break_day, result.break_day_probabilities)
          setStatusAnnouncement(
            `Rehearsal complete. All deadlines met in ${oddsInfo.text} of simulated weeks. ${breakInfo.hasBreak ? `Riskiest day ${breakInfo.dayLabel} (${breakInfo.probText} of simulated weeks first missed a deadline there).` : 'No missed deadline in the simulated weeks.'}`
          )
        }
        loadHistory()
      } catch (err) {
        setError(err?.message || 'Could not complete the rehearsal. Please try again.')
        setStatusAnnouncement('')
      } finally {
        setLoading(false)
      }
    },
    [isDemoActive, loadHistory, resetOptions]
  )

  useEffect(() => {
    const wasDemo = wasDemoActiveRef.current
    wasDemoActiveRef.current = isDemoActive
    if (wasDemo && !isDemoActive) {
      resetOptions()
      resetParsedRules()
      setApplyResult(null)
      if (data) {
        executeRehearsalRun({ preserveApplyBanner: false, runs: data.runs || 200, seed: data.seed ?? 42, includeDemo: false, moveFocus: false })
      }
    }
  }, [isDemoActive, data, executeRehearsalRun, resetOptions, resetParsedRules])

  const viewState = useMemo(() => getRehearsalViewState({ loading, error, data }), [loading, error, data])

  useEffect(() => {
    if (!loading && pendingFocusRef.current && (viewState === 'ready' || viewState === 'empty' || viewState === 'error')) {
      pendingFocusRef.current = false
      const raf = window.requestAnimationFrame(() => {
        resultsRef.current?.focus({ preventScroll: false })
      })
      return () => window.cancelAnimationFrame(raf)
    }
    return undefined
  }, [loading, viewState])

  const handleRunRehearsal = useCallback(async () => {
    await executeRehearsalRun({ preserveApplyBanner: false, runs: 200, seed: 42, includeDemo: Boolean(isDemoActive), moveFocus: true })
  }, [executeRehearsalRun, isDemoActive])

  const handleLoadSampleWeek = useCallback(async () => {
    setSampleLoading(true)
    setSampleError(null)
    setStatusAnnouncement('Loading sample week.')
    try {
      await loadRehearsalSampleWeek()
      onSampleLoaded?.()
      await executeRehearsalRun({ preserveApplyBanner: false, runs: 200, seed: 42, includeDemo: true, moveFocus: true })
    } catch (err) {
      setSampleError(err?.message || 'Could not load sample week. Please try again.')
      setStatusAnnouncement('')
    } finally {
      setSampleLoading(false)
    }
  }, [onSampleLoaded, executeRehearsalRun])

  const handleFindFixes = useCallback(async () => {
    setOptionsLoading(true)
    setOptionsError(null)
    try {
      const result = await fetchRehearsalOptions({
        runs: data?.runs || 200,
        seed: data?.seed ?? 42,
        includeDemo: Boolean(isDemoActive),
        constraints: buildConstraintsPayload(constraints),
        rulesText,
      })
      applyServerOptionsResult(result)
    } catch (err) {
      setOptionsError(err?.message || 'Could not search for fix options. Please try again.')
    } finally {
      setOptionsLoading(false)
    }
  }, [data, isDemoActive, constraints, rulesText, setOptionsLoading, setOptionsError, applyServerOptionsResult])

  const rerunQuietly = useCallback(async () => {
    if (data) {
      await executeRehearsalRun({ preserveApplyBanner: false, runs: data.runs || 200, seed: data.seed ?? 42, includeDemo: Boolean(isDemoActive), moveFocus: false })
    }
  }, [data, isDemoActive, executeRehearsalRun])

  const handleConfirmHoursProposal = useCallback(async () => {
    const body = buildHoursUpdate(hoursProposal, data?.preferences_used?.work_days)
    if (!body) return
    setHoursSaving(true)
    setHoursError(null)
    try {
      await updateSchedulingPreferences(body)
      dismissHoursProposal()
      setPrefsRefreshKey((k) => k + 1)
      await rerunQuietly()
    } catch (err) {
      setHoursError(err?.message || 'Could not save your study hours.')
    } finally {
      setHoursSaving(false)
    }
  }, [hoursProposal, data, dismissHoursProposal, rerunQuietly])

  const handleRequestApply = useCallback((card) => {
    setApplyError(null)
    setPendingApplyCard(card)
  }, [])

  const handleConfirmApply = useCallback(async () => {
    if (!pendingApplyCard) return
    setApplyLoading(true)
    setApplyError(null)
    setUndoError(null)
    try {
      const editsToApply = Array.isArray(pendingApplyCard.rawEdits) ? pendingApplyCard.rawEdits : []
      const res = await applyRehearsalOption({
        edits: editsToApply,
        constraints,
        optionId: pendingApplyCard.optionId,
      })
      setPendingApplyCard(null)
      setApplyResult({
        auditLogId: res.audit_log_id,
        appliedCount: res.applied_count,
        preferencesUpdated: Boolean(res.preferences_updated),
        changes: res.changes || [],
        summary: res.summary,
        undone: false,
      })
      setPrefsRefreshKey((k) => k + 1)
      await executeRehearsalRun({
        preserveApplyBanner: true,
        runs: data?.runs || 200,
        seed: data?.seed ?? 42,
        includeDemo: Boolean(isDemoActive),
        moveFocus: true,
      })
    } catch (err) {
      setApplyError(err?.message || 'Could not apply changes. Please try again.')
    } finally {
      setApplyLoading(false)
    }
  }, [pendingApplyCard, constraints, data, isDemoActive, executeRehearsalRun])

  const handleUndo = useCallback(async () => {
    if (!applyResult?.auditLogId) return
    setUndoLoading(true)
    setUndoError(null)
    try {
      const res = await undoRehearsalApply({ auditLogId: applyResult.auditLogId })
      setApplyResult((prev) => (prev ? { ...prev, undone: true, undoMessage: res.message } : null))
      setPrefsRefreshKey((k) => k + 1)
      await executeRehearsalRun({
        preserveApplyBanner: true,
        runs: data?.runs || 200,
        seed: data?.seed ?? 42,
        includeDemo: Boolean(isDemoActive),
        moveFocus: true,
      })
    } catch (err) {
      setUndoError(err?.message || 'Could not undo changes.')
    } finally {
      setUndoLoading(false)
    }
  }, [applyResult, data, isDemoActive, executeRehearsalRun])

  const odds = useMemo(() => (data ? formatOddsRange(data.wilson_90, data.all_deadlines_met_probability, data.calibration) : null), [data])
  const breakSummary = useMemo(() => (data ? formatBreakDaySummary(data.most_likely_break_day, data.break_day_probabilities) : null), [data])
  const timelineDays = useMemo(() => {
    if (!data) return []
    const notes = buildDurationNotes(data.per_task_miss_probability, data.sample_timeline?.scheduled, data.sample_timeline?.unassigned)
    return groupSampleBlocksByDay(data.horizon_days, data.sample_timeline?.scheduled, data.break_day_probabilities, data.most_likely_break_day, data.timezone || 'UTC', notes)
  }, [data])
  const unplacedTasks = useMemo(() => (data ? formatUnplacedSampleTasks(data.sample_timeline?.unassigned) : []), [data])
  const riskList = useMemo(() => (data ? formatTaskRiskList(data.per_task_miss_probability) : []), [data])

  const canOfferSampleInIdle = viewState === 'idle' && hasOpenTasks === false && !isDemoActive
  const activeErrorMessage = error || sampleError

  return (
    <div className="rehearsal-page">
      <div className="rehearsal-page-inner">
        {isDemoActive && onResetDemo && (
          <DemoDataBanner onReset={onResetDemo} resetting={resettingDemo} />
        )}

        <div className="rehearsal-header">
          <div style={{ minWidth: 0 }}>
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
              disabled={loading || sampleLoading}
              className="btn-primary-amber"
              aria-busy={loading}
              style={{ minHeight: '44px', minWidth: '44px', opacity: loading || sampleLoading ? 0.75 : 1 }}
            >
              {loading ? <RefreshCw size={16} strokeWidth={1.8} className="animate-spin" aria-hidden="true" /> : <Play size={16} strokeWidth={1.8} aria-hidden="true" />}
              <span>{loading ? 'Rehearsing…' : 'Rehearse my week'}</span>
            </button>
            <DarkModeToggle id="rehearsal-theme-toggle" isDarkMode={isDarkMode} onToggleDarkMode={onToggleDarkMode} />
          </div>
        </div>

        <div aria-live="polite" aria-atomic="true" className="sr-only">
          {statusAnnouncement}
        </div>
        <div role="alert" aria-live="assertive" aria-atomic="true" className="sr-only">
          {activeErrorMessage || ''}
        </div>

        <RehearsalStudyHours preferencesUsed={data?.preferences_used || null} refreshKey={prefsRefreshKey} onSaved={rerunQuietly} />

        {viewState === 'idle' && (
          <section aria-label="Rehearsal introduction" className="rehearsal-section-card">
            <h2 style={{ fontSize: '16px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
              Preview where your week might break before it happens
            </h2>
            <p style={{ color: 'var(--text-secondary)', maxWidth: '640px', margin: 0 }}>
              Plays out 200 simulated versions of your week from your open tasks and study hours. {REHEARSAL_ASSUMPTIONS_TEXT}{' '}
              Until 15 of your tasks have a result (finished on time or late), how much tasks overrun is based on{' '}
              <strong>{PRIOR_ESTIMATE_LABEL}</strong>. Nothing on your schedule is changed.
            </p>
            {canOfferSampleInIdle && (
              <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '10px', marginTop: '4px' }}>
                <button
                  id="btn-load-sample-week-idle"
                  type="button"
                  onClick={handleLoadSampleWeek}
                  disabled={sampleLoading || loading}
                  aria-busy={sampleLoading}
                  className="btn-secondary"
                  style={{ minHeight: '44px', minWidth: '44px' }}
                >
                  <Sparkles size={16} strokeWidth={1.8} aria-hidden="true" />
                  <span>{sampleLoading ? 'Loading sample week…' : 'Load a sample week'}</span>
                </button>
                <span className="helper-text">
                  You have no open tasks yet — load 6 sample tasks with dependencies to see a break day.
                </span>
              </div>
            )}
            {sampleError && (
              <div role="alert" style={{ color: 'var(--danger-text)', fontSize: '13.5px', fontWeight: '500' }}>
                {sampleError}
              </div>
            )}
          </section>
        )}

        {viewState === 'loading' && (
          <SkeletonRegion label="Running 200 week simulations" className="sk-tab">
            <div className="rehearsal-summary-grid">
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

        {applyResult && (
          <section role="status" aria-live="polite" className="rehearsal-apply-result">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--text-primary)', minWidth: 0 }}>
                <CheckCircle2 size={18} strokeWidth={1.9} style={{ color: 'var(--guide-green-text)', flexShrink: 0 }} aria-hidden="true" />
                <span style={{ fontSize: '13.5px', fontWeight: '500', overflowWrap: 'anywhere' }}>
                  {formatApplyResultSummary(applyResult)}
                </span>
              </div>
              {!applyResult.undone && applyResult.auditLogId != null && (
                <button
                  id="btn-undo-rehearsal-apply"
                  type="button"
                  onClick={handleUndo}
                  disabled={undoLoading}
                  aria-busy={undoLoading}
                  className="btn-secondary"
                  style={{ minHeight: '44px', minWidth: '44px' }}
                >
                  <RotateCcw size={15} strokeWidth={1.8} aria-hidden="true" />
                  <span>{undoLoading ? 'Undoing…' : 'Undo'}</span>
                </button>
              )}
            </div>
            {undoError && (
              <div role="alert" style={{ marginTop: '8px', color: 'var(--danger-text)', fontSize: '13px', fontWeight: '500' }}>
                {undoError}
              </div>
            )}
          </section>
        )}

        {(viewState === 'error' || viewState === 'empty' || viewState === 'ready') && (
          <div ref={resultsRef} tabIndex={-1} role="region" aria-label="Rehearsal results" className="rehearsal-results-region">
            {viewState === 'error' && (
              <section aria-label="Rehearsal error" className="rehearsal-error-card">
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px', color: 'var(--danger-text)', minWidth: 0 }}>
                  <AlertTriangle size={18} strokeWidth={1.8} style={{ flexShrink: 0 }} aria-hidden="true" />
                  <span style={{ fontWeight: '500', overflowWrap: 'anywhere' }}>{error}</span>
                </div>
                <button type="button" onClick={handleRunRehearsal} className="btn-secondary" style={{ minHeight: '44px', minWidth: '44px' }}>
                  Try again
                </button>
              </section>
            )}

            {viewState === 'empty' && (
              <section aria-label="Empty tasks state" className="rehearsal-empty-card">
                <Calendar size={28} strokeWidth={1.8} style={{ color: 'var(--text-muted)' }} aria-hidden="true" />
                <h2 style={{ fontSize: '16px', fontWeight: '600', color: 'var(--text-primary)', margin: 0 }}>
                  No open tasks to rehearse
                </h2>
                <p className="helper-text" style={{ maxWidth: '460px', margin: 0 }}>
                  You currently have no open tasks. Load a 6-task sample week with dependencies or add your own tasks in Timeline.
                </p>
                {sampleError && (
                  <div role="alert" style={{ color: 'var(--danger-text)', fontSize: '13.5px', fontWeight: '500' }}>
                    {sampleError}
                  </div>
                )}
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', flexWrap: 'wrap', gap: '10px', marginTop: '6px' }}>
                  <button
                    id="btn-load-sample-week"
                    type="button"
                    onClick={handleLoadSampleWeek}
                    disabled={sampleLoading || loading}
                    aria-busy={sampleLoading}
                    className="btn-primary-amber"
                    style={{ minHeight: '44px', minWidth: '44px' }}
                  >
                    <Sparkles size={16} strokeWidth={1.8} aria-hidden="true" />
                    <span>{sampleLoading ? 'Loading sample week…' : 'Load a sample week'}</span>
                  </button>
                  {onNavigateToTimeline && (
                    <button type="button" onClick={onNavigateToTimeline} className="btn-secondary" style={{ minHeight: '44px', minWidth: '44px' }}>
                      Open Timeline
                    </button>
                  )}
                </div>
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
                    rulesText={rulesText}
                    onChangeRulesText={handleChangeRulesText}
                    chips={activeChips}
                    onRemoveChip={handleRemoveChip}
                    unparsedFragments={unparsedFragments}
                    question={question}
                    questionCandidates={questionCandidates}
                    onSelectQuestionCandidate={handleSelectQuestionCandidate}
                    onDismissQuestion={handleDismissQuestion}
                    onRequestApply={handleRequestApply}
                    hoursProposalProps={{
                      hoursProposal,
                      onConfirmHoursProposal: handleConfirmHoursProposal,
                      onDismissHoursProposal: dismissHoursProposal,
                      hoursSaving,
                      hoursError,
                    }}
                  />
                )}
              </>
            )}
          </div>
        )}

        <RehearsalAccuracySection historyData={historyData} loading={historyLoading} error={historyError} onRefresh={loadHistory} />
      </div>

      <RehearsalApplyDialog
        option={pendingApplyCard}
        applying={applyLoading}
        error={applyError}
        onCancel={() => {
          if (!applyLoading) {
            setPendingApplyCard(null)
            setApplyError(null)
          }
        }}
        onConfirm={handleConfirmApply}
      />
    </div>
  )
}
