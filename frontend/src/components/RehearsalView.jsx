import React, { useState, useMemo, useCallback, useEffect } from 'react'
import { Play, AlertTriangle, Calendar, RefreshCw, RotateCcw, CheckCircle2 } from 'lucide-react'
import DarkModeToggle from './DarkModeToggle'
import { SkeletonRegion, SkeletonBlock, SkeletonText } from './Skeleton'
import RehearsalSummaryCards from './rehearsal/RehearsalSummaryCards'
import RehearsalTimeline from './rehearsal/RehearsalTimeline'
import RehearsalRiskList from './rehearsal/RehearsalRiskList'
import RehearsalOptionsPanel from './rehearsal/RehearsalOptionsPanel'
import RehearsalApplyDialog from './rehearsal/RehearsalApplyDialog'
import RehearsalAccuracySection from './rehearsal/RehearsalAccuracySection'
import {
  runWeekRehearsal,
  fetchRehearsalOptions,
  applyRehearsalOption,
  undoRehearsalApply,
  fetchRehearsalHistory,
} from '../api/client'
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
import {
  mergeServerConstraints,
  removeRuleChipFromConstraints,
  stripChipFragmentFromRulesText,
  formatApplyResultSummary,
} from '../utils/rehearsalDirector'

export default function RehearsalView({ isDarkMode, onToggleDarkMode, onNavigateToTimeline }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [constraints, setConstraints] = useState(DEFAULT_REHEARSAL_CONSTRAINTS)
  const [optionsData, setOptionsData] = useState(null)
  const [optionsLoading, setOptionsLoading] = useState(false)
  const [optionsError, setOptionsError] = useState(null)
  const [optionsStale, setOptionsStale] = useState(false)

  const [rulesText, setRulesText] = useState('')
  const [activeChips, setActiveChips] = useState([])
  const [unparsedFragments, setUnparsedFragments] = useState([])
  const [question, setQuestion] = useState(null)
  const [questionCandidates, setQuestionCandidates] = useState([])
  const [questionFragment, setQuestionFragment] = useState(null)

  const [pendingApplyCard, setPendingApplyCard] = useState(null)
  const [applyLoading, setApplyLoading] = useState(false)
  const [applyError, setApplyError] = useState(null)
  const [applyResult, setApplyResult] = useState(null)
  const [undoLoading, setUndoLoading] = useState(false)
  const [undoError, setUndoError] = useState(null)
  const [historyData, setHistoryData] = useState(null)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState(null)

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

  const executeRehearsalRun = useCallback(async ({ preserveApplyBanner = false, runs = 200, seed = 42 } = {}) => {
    setLoading(true)
    setError(null)
    setOptionsData(null)
    setOptionsError(null)
    setOptionsStale(false)
    if (!preserveApplyBanner) {
      setApplyResult(null)
      setUndoError(null)
    }
    try {
      const result = await runWeekRehearsal({ runs, seed })
      setData(result)
      loadHistory()
    } catch (err) {
      setError(err?.message || 'Could not complete the rehearsal. Please try again.')
    } finally {
      setLoading(false)
    }
  }, [loadHistory])

  const handleRunRehearsal = useCallback(async () => {
    await executeRehearsalRun({ preserveApplyBanner: false, runs: 200, seed: 42 })
  }, [executeRehearsalRun])

  const handleChangeConstraints = useCallback((nextConstraints) => {
    setConstraints(nextConstraints)
    setOptionsStale(true)
  }, [])

  const handleChangeRulesText = useCallback((nextText) => {
    setRulesText(nextText)
    setOptionsStale(true)
  }, [])

  const handleRemoveChip = useCallback((chip) => {
    setConstraints((prev) => removeRuleChipFromConstraints(chip, prev))
    setRulesText((prev) => stripChipFragmentFromRulesText(prev, chip))
    setActiveChips((prev) => prev.filter((c) => c.id !== chip.id))
    setOptionsStale(true)
  }, [])

  const handleSelectQuestionCandidate = useCallback((candidate) => {
    const tid = Number(candidate.task_id)
    setConstraints((prev) => {
      const existing = Array.isArray(prev.protectedTaskIds) ? prev.protectedTaskIds : []
      if (existing.includes(tid)) return prev
      return { ...prev, protectedTaskIds: [...existing, tid] }
    })
    setActiveChips((prev) => {
      const chipId = `protected_task:${tid}`
      if (prev.some((c) => c.id === chipId)) return prev
      return [...prev, { id: chipId, kind: 'protected_task', label: `Don't move "${candidate.title}"`, value: tid, task_id: tid }]
    })
    if (questionFragment) {
      setRulesText((prev) => stripChipFragmentFromRulesText(prev, { fragment: questionFragment }))
    }
    setQuestion(null)
    setQuestionCandidates([])
    setQuestionFragment(null)
    setOptionsStale(true)
  }, [questionFragment])

  const handleDismissQuestion = useCallback(() => {
    if (questionFragment) {
      setRulesText((prev) => stripChipFragmentFromRulesText(prev, { fragment: questionFragment }))
    }
    setQuestion(null)
    setQuestionCandidates([])
    setQuestionFragment(null)
  }, [questionFragment])

  const handleFindFixes = useCallback(async () => {
    setOptionsLoading(true)
    setOptionsError(null)
    try {
      const result = await fetchRehearsalOptions({
        runs: data?.runs || 200,
        seed: data?.seed ?? 42,
        constraints: buildConstraintsPayload(constraints),
        rulesText,
      })
      setOptionsData(result)
      setOptionsStale(false)
      if (result?.constraints) {
        setConstraints((prev) => mergeServerConstraints(result.constraints, prev))
      }
      setActiveChips(Array.isArray(result?.chips) ? result.chips : [])
      setUnparsedFragments(Array.isArray(result?.unparsed_fragments) ? result.unparsed_fragments : [])
      setQuestion(result?.question || null)
      setQuestionCandidates(Array.isArray(result?.question_candidates) ? result.question_candidates : [])
      setQuestionFragment(result?.question_fragment || null)
    } catch (err) {
      setOptionsError(err?.message || 'Could not search for fix options. Please try again.')
    } finally {
      setOptionsLoading(false)
    }
  }, [data, constraints, rulesText])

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
      await executeRehearsalRun({
        preserveApplyBanner: true,
        runs: data?.runs || 200,
        seed: data?.seed ?? 42,
      })
    } catch (err) {
      setApplyError(err?.message || 'Could not apply changes. Please try again.')
    } finally {
      setApplyLoading(false)
    }
  }, [pendingApplyCard, constraints, data, executeRehearsalRun])

  const handleUndo = useCallback(async () => {
    if (!applyResult?.auditLogId) return
    setUndoLoading(true)
    setUndoError(null)
    try {
      const res = await undoRehearsalApply({ auditLogId: applyResult.auditLogId })
      setApplyResult((prev) => (prev ? { ...prev, undone: true, undoMessage: res.message } : null))
      await executeRehearsalRun({
        preserveApplyBanner: true,
        runs: data?.runs || 200,
        seed: data?.seed ?? 42,
      })
    } catch (err) {
      setUndoError(err?.message || 'Could not undo changes.')
    } finally {
      setUndoLoading(false)
    }
  }, [applyResult, data, executeRehearsalRun])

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

        {applyResult && (
          <section
            role="status"
            aria-live="polite"
            className="rehearsal-apply-result"
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--text-primary)' }}>
                <CheckCircle2 size={18} strokeWidth={1.9} style={{ color: 'var(--guide-green-text)', flexShrink: 0 }} aria-hidden="true" />
                <span style={{ fontSize: '13.5px', fontWeight: '500' }}>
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
              />
            )}
          </>
        )}

        <RehearsalAccuracySection
          historyData={historyData}
          loading={historyLoading}
          error={historyError}
          onRefresh={loadHistory}
        />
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
